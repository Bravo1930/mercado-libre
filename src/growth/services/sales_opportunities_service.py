"""Servicio orquestador de SALES OPPORTUNITIES: ranking Top 20 y panel ejecutivo."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import and_, desc, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.integrations.meli.exceptions import MeliAPIException
from src.growth.models.competitive_intelligence import GrowthCompetitiveAnalysis
from src.growth.models.listing_optimizer import GrowthListingOptimization
from src.growth.models.meli_integration import (
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliPromotionSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
)
from src.growth.models.pricing_engine import GrowthPricingProposal
from src.growth.models.sales_opportunities import (
    GrowthSalesOpportunity,
    GrowthSalesOpportunityRun,
)
from src.growth.services.sales_opportunities_engine import (
    ListingSignalContext,
    detect_opportunities_for_listing,
)
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductSKU, ProductVariant
from src.models.warehouse import Inventory


class SalesOpportunitiesService:
    """Detecta oportunidades comerciales reales sin inventar datos faltantes ni causalidad."""

    async def scan_account_opportunities(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        item_ids: list[str] | None = None,
        max_listings: int = 100,
    ) -> dict[str, Any]:
        account = (
            await db.execute(
                select(MeliAccount).where(
                    MeliAccount.id == meli_account_id,
                    MeliAccount.company_id == company_id,
                    MeliAccount.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if account is None:
            raise MeliAPIException("Cuenta de Mercado Libre no encontrada para esta empresa", status_code=404)

        now = datetime.now(timezone.utc)
        run = GrowthSalesOpportunityRun(
            company_id=company_id,
            meli_account_id=account.id,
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
        listings = list((await db.execute(listings_stmt.order_by(desc(GrowthMeliListing.last_synced_at)).limit(max_listings))).scalars().all())

        # Verificar cobertura histórica de órdenes (para 7d, 14d, 30d, 60d y estacionalidad real)
        since_60d = now - timedelta(days=60)
        orders_cursor = (
            await db.execute(
                select(GrowthMeliSyncCursor).where(
                    GrowthMeliSyncCursor.meli_account_id == account.id,
                    GrowthMeliSyncCursor.resource_type == "orders",
                )
            )
        ).scalar_one_or_none()
        all_orders = list(
            (
                await db.execute(
                    select(GrowthMeliOrderSnapshot)
                    .where(
                        GrowthMeliOrderSnapshot.meli_account_id == account.id,
                        GrowthMeliOrderSnapshot.status != "cancelled",
                    )
                    .order_by(GrowthMeliOrderSnapshot.meli_date_created.asc())
                )
            )
            .scalars()
            .all()
        )
        orders_synced = bool((orders_cursor and orders_cursor.last_completed_at) or all_orders)
        history_days = 0
        if all_orders:
            earliest = all_orders[0].meli_date_created
            if earliest.tzinfo is None:
                earliest = earliest.replace(tzinfo=timezone.utc)
            history_days = max((now - earliest).days, 1)

        # Agregar unidades reales por ventana y por publicación
        w7 = now - timedelta(days=7)
        w14 = now - timedelta(days=14)
        w28 = now - timedelta(days=28)
        w30 = now - timedelta(days=30)

        item_windows: dict[str, dict[str, int]] = {}
        for o in all_orders:
            dt = o.meli_date_created
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < since_60d:
                continue
            for oi in o.order_items or []:
                iid = str(oi.get("item_id") or "")
                qty = int(oi.get("quantity") or 0)
                if not iid or qty <= 0:
                    continue
                bucket = item_windows.setdefault(
                    iid,
                    {"u7": 0, "u14": 0, "up14": 0, "u30": 0, "up30": 0},
                )
                if dt >= w7:
                    bucket["u7"] += qty
                if dt >= w14:
                    bucket["u14"] += qty
                elif dt >= w28:
                    bucket["up14"] += qty
                if dt >= w30:
                    bucket["u30"] += qty
                else:
                    bucket["up30"] += qty

        # Visitas autorizadas últimos 30d
        visits_cursor = (
            await db.execute(
                select(GrowthMeliSyncCursor).where(
                    GrowthMeliSyncCursor.meli_account_id == account.id,
                    GrowthMeliSyncCursor.resource_type == "visits",
                )
            )
        ).scalar_one_or_none()
        visit_rows = list(
            (
                await db.execute(
                    select(GrowthMeliVisitMetric).where(
                        GrowthMeliVisitMetric.meli_account_id == account.id,
                        GrowthMeliVisitMetric.metric_date >= w30.date(),
                    )
                )
            )
            .scalars()
            .all()
        )
        visits_synced = bool((visits_cursor and visits_cursor.status == "completed") or visit_rows)
        visits_by_item: dict[str, int] = {}
        for vr in visit_rows:
            visits_by_item[vr.meli_item_id] = visits_by_item.get(vr.meli_item_id, 0) + int(vr.visits_count)

        # Promociones activas
        active_promo_items: set[str] = set()
        promos = list(
            (
                await db.execute(
                    select(GrowthMeliPromotionSnapshot).where(
                        GrowthMeliPromotionSnapshot.meli_account_id == account.id,
                        GrowthMeliPromotionSnapshot.status == "started",
                    )
                )
            )
            .scalars()
            .all()
        )
        for pr in promos:
            for sample in pr.items_sample or []:
                if isinstance(sample, dict) and sample.get("id"):
                    active_promo_items.add(str(sample["id"]))

        # Marcar oportunidades anteriores de esta cuenta/filtro como históricas
        mark_stmt = (
            update(GrowthSalesOpportunity)
            .where(
                GrowthSalesOpportunity.meli_account_id == account.id,
                GrowthSalesOpportunity.is_latest.is_(True),
            )
            .values(is_latest=False)
        )
        if item_ids:
            mark_stmt = mark_stmt.where(GrowthSalesOpportunity.meli_item_id.in_(item_ids))
        await db.execute(mark_stmt)

        signal_counter: Counter[str] = Counter()
        cls_counter: Counter[str] = Counter()
        total_opps = 0

        for listing in listings:
            iid = listing.meli_item_id
            missing: list[str] = []

            # Producto / SKU / Inventario ERP
            sku_pair = (
                await db.execute(
                    select(ProductVariant, Product)
                    .join(ProductSKU, ProductSKU.variant_id == ProductVariant.id)
                    .join(Product, Product.id == ProductVariant.product_id)
                    .where(
                        ProductSKU.meli_account_id == account.id,
                        ProductSKU.meli_item_id == iid,
                    )
                )
            ).first()
            product_obj: Product | None = sku_pair[1] if sku_pair else None
            variant_obj: ProductVariant | None = sku_pair[0] if sku_pair else None
            seller_sku = variant_obj.sku if variant_obj else listing.seller_custom_field
            product_name = product_obj.name if product_obj else listing.title

            wh_avail: int | None = None
            min_stock: int | None = None
            safety_stock: int | None = None
            if variant_obj is not None:
                invs = list(
                    (await db.execute(select(Inventory).where(Inventory.variant_id == variant_obj.id))).scalars().all()
                )
                if invs:
                    wh_avail = sum(int(i.quantity_available) for i in invs)
                    min_stock = sum(int(i.min_stock) for i in invs)
                    safety_stock = sum(int(i.safety_stock) for i in invs)

            comp = (
                await db.execute(
                    select(GrowthCompetitiveAnalysis).where(
                        GrowthCompetitiveAnalysis.meli_account_id == account.id,
                        GrowthCompetitiveAnalysis.meli_item_id == iid,
                        GrowthCompetitiveAnalysis.is_latest.is_(True),
                    )
                )
            ).scalar_one_or_none()

            opt = (
                await db.execute(
                    select(GrowthListingOptimization).where(
                        GrowthListingOptimization.meli_account_id == account.id,
                        GrowthListingOptimization.meli_item_id == iid,
                        GrowthListingOptimization.is_latest.is_(True),
                    )
                )
            ).scalar_one_or_none()

            pricing = (
                await db.execute(
                    select(GrowthPricingProposal).where(
                        GrowthPricingProposal.meli_account_id == account.id,
                        GrowthPricingProposal.meli_item_id == iid,
                        GrowthPricingProposal.is_latest.is_(True),
                    )
                )
            ).scalar_one_or_none()

            net_margin_pct = (
                pricing.current_margin_pct
                if (pricing and pricing.current_margin_pct is not None)
                else (comp.net_margin_pct if comp else None)
            )
            net_profit_mxn = (
                pricing.current_net_profit
                if (pricing and pricing.current_net_profit is not None)
                else (comp.net_margin_mxn if comp else None)
            )

            win = item_windows.get(iid, {})
            u30 = win.get("u30", 0) if orders_synced else None
            u14 = win.get("u14", 0) if orders_synced else None
            up14 = win.get("up14", 0) if (orders_synced and history_days >= 20) else None
            up30 = win.get("up30", 0) if (orders_synced and history_days >= 45) else None
            u7 = win.get("u7", 0) if orders_synced else None
            v30 = visits_by_item.get(iid, 0) if visits_synced else None

            if not orders_synced:
                missing.append("Órdenes no sincronizadas")
            if v30 is None:
                missing.append("Visitas propias no disponibles/autorizadas")
            if net_margin_pct is None:
                missing.append("Margen neto no calculado (falta costo/comisión real)")
            if comp is None or comp.comp_median_price is None:
                missing.append("Sin análisis de competencia observable")
            if opt is None:
                missing.append("Auditoría de Listing Optimizer aún no ejecutada")

            matched_trends = list((comp.trends_data or {}).get("matched_keywords") or []) if (comp and comp.trends_data) else []
            missing_req_attrs = len(((opt.attributes_audit or {}).get("missing_required") or [])) if opt else 0

            ctx = ListingSignalContext(
                product_name=product_name[:255],
                seller_sku=seller_sku,
                meli_item_id=iid,
                price=listing.price or Decimal("0.00"),
                available_quantity=int(listing.available_quantity or 0),
                warehouse_available=wh_avail,
                min_stock=min_stock,
                safety_stock=safety_stock,
                units_7d=u7,
                units_14d=u14,
                units_prev_14d=up14,
                units_30d=u30,
                units_prev_30d=up30,
                history_days_covered=history_days,
                visits_30d=v30,
                net_margin_pct=net_margin_pct,
                net_profit_mxn=net_profit_mxn,
                comp_median_price=comp.comp_median_price if comp else None,
                is_uncompetitive=bool(pricing.is_uncompetitive) if pricing else bool(comp and comp.price_diff_vs_median_pct and comp.price_diff_vs_median_pct > Decimal("3.0")),
                quality_score=opt.overall_quality_score if opt else None,
                quality_errors_count=len(opt.publication_errors or []) if opt else 0,
                catalog_opportunity=bool(comp.catalog_opportunity) if comp else False,
                missing_mandatory_attrs_count=missing_req_attrs,
                has_active_promo=(iid in active_promo_items),
                min_profitable_price=pricing.min_profitable_price if pricing else None,
                trends_matched=matched_trends,
                missing_data_fields=missing,
            )

            detected_list = detect_opportunities_for_listing(ctx)
            for opp in detected_list:
                row = GrowthSalesOpportunity(
                    company_id=company_id,
                    meli_account_id=account.id,
                    run_id=run.id,
                    product_id=product_obj.id if product_obj else None,
                    listing_id=listing.id,
                    is_latest=True,
                    product_name=ctx.product_name,
                    seller_sku=ctx.seller_sku,
                    meli_item_id=iid,
                    opportunity_type=opp["opportunity_type"],
                    all_detected_signals=opp["all_detected_signals"],
                    classification=opp["classification"],
                    detected_problem=opp["detected_problem"],
                    evidence=opp["evidence"],
                    causality_note=opp["causality_note"],
                    recommendation=opp["recommendation"],
                    estimated_impact_mxn=opp["estimated_impact_mxn"],
                    estimated_impact_detail=opp["estimated_impact_detail"],
                    risk_level=opp["risk_level"],
                    risk_detail=opp["risk_detail"],
                    confidence_level=opp["confidence_level"],
                    confidence_score=opp["confidence_score"],
                    proposed_action=opp["proposed_action"],
                    priority_score=opp["priority_score"],
                    action_status="open",
                    detected_at=now,
                )
                db.add(row)
                signal_counter[opp["opportunity_type"]] += 1
                cls_counter[opp["classification"]] += 1
                total_opps += 1

        run.status = "completed"
        run.completed_at = datetime.now(timezone.utc)
        run.listings_scanned = len(listings)
        run.opportunities_detected = total_opps
        run.high_count = cls_counter.get("oportunidad_alta", 0)
        run.medium_count = cls_counter.get("oportunidad_media", 0)
        run.low_count = cls_counter.get("oportunidad_baja", 0)
        run.investigation_count = cls_counter.get("requiere_investigacion", 0)
        run.summary_by_signal = dict(signal_counter)
        await db.flush()

        return {
            "run_id": str(run.id),
            "meli_account_id": str(account.id),
            "listings_scanned": run.listings_scanned,
            "opportunities_detected": total_opps,
            "by_classification": dict(cls_counter),
            "by_signal": dict(signal_counter),
        }

    async def list_opportunities(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        classification: str | None = None,
        opportunity_type: str | None = None,
        confidence_level: str | None = None,
        risk_level: str | None = None,
        action_status: str | None = None,
        search: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[GrowthSalesOpportunity]:
        conditions = [
            GrowthSalesOpportunity.company_id == company_id,
            GrowthSalesOpportunity.is_latest.is_(True),
        ]
        if meli_account_id is not None:
            conditions.append(GrowthSalesOpportunity.meli_account_id == meli_account_id)
        if classification:
            conditions.append(GrowthSalesOpportunity.classification == classification)
        if opportunity_type:
            conditions.append(GrowthSalesOpportunity.opportunity_type == opportunity_type)
        if confidence_level:
            conditions.append(GrowthSalesOpportunity.confidence_level == confidence_level)
        if risk_level:
            conditions.append(GrowthSalesOpportunity.risk_level == risk_level)
        if action_status:
            conditions.append(GrowthSalesOpportunity.action_status == action_status)
        if search and search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    GrowthSalesOpportunity.product_name.ilike(term),
                    GrowthSalesOpportunity.meli_item_id.ilike(term),
                    GrowthSalesOpportunity.seller_sku.ilike(term),
                )
            )
        stmt = (
            select(GrowthSalesOpportunity)
            .where(and_(*conditions))
            .order_by(desc(GrowthSalesOpportunity.priority_score), desc(GrowthSalesOpportunity.confidence_score))
            .offset(offset)
            .limit(limit)
        )
        return list((await db.execute(stmt)).scalars().all())

    async def get_top_20_ranking(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
    ) -> list[tuple[int, GrowthSalesOpportunity]]:
        """Devuelve el ranking de hasta 20 publicaciones únicas que merecen mayor atención."""
        rows = await self.list_opportunities(
            db,
            company_id=company_id,
            meli_account_id=meli_account_id,
            limit=400,
            offset=0,
        )
        seen_items: set[tuple[UUID, str]] = set()
        top20: list[tuple[int, GrowthSalesOpportunity]] = []
        for opp in rows:
            if opp.action_status == "dismissed":
                continue
            key = (opp.meli_account_id, opp.meli_item_id)
            if key in seen_items:
                continue
            seen_items.add(key)
            top20.append((len(top20) + 1, opp))
            if len(top20) >= 20:
                break
        return top20

    async def get_executive_panel(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
    ) -> dict[str, Any]:
        rows = await self.list_opportunities(
            db, company_id=company_id, meli_account_id=meli_account_id, limit=500, offset=0
        )
        cls_c = Counter(r.classification for r in rows)
        sig_c = Counter(r.opportunity_type for r in rows)
        risk_c = Counter(r.risk_level for r in rows)
        miss_c: Counter[str] = Counter()
        total_impact = Decimal("0.00")

        for r in rows:
            if r.estimated_impact_mxn is not None:
                total_impact += Decimal(str(r.estimated_impact_mxn))
            for m in (r.evidence or {}).get("missing_data_fields") or []:
                miss_c[str(m)] += 1

        top20 = await self.get_top_20_ranking(db, company_id=company_id, meli_account_id=meli_account_id)
        avg_conf = round(sum(r.confidence_score for r in rows) / len(rows), 2) if rows else 0.0

        return {
            "total_opportunities": len(rows),
            "high_opportunities": cls_c.get("oportunidad_alta", 0),
            "medium_opportunities": cls_c.get("oportunidad_media", 0),
            "low_opportunities": cls_c.get("oportunidad_baja", 0),
            "requires_investigation": cls_c.get("requiere_investigacion", 0),
            "total_verified_estimated_impact_mxn": total_impact.quantize(Decimal("0.01")),
            "avg_confidence_score": avg_conf,
            "by_signal_type": dict(sig_c),
            "by_risk_level": dict(risk_c),
            "missing_data_summary": [
                {"reason": reason, "count": cnt} for reason, cnt in miss_c.most_common(6)
            ],
            "top_20_ranking": [{"rank": rank, "opportunity": opp} for rank, opp in top20],
        }
