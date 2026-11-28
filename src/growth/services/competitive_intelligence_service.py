"""Servicio de Inteligencia Competitiva (modo solo lectura, cero cambios comerciales)."""

from __future__ import annotations

import csv
import io
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import and_, desc, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import (
    MeliAPIException,
    MeliPermissionDeniedError,
    MeliResourceNotFoundException,
)
from src.growth.models.competitive_intelligence import (
    GrowthComparableProduct,
    GrowthCompetitiveAnalysis,
    GrowthCompetitiveAnalysisRun,
)
from src.growth.models.meli_integration import (
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
)
from src.growth.services.competitive_engine import (
    compute_comparable_stats,
    compute_confidence,
    compute_opportunity_and_classification,
    compute_unit_economics,
)
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductSKU, ProductVariant
from src.models.profitability import ProfitabilityConfig

logger = logging.getLogger(__name__)


def _to_dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9áéíóúñÁÉÍÓÚÑ]{3,}", text.lower())
    stop = {"para", "con", "sin", "por", "del", "las", "los", "una", "uno", "kit", "pack"}
    return {w for w in words if w not in stop}


def _build_search_query(title: str) -> str:
    tokens = re.findall(r"[a-zA-Z0-9áéíóúñÁÉÍÓÚÑ]+", title)
    return " ".join(tokens[:6])


class CompetitiveIntelligenceService:
    """Analiza publicaciones, competencia observable, márgenes y oportunidades sin inventar datos."""

    def __init__(
        self,
        *,
        auth_service: GrowthMeliAuthService | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http_transport = http_transport
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)

    # ------------------------------------------------------------------
    # Resolución de costos ERP, comisiones oficiales, envíos y evidencia propia
    # ------------------------------------------------------------------

    async def _get_profitability_params(
        self,
        db: AsyncSession,
        company_id: UUID,
    ) -> tuple[Decimal, Decimal]:
        stmt = (
            select(ProfitabilityConfig)
            .where(ProfitabilityConfig.company_id == company_id, ProfitabilityConfig.is_active.is_(True))
            .order_by(desc(ProfitabilityConfig.created_at))
        )
        cfg = (await db.execute(stmt)).scalars().first()
        if cfg is None:
            return Decimal("0.00"), Decimal("0.0000")

        pkg_cost = Decimal("0.00")
        if cfg.include_operational_in_net:
            pkg_cost = Decimal(str(cfg.default_packaging_cost or 0)) + Decimal(str(cfg.default_handling_cost or 0))

        tax_rate = Decimal("0.0000")
        if cfg.include_taxes_in_net:
            tax_rate = Decimal(str(cfg.sat_iva_retention_rate or 0)) + Decimal(str(cfg.sat_isr_retention_rate or 0))

        return pkg_cost, tax_rate

    async def _resolve_unit_cost(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        meli_item_id: str,
        seller_custom_field: str | None,
    ) -> tuple[Decimal | None, str]:
        # 1. Vínculo directo por ProductSKU (meli_item_id)
        stmt = (
            select(ProductVariant, Product)
            .join(ProductSKU, ProductSKU.variant_id == ProductVariant.id)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(
                ProductSKU.meli_account_id == meli_account_id,
                ProductSKU.meli_item_id == meli_item_id,
            )
        )
        pair = (await db.execute(stmt)).first()
        if pair is not None:
            variant, product = pair
            if variant.cogs_cost and Decimal(str(variant.cogs_cost)) > 0:
                return Decimal(str(variant.cogs_cost)), "erp_variant_cogs"
            if product.cost_price and Decimal(str(product.cost_price)) > 0:
                return Decimal(str(product.cost_price)), "erp_product_cost"

        # 2. Fallback por SKU del vendedor (seller_custom_field) dentro de la misma empresa
        if seller_custom_field:
            stmt_sku = (
                select(ProductVariant, Product)
                .join(Product, Product.id == ProductVariant.product_id)
                .where(
                    Product.company_id == company_id,
                    ProductVariant.sku == seller_custom_field,
                )
            )
            pair2 = (await db.execute(stmt_sku)).first()
            if pair2 is not None:
                variant, product = pair2
                if variant.cogs_cost and Decimal(str(variant.cogs_cost)) > 0:
                    return Decimal(str(variant.cogs_cost)), "erp_variant_cogs_by_sku"
                if product.cost_price and Decimal(str(product.cost_price)) > 0:
                    return Decimal(str(product.cost_price)), "erp_product_cost_by_sku"

        return None, "unavailable"

    async def _resolve_own_demand_evidence(
        self,
        db: AsyncSession,
        *,
        meli_account_id: UUID,
        meli_item_id: str,
        lookback_days: int,
    ) -> tuple[int | None, int | None, int | None]:
        since_dt = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        since_date = since_dt.date()

        # Verificar si existen órdenes sincronizadas para la cuenta antes de asumir 0 vs sin datos
        orders_cursor = (
            await db.execute(
                select(GrowthMeliSyncCursor).where(
                    GrowthMeliSyncCursor.meli_account_id == meli_account_id,
                    GrowthMeliSyncCursor.resource_type == "orders",
                )
            )
        ).scalar_one_or_none()
        any_orders_exist = (
            await db.execute(
                select(func.count(GrowthMeliOrderSnapshot.id)).where(
                    GrowthMeliOrderSnapshot.meli_account_id == meli_account_id
                )
            )
        ).scalar_one() > 0

        own_orders: int | None = None
        own_units: int | None = None
        if (orders_cursor is not None and orders_cursor.last_completed_at is not None) or any_orders_exist:
            orders = (
                await db.execute(
                    select(GrowthMeliOrderSnapshot).where(
                        GrowthMeliOrderSnapshot.meli_account_id == meli_account_id,
                        GrowthMeliOrderSnapshot.meli_date_created >= since_dt,
                        GrowthMeliOrderSnapshot.status != "cancelled",
                    )
                )
            ).scalars().all()
            ord_count = 0
            unit_count = 0
            for o in orders:
                matched_units = 0
                for oi in o.order_items or []:
                    if str(oi.get("item_id") or "") == meli_item_id:
                        matched_units += int(oi.get("quantity") or 0)
                if matched_units > 0:
                    ord_count += 1
                    unit_count += matched_units
            own_orders = ord_count
            own_units = unit_count

        # Verificar visitas autorizadas
        visits_cursor = (
            await db.execute(
                select(GrowthMeliSyncCursor).where(
                    GrowthMeliSyncCursor.meli_account_id == meli_account_id,
                    GrowthMeliSyncCursor.resource_type == "visits",
                )
            )
        ).scalar_one_or_none()

        visit_rows = (
            await db.execute(
                select(GrowthMeliVisitMetric).where(
                    GrowthMeliVisitMetric.meli_account_id == meli_account_id,
                    GrowthMeliVisitMetric.meli_item_id == meli_item_id,
                    GrowthMeliVisitMetric.metric_date >= since_date,
                )
            )
        ).scalars().all()

        own_visits: int | None = None
        if visit_rows:
            own_visits = sum(int(v.visits_count) for v in visit_rows)
        elif visits_cursor is not None and visits_cursor.status == "completed":
            own_visits = 0

        return own_orders, own_units, own_visits

    async def _resolve_commission_and_shipping(
        self,
        db: AsyncSession,
        *,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        listing: GrowthMeliListing,
    ) -> tuple[Decimal | None, Decimal | None, Decimal | None, str, Decimal | None, str]:
        price_val = float(listing.price or Decimal("0.00"))
        comm_amt: Decimal | None = None
        comm_pct: Decimal | None = None
        fixed_fee: Decimal | None = None
        comm_source = "unavailable"

        # 1. Comisión oficial vía /sites/{site_id}/listing_prices
        if price_val > 0:
            try:
                lp = await client.get_listing_prices(
                    site_id=account.site_id,
                    price=price_val,
                    category_id=listing.category_id,
                    listing_type_id=listing.listing_type_id,
                )
                entry: dict[str, Any] | None = None
                if isinstance(lp, list) and lp:
                    if listing.listing_type_id:
                        entry = next((e for e in lp if e.get("listing_type_id") == listing.listing_type_id), lp[0])
                    else:
                        entry = lp[0]
                elif isinstance(lp, dict):
                    entry = lp

                if isinstance(entry, dict) and entry.get("sale_fee_amount") is not None:
                    details = entry.get("sale_fee_details") or {}
                    fixed_fee = _to_dec(details.get("fixed_fee")) or Decimal("0.00")
                    pct_raw = _to_dec(details.get("percentage_fee"))
                    sale_fee_amt = _to_dec(entry.get("sale_fee_amount"))
                    if pct_raw is not None:
                        comm_pct = (pct_raw / Decimal("100")) if pct_raw > Decimal("1") else pct_raw
                    if sale_fee_amt is not None:
                        # sale_fee_amount suele incluir fixed_fee cuando viene desglosado; restamos si percentage_fee+fixed suman
                        gross_fee = _to_dec(details.get("gross_amount")) or sale_fee_amt
                        if fixed_fee and gross_fee >= fixed_fee and pct_raw is not None:
                            comm_amt = gross_fee - fixed_fee
                        else:
                            comm_amt = sale_fee_amt
                    comm_source = "meli_listing_prices"
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                pass

        # Fallback real desde órdenes propias recientes si listing_prices no respondió
        if comm_source == "unavailable":
            recent_orders = (
                await db.execute(
                    select(GrowthMeliOrderSnapshot)
                    .where(GrowthMeliOrderSnapshot.meli_account_id == account.id)
                    .order_by(desc(GrowthMeliOrderSnapshot.meli_date_created))
                    .limit(20)
                )
            ).scalars().all()
            for o in recent_orders:
                for oi in o.order_items or []:
                    if str(oi.get("item_id") or "") == listing.meli_item_id and oi.get("sale_fee"):
                        sf = _to_dec(oi.get("sale_fee"))
                        if sf is not None and sf >= 0:
                            comm_amt = sf
                            fixed_fee = Decimal("0.00")
                            comm_source = "order_evidence"
                            break
                if comm_source != "unavailable":
                    break

        # 2. Costo de envío oficial
        shipping_cost: Decimal | None = None
        shipping_source = "unavailable"
        if not listing.free_shipping:
            shipping_cost = Decimal("0.00")
            shipping_source = "buyer_pays"
        else:
            try:
                ship_resp = await client.get_item_shipping_options(listing.meli_item_id)
                options = ship_resp.get("options") or []
                if options and isinstance(options[0], dict):
                    sc = _to_dec(options[0].get("list_cost") or options[0].get("cost"))
                    if sc is not None:
                        shipping_cost = sc
                        shipping_source = "meli_shipping_options"
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                pass

        return comm_amt, comm_pct, fixed_fee, comm_source, shipping_cost, shipping_source

    # ------------------------------------------------------------------
    # Búsqueda legal de comparables, atributos, catálogo y tendencias
    # ------------------------------------------------------------------

    async def _fetch_comparables_and_catalog(
        self,
        *,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        listing: GrowthMeliListing,
    ) -> dict[str, Any]:
        # 1. Detalle real de nuestra publicación (atributos + estado catálogo)
        own_item_detail: dict[str, Any] = {}
        try:
            own_item_detail = await client.get_item(listing.meli_item_id)
        except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
            own_item_detail = {}

        own_attrs = [
            {
                "id": a.get("id"),
                "name": a.get("name"),
                "value_name": a.get("value_name"),
            }
            for a in (own_item_detail.get("attributes") or [])
            if isinstance(a, dict) and a.get("id")
        ]
        own_attr_map = {str(a["id"]): a.get("value_name") for a in own_attrs if a.get("value_name")}
        catalog_listing = bool(
            own_item_detail.get("catalog_listing")
            or (listing.raw_summary or {}).get("catalog_listing", False)
        )
        catalog_product_id = own_item_detail.get("catalog_product_id") or listing.catalog_product_id

        # 2. Buscar productos comparables públicamente sin incluirse a uno mismo
        comparables_raw: dict[str, dict[str, Any]] = {}
        catalog_detail: dict[str, Any] = {}
        catalog_opportunity = False
        catalog_opp_detail: dict[str, Any] | None = None

        if catalog_product_id:
            try:
                catalog_detail = await client.get_catalog_product(catalog_product_id)
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                catalog_detail = {}

            try:
                cat_items = await client.get_catalog_product_items(catalog_product_id, limit=20)
                for ci in cat_items.get("results") or []:
                    cid = str(ci.get("item_id") or ci.get("id") or "")
                    seller_id = (ci.get("seller_id") or (ci.get("seller") or {}).get("id"))
                    if cid and cid != listing.meli_item_id and str(seller_id) != str(account.meli_user_id):
                        ci_norm = dict(ci)
                        ci_norm["id"] = cid
                        ci_norm["_match_basis"] = "catalog_product_id"
                        ci_norm["_similarity"] = Decimal("100.00")
                        comparables_raw[cid] = ci_norm
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                pass

            if not comparables_raw:
                try:
                    search_cat = await client.search_site_items(
                        site_id=account.site_id,
                        catalog_product_id=catalog_product_id,
                        limit=20,
                    )
                    for si in search_cat.get("results") or []:
                        sid = str(si.get("id") or "")
                        seller_id = (si.get("seller") or {}).get("id")
                        if sid and sid != listing.meli_item_id and str(seller_id) != str(account.meli_user_id):
                            si_norm = dict(si)
                            si_norm["_match_basis"] = "catalog_product_id"
                            si_norm["_similarity"] = Decimal("98.00")
                            comparables_raw[sid] = si_norm
                except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                    pass

            buy_box = catalog_detail.get("buy_box_winner") or {}
            if not catalog_listing:
                catalog_opportunity = True
                catalog_opp_detail = {
                    "catalog_product_id": catalog_product_id,
                    "reason": "Publicación vinculada a producto de catálogo pero no activa como publicación de catálogo",
                    "buy_box_winner_price": buy_box.get("price"),
                }
            elif buy_box and buy_box.get("item_id") != listing.meli_item_id:
                catalog_opportunity = True
                catalog_opp_detail = {
                    "catalog_product_id": catalog_product_id,
                    "reason": "Competencia activa por BuyBox en el producto de catálogo",
                    "buy_box_winner_price": buy_box.get("price"),
                }
        else:
            # Si no tiene catalog_product_id, buscamos candidatos legales de catálogo por título
            query = _build_search_query(listing.title)
            if query:
                try:
                    p_search = await client.search_catalog_products(site_id=account.site_id, query=query, limit=5)
                    candidates = p_search.get("results") or []
                    if candidates:
                        best = candidates[0]
                        cand_tokens = _tokenize(str(best.get("name") or ""))
                        my_tokens = _tokenize(listing.title)
                        overlap = len(cand_tokens & my_tokens)
                        if overlap >= 2:
                            catalog_opportunity = True
                            catalog_opp_detail = {
                                "candidate_catalog_product_id": best.get("id"),
                                "candidate_name": best.get("name"),
                                "reason": "Producto coincidente detectado en catálogo oficial MeLi sin vincular aún",
                            }
                except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                    pass

        # Búsqueda complementaria en /sites/{site_id}/search por título + categoría
        query = _build_search_query(listing.title)
        my_tokens = _tokenize(listing.title)
        if query:
            try:
                s_resp = await client.search_site_items(
                    site_id=account.site_id,
                    query=query,
                    category_id=listing.category_id,
                    limit=20,
                )
                for si in s_resp.get("results") or []:
                    sid = str(si.get("id") or "")
                    seller_id = (si.get("seller") or {}).get("id")
                    if not sid or sid == listing.meli_item_id or str(seller_id) == str(account.meli_user_id):
                        continue
                    if sid in comparables_raw:
                        continue
                    other_tokens = _tokenize(str(si.get("title") or ""))
                    union = my_tokens | other_tokens
                    sim = (len(my_tokens & other_tokens) / len(union) * 100.0) if union else 0.0
                    # Exigimos similitud mínima real cuando viene de búsqueda abierta por texto
                    if sim >= 25.0 or (si.get("category_id") and si.get("category_id") == listing.category_id):
                        si_norm = dict(si)
                        si_norm["_match_basis"] = "category_title_keywords"
                        si_norm["_similarity"] = Decimal(str(round(sim, 2)))
                        comparables_raw[sid] = si_norm
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                pass

        # Extraer atributos relevantes y brecha contra catálogo o competidores
        key_attr_ids = ["BRAND", "MODEL", "COLOR", "MATERIAL", "CAPACITY", "GTIN"]
        comp_attr_counts: Counter[str] = Counter()
        for c in comparables_raw.values():
            for a in c.get("attributes") or []:
                if isinstance(a, dict) and a.get("id") and a.get("value_name"):
                    comp_attr_counts[str(a["id"])] += 1

        important_keys = list(dict.fromkeys(key_attr_ids + [k for k, _ in comp_attr_counts.most_common(6)]))
        missing_important = [k for k in important_keys[:6] if k not in own_attr_map]
        completeness = (
            max(0.0, min(1.0, (len(own_attr_map) / max(len(own_attr_map) + len(missing_important), 4))))
            if (own_attr_map or missing_important)
            else 0.0
        )

        return {
            "catalog_listing": catalog_listing,
            "catalog_product_id": catalog_product_id,
            "catalog_opportunity": catalog_opportunity,
            "catalog_opportunity_detail": catalog_opp_detail,
            "comparables": list(comparables_raw.values())[:20],
            "attributes_completeness_ratio": completeness,
            "relevant_attributes": {
                "own_attributes_count": len(own_attr_map),
                "own_key_attributes": {k: own_attr_map[k] for k in own_attr_map if k in important_keys},
                "missing_recommended_attributes": missing_important,
                "catalog_spec_available": bool(catalog_detail),
            },
        }

    # ------------------------------------------------------------------
    # Análisis de cuenta / publicaciones (persistiendo historial)
    # ------------------------------------------------------------------

    async def analyze_account(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        item_ids: list[str] | None = None,
        max_listings: int = 25,
        lookback_days: int = 30,
        trigger_source: str = "manual",
    ) -> dict[str, Any]:
        acct_stmt = select(MeliAccount).where(
            MeliAccount.id == meli_account_id,
            MeliAccount.company_id == company_id,
            MeliAccount.is_active.is_(True),
        )
        account = (await db.execute(acct_stmt)).scalar_one_or_none()
        if account is None:
            raise MeliAPIException("Cuenta de Mercado Libre no encontrada o sin acceso para esta empresa", status_code=404)

        now = datetime.now(timezone.utc)
        run = GrowthCompetitiveAnalysisRun(
            company_id=company_id,
            meli_account_id=account.id,
            trigger_source=trigger_source,
            status="running",
            started_at=now,
        )
        db.add(run)
        await db.flush()

        listings_stmt = select(GrowthMeliListing).where(
            GrowthMeliListing.company_id == company_id,
            GrowthMeliListing.meli_account_id == account.id,
        )
        if item_ids:
            listings_stmt = listings_stmt.where(GrowthMeliListing.meli_item_id.in_(item_ids))
        listings_stmt = listings_stmt.order_by(desc(GrowthMeliListing.last_synced_at)).limit(max_listings)
        listings = list((await db.execute(listings_stmt)).scalars().all())

        pkg_cost, tax_rate = await self._get_profitability_params(db, company_id)
        trends_cache: dict[str, tuple[bool, list[dict[str, Any]]]] = {}

        created_analyses: list[GrowthCompetitiveAnalysis] = []

        try:
            async with GrowthMeliAPIClient(
                db=db,
                meli_account_id=account.id,
                company_id=company_id,
                auth_service=self.auth_service,
                http_transport=self._http_transport,
            ) as client:
                for listing in listings:
                    analysis = await self._analyze_single_listing(
                        db,
                        client=client,
                        account=account,
                        listing=listing,
                        run_id=run.id,
                        pkg_cost=pkg_cost,
                        tax_rate=tax_rate,
                        lookback_days=lookback_days,
                        trends_cache=trends_cache,
                    )
                    created_analyses.append(analysis)

            run.status = "completed"
            run.completed_at = datetime.now(timezone.utc)
            run.listings_analyzed = len(created_analyses)
            run.opportunities_detected = sum(
                1 for a in created_analyses if a.classification in ("high_opportunity", "catalog_opportunity", "growth_candidate")
            )
            run.growth_candidates_count = sum(1 for a in created_analyses if a.growth_potential)
            if created_analyses:
                avg_s = sum(a.opportunity_score for a in created_analyses) / len(created_analyses)
                run.avg_opportunity_score = Decimal(str(round(avg_s, 2)))
            run.summary_metrics = {
                "classifications": dict(Counter(a.classification for a in created_analyses)),
                "confidence_levels": dict(Counter(a.confidence_level for a in created_analyses)),
            }
            await db.flush()
        except Exception as exc:
            run.status = "failed"
            run.completed_at = datetime.now(timezone.utc)
            run.error_message = str(exc)[:1000]
            await db.flush()
            raise

        return {
            "run_id": str(run.id),
            "meli_account_id": str(account.id),
            "status": run.status,
            "listings_analyzed": run.listings_analyzed,
            "opportunities_detected": run.opportunities_detected,
            "growth_candidates_count": run.growth_candidates_count,
            "avg_opportunity_score": float(run.avg_opportunity_score or 0),
            "read_only_no_changes_executed": True,
        }

    async def _analyze_single_listing(
        self,
        db: AsyncSession,
        *,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        listing: GrowthMeliListing,
        run_id: UUID,
        pkg_cost: Decimal,
        tax_rate: Decimal,
        lookback_days: int,
        trends_cache: dict[str, tuple[bool, list[dict[str, Any]]]],
    ) -> GrowthCompetitiveAnalysis:
        my_price = listing.price or Decimal("0.00")
        unit_cost, cost_source = await self._resolve_unit_cost(
            db,
            company_id=account.company_id,
            meli_account_id=account.id,
            meli_item_id=listing.meli_item_id,
            seller_custom_field=listing.seller_custom_field,
        )
        comm_amt, comm_pct, fixed_fee, comm_source, ship_cost, ship_source = (
            await self._resolve_commission_and_shipping(
                db, client=client, account=account, listing=listing
            )
        )
        own_orders, own_units, own_visits = await self._resolve_own_demand_evidence(
            db,
            meli_account_id=account.id,
            meli_item_id=listing.meli_item_id,
            lookback_days=lookback_days,
        )

        market = await self._fetch_comparables_and_catalog(client=client, account=account, listing=listing)
        comp_list = market["comparables"]
        comp_prices = [Decimal(str(c["price"])) for c in comp_list if c.get("price") is not None]
        comp_stats = compute_comparable_stats(my_price, comp_prices)

        # Tendencias autorizadas por categoría (cacheado por categoría dentro de la corrida)
        cache_key = listing.category_id or "__SITE__"
        if cache_key not in trends_cache:
            try:
                t_items = await client.get_category_trends(
                    site_id=account.site_id,
                    category_id=listing.category_id,
                )
                trends_cache[cache_key] = (bool(t_items), t_items[:20])
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                trends_cache[cache_key] = (False, [])

        trends_available, trends_raw = trends_cache[cache_key]
        my_tokens = _tokenize(listing.title)
        matched_trends = [
            t
            for t in trends_raw
            if my_tokens & _tokenize(str(t.get("keyword") or ""))
        ]

        economics = compute_unit_economics(
            my_price=my_price,
            unit_cost=unit_cost,
            cost_source=cost_source,
            commission_amount=comm_amt,
            commission_pct=comm_pct,
            fixed_fee_amount=fixed_fee,
            commission_source=comm_source,
            shipping_cost=ship_cost,
            shipping_source=ship_source,
            packaging_handling_cost=pkg_cost,
            tax_retention_rate=tax_rate,
            comp_min_price=comp_stats["comp_min_price"],
        )

        conf_score, conf_level, availability = compute_confidence(
            has_cost=(cost_source != "unavailable"),
            has_commission=(comm_source != "unavailable"),
            has_shipping=(ship_source != "unavailable"),
            comparable_count=comp_stats["comparable_count"],
            has_own_orders=(own_orders is not None),
            has_own_visits=(own_visits is not None),
            has_attributes_or_catalog=bool(
                market["relevant_attributes"]["own_attributes_count"] > 0 or market["catalog_product_id"]
            ),
            trends_available=trends_available,
        )

        opp_score, breakdown, classification, growth_potential, growth_reasons, recommendations = (
            compute_opportunity_and_classification(
                economics=economics,
                comp_stats=comp_stats,
                catalog_opportunity=market["catalog_opportunity"],
                attributes_completeness_ratio=market["attributes_completeness_ratio"],
                own_orders_30d=own_orders,
                own_visits_30d=own_visits,
                trend_match_count=len(matched_trends),
                confidence_score=conf_score,
            )
        )

        # Nivel de evidencia de demanda (sin inventar demanda ajena)
        if own_orders is not None and own_visits is not None:
            demand_level = "own_sales_and_visits"
        elif own_orders is not None:
            demand_level = "own_sales_only"
        elif own_visits is not None:
            demand_level = "own_visits_only"
        elif matched_trends:
            demand_level = "trend_signal_only"
        else:
            demand_level = "no_evidence"

        est_conv: Decimal | None = None
        if own_orders is not None and own_visits is not None and own_visits > 0:
            est_conv = Decimal(str(round((own_orders / own_visits) * 100.0, 2)))

        # Marcar análisis previos como históricos (is_latest=False) conservando trazabilidad
        await db.execute(
            update(GrowthCompetitiveAnalysis)
            .where(
                GrowthCompetitiveAnalysis.meli_account_id == account.id,
                GrowthCompetitiveAnalysis.meli_item_id == listing.meli_item_id,
                GrowthCompetitiveAnalysis.is_latest.is_(True),
            )
            .values(is_latest=False)
        )

        now = datetime.now(timezone.utc)
        analysis = GrowthCompetitiveAnalysis(
            company_id=account.company_id,
            meli_account_id=account.id,
            run_id=run_id,
            listing_id=listing.id,
            meli_item_id=listing.meli_item_id,
            is_latest=True,
            title=listing.title,
            category_id=listing.category_id,
            domain_id=listing.domain_id,
            catalog_product_id=market["catalog_product_id"],
            catalog_listing=market["catalog_listing"],
            listing_type_id=listing.listing_type_id,
            logistic_type=listing.logistic_type,
            free_shipping=listing.free_shipping,
            status=listing.status,
            currency_id=listing.currency_id,
            my_price=economics.my_price,
            unit_cost=economics.unit_cost,
            cost_source=economics.cost_source,
            commission_amount=economics.commission_amount,
            commission_pct=economics.commission_pct,
            fixed_fee_amount=economics.fixed_fee_amount,
            commission_source=economics.commission_source,
            shipping_cost=economics.shipping_cost,
            shipping_source=economics.shipping_source,
            packaging_handling_cost=economics.packaging_handling_cost,
            tax_retention_amount=economics.tax_retention_amount,
            net_margin_mxn=economics.net_margin_mxn,
            net_margin_pct=economics.net_margin_pct,
            break_even_price=economics.break_even_price,
            recommended_floor_price=economics.recommended_floor_price,
            profitable_at_current_price=economics.profitable_at_current_price,
            profitable_to_match_min_comp=economics.profitable_to_match_min_comp,
            comparable_count=comp_stats["comparable_count"],
            comp_min_price=comp_stats["comp_min_price"],
            comp_median_price=comp_stats["comp_median_price"],
            comp_avg_price=comp_stats["comp_avg_price"],
            comp_max_price=comp_stats["comp_max_price"],
            price_diff_vs_min_mxn=comp_stats["price_diff_vs_min_mxn"],
            price_diff_vs_min_pct=comp_stats["price_diff_vs_min_pct"],
            price_diff_vs_median_mxn=comp_stats["price_diff_vs_median_mxn"],
            price_diff_vs_median_pct=comp_stats["price_diff_vs_median_pct"],
            price_position=comp_stats["price_position"],
            relevant_attributes=market["relevant_attributes"],
            catalog_opportunity=market["catalog_opportunity"],
            catalog_opportunity_detail=market["catalog_opportunity_detail"],
            trends_available=trends_available,
            trends_data={
                "category_trends_count": len(trends_raw),
                "matched_keywords": [t.get("keyword") for t in matched_trends],
                "top_trends": trends_raw[:5],
            }
            if trends_available
            else None,
            own_orders_30d=own_orders,
            own_units_sold_30d=own_units,
            own_visits_30d=own_visits,
            estimated_conversion_pct=est_conv,
            demand_evidence_level=demand_level,
            data_availability=availability,
            confidence_score=conf_score,
            confidence_level=conf_level,
            opportunity_score=opp_score,
            score_breakdown=breakdown,
            classification=classification,
            growth_potential=growth_potential,
            growth_reasons=growth_reasons,
            recommendations=recommendations,
            analyzed_at=now,
        )
        db.add(analysis)
        await db.flush()

        for c in comp_list:
            c_price = _to_dec(c.get("price"))
            if c_price is None:
                continue
            c_ship = c.get("shipping") or {}
            c_seller = c.get("seller") or {}
            c_attrs = {
                str(a.get("id")): a.get("value_name")
                for a in (c.get("attributes") or [])
                if isinstance(a, dict) and a.get("id") and a.get("value_name")
            }
            db.add(
                GrowthComparableProduct(
                    company_id=account.company_id,
                    meli_account_id=account.id,
                    analysis_id=analysis.id,
                    source_meli_item_id=listing.meli_item_id,
                    comparable_item_id=str(c.get("id")),
                    catalog_product_id=c.get("catalog_product_id") or market["catalog_product_id"],
                    seller_id=int(c_seller["id"]) if c_seller.get("id") is not None else (int(c["seller_id"]) if c.get("seller_id") is not None else None),
                    title=str(c.get("title") or c.get("id"))[:255],
                    price=c_price,
                    original_price=_to_dec(c.get("original_price")),
                    currency_id=str(c.get("currency_id") or "MXN"),
                    listing_type_id=c.get("listing_type_id"),
                    logistic_type=c_ship.get("logistic_type") or c.get("logistic_type"),
                    free_shipping=bool(c_ship.get("free_shipping", False)),
                    catalog_listing=bool(c.get("catalog_listing", False)),
                    condition=c.get("condition"),
                    permalink=c.get("permalink"),
                    similarity_score=c.get("_similarity") or Decimal("0.00"),
                    match_basis=str(c.get("_match_basis") or "category_title_keywords"),
                    key_attributes=c_attrs or None,
                )
            )

        await db.flush()
        return analysis

    # ------------------------------------------------------------------
    # Consultas, filtros, historial y reportes
    # ------------------------------------------------------------------

    def _apply_filters(
        self,
        stmt: Any,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        classification: str | None = None,
        confidence_level: str | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
        growth_potential: bool | None = None,
        catalog_opportunity: bool | None = None,
        profitable_only: bool | None = None,
        search: str | None = None,
        latest_only: bool = True,
    ) -> Any:
        conditions = [GrowthCompetitiveAnalysis.company_id == company_id]
        if latest_only:
            conditions.append(GrowthCompetitiveAnalysis.is_latest.is_(True))
        if meli_account_id is not None:
            conditions.append(GrowthCompetitiveAnalysis.meli_account_id == meli_account_id)
        if classification:
            conditions.append(GrowthCompetitiveAnalysis.classification == classification)
        if confidence_level:
            conditions.append(GrowthCompetitiveAnalysis.confidence_level == confidence_level)
        if min_score is not None:
            conditions.append(GrowthCompetitiveAnalysis.opportunity_score >= min_score)
        if max_score is not None:
            conditions.append(GrowthCompetitiveAnalysis.opportunity_score <= max_score)
        if growth_potential is not None:
            conditions.append(GrowthCompetitiveAnalysis.growth_potential.is_(growth_potential))
        if catalog_opportunity is not None:
            conditions.append(GrowthCompetitiveAnalysis.catalog_opportunity.is_(catalog_opportunity))
        if profitable_only is True:
            conditions.append(GrowthCompetitiveAnalysis.profitable_at_current_price.is_(True))
        elif profitable_only is False:
            conditions.append(GrowthCompetitiveAnalysis.profitable_at_current_price.is_(False))
        if search and search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    GrowthCompetitiveAnalysis.title.ilike(term),
                    GrowthCompetitiveAnalysis.meli_item_id.ilike(term),
                    GrowthCompetitiveAnalysis.category_id.ilike(term),
                )
            )
        return stmt.where(and_(*conditions))

    async def list_analyses(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        classification: str | None = None,
        confidence_level: str | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
        growth_potential: bool | None = None,
        catalog_opportunity: bool | None = None,
        profitable_only: bool | None = None,
        search: str | None = None,
        latest_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[GrowthCompetitiveAnalysis]:
        stmt = select(GrowthCompetitiveAnalysis)
        stmt = self._apply_filters(
            stmt,
            company_id=company_id,
            meli_account_id=meli_account_id,
            classification=classification,
            confidence_level=confidence_level,
            min_score=min_score,
            max_score=max_score,
            growth_potential=growth_potential,
            catalog_opportunity=catalog_opportunity,
            profitable_only=profitable_only,
            search=search,
            latest_only=latest_only,
        )
        stmt = stmt.order_by(desc(GrowthCompetitiveAnalysis.opportunity_score), desc(GrowthCompetitiveAnalysis.analyzed_at))
        stmt = stmt.offset(offset).limit(limit)
        return list((await db.execute(stmt)).scalars().all())

    async def build_report(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        classification: str | None = None,
        confidence_level: str | None = None,
        min_score: int | None = None,
        growth_potential: bool | None = None,
        catalog_opportunity: bool | None = None,
        profitable_only: bool | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        rows = await self.list_analyses(
            db,
            company_id=company_id,
            meli_account_id=meli_account_id,
            classification=classification,
            confidence_level=confidence_level,
            min_score=min_score,
            growth_potential=growth_potential,
            catalog_opportunity=catalog_opportunity,
            profitable_only=profitable_only,
            search=search,
            latest_only=True,
            limit=500,
            offset=0,
        )
        total = len(rows)
        cls_counts = Counter(r.classification for r in rows)
        conf_counts = Counter(r.confidence_level for r in rows)
        missing_counter: Counter[str] = Counter()
        for r in rows:
            for m in (r.data_availability or {}).get("missing_fields") or []:
                missing_counter[str(m)] += 1

        return {
            "total_listings_analyzed": total,
            "avg_opportunity_score": round(sum(r.opportunity_score for r in rows) / total, 2) if total else 0.0,
            "avg_confidence_score": round(sum(r.confidence_score for r in rows) / total, 2) if total else 0.0,
            "high_opportunity_count": cls_counts.get("high_opportunity", 0),
            "growth_candidates_count": sum(1 for r in rows if r.growth_potential),
            "catalog_opportunities_count": sum(1 for r in rows if r.catalog_opportunity),
            "margin_at_risk_count": cls_counts.get("margin_at_risk", 0),
            "uncompetitive_unprofitable_count": cls_counts.get("uncompetitive_unprofitable", 0),
            "insufficient_data_count": cls_counts.get("insufficient_data", 0),
            "by_classification": dict(cls_counts),
            "by_confidence_level": dict(conf_counts),
            "top_missing_data_reasons": [
                {"reason": reason, "listings_affected": count}
                for reason, count in missing_counter.most_common(6)
            ],
            "items": rows,
        }

    async def export_report_csv(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        classification: str | None = None,
        confidence_level: str | None = None,
        min_score: int | None = None,
        growth_potential: bool | None = None,
        catalog_opportunity: bool | None = None,
        profitable_only: bool | None = None,
        search: str | None = None,
    ) -> str:
        report = await self.build_report(
            db,
            company_id=company_id,
            meli_account_id=meli_account_id,
            classification=classification,
            confidence_level=confidence_level,
            min_score=min_score,
            growth_potential=growth_potential,
            catalog_opportunity=catalog_opportunity,
            profitable_only=profitable_only,
            search=search,
        )
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "meli_item_id",
                "title",
                "classification",
                "opportunity_score",
                "confidence_level",
                "confidence_score",
                "my_price",
                "unit_cost",
                "commission_amount",
                "shipping_cost",
                "net_margin_mxn",
                "net_margin_pct",
                "comparable_count",
                "comp_min_price",
                "comp_median_price",
                "price_diff_vs_median_pct",
                "profitable_to_match_min_comp",
                "catalog_opportunity",
                "growth_potential",
                "demand_evidence_level",
                "own_orders_30d",
                "own_visits_30d",
                "missing_fields",
                "analyzed_at",
            ]
        )
        for item in report["items"]:
            missing = "; ".join((item.data_availability or {}).get("missing_fields") or [])
            writer.writerow(
                [
                    item.meli_item_id,
                    item.title,
                    item.classification,
                    item.opportunity_score,
                    item.confidence_level,
                    item.confidence_score,
                    str(item.my_price),
                    str(item.unit_cost) if item.unit_cost is not None else "NO_DISPONIBLE",
                    str(item.commission_amount) if item.commission_amount is not None else "NO_DISPONIBLE",
                    str(item.shipping_cost) if item.shipping_cost is not None else "NO_DISPONIBLE",
                    str(item.net_margin_mxn) if item.net_margin_mxn is not None else "NO_CALCULABLE",
                    str(item.net_margin_pct) if item.net_margin_pct is not None else "NO_CALCULABLE",
                    item.comparable_count,
                    str(item.comp_min_price) if item.comp_min_price is not None else "",
                    str(item.comp_median_price) if item.comp_median_price is not None else "",
                    str(item.price_diff_vs_median_pct) if item.price_diff_vs_median_pct is not None else "",
                    item.profitable_to_match_min_comp,
                    item.catalog_opportunity,
                    item.growth_potential,
                    item.demand_evidence_level,
                    item.own_orders_30d if item.own_orders_30d is not None else "NO_DISPONIBLE",
                    item.own_visits_30d if item.own_visits_30d is not None else "NO_DISPONIBLE",
                    missing,
                    item.analyzed_at.isoformat(),
                ]
            )
        return buf.getvalue()
