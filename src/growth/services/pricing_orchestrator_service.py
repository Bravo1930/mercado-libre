"""Servicio orquestador de PRICING ENGINE: datos reales ERP/MeLi, controles y ejecución autorizada."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import and_, desc, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import (
    MeliAPIException,
    MeliPermissionDeniedError,
    MeliResourceNotFoundException,
)
from src.growth.models.competitive_intelligence import GrowthCompetitiveAnalysis
from src.growth.models.meli_integration import (
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliPriceSnapshot,
    GrowthMeliPromotionSnapshot,
)
from src.growth.models.pricing_engine import (
    GrowthPriceHistory,
    GrowthPricingProposal,
    GrowthPricingRule,
)
from src.growth.services.pricing_engine import (
    PricingControlsConfig,
    compute_pricing_recommendation_and_scenarios,
    evaluate_price_point,
    q2,
    validate_candidate_controls,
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


class PricingOrchestratorService:
    """Coordina recolección de variables reales, evaluación determinista, preparación y envío autorizado."""

    def __init__(
        self,
        *,
        auth_service: GrowthMeliAuthService | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http_transport = http_transport
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)

    # ------------------------------------------------------------------
    # Reglas de control por SKU / publicación
    # ------------------------------------------------------------------

    async def upsert_rule(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        meli_item_id: str,
        payload: dict[str, Any],
    ) -> GrowthPricingRule:
        stmt = select(GrowthPricingRule).where(
            GrowthPricingRule.company_id == company_id,
            GrowthPricingRule.meli_account_id == meli_account_id,
            GrowthPricingRule.meli_item_id == meli_item_id,
        )
        rule = (await db.execute(stmt)).scalar_one_or_none()
        if rule is None:
            rule = GrowthPricingRule(
                company_id=company_id,
                meli_account_id=meli_account_id,
                meli_item_id=meli_item_id,
            )
            db.add(rule)

        for field, val in payload.items():
            if hasattr(rule, field):
                setattr(rule, field, val)
        await db.flush()
        return rule

    async def _get_controls_for_listing(
        self,
        db: AsyncSession,
        *,
        meli_account_id: UUID,
        meli_item_id: str,
    ) -> tuple[GrowthPricingRule | None, PricingControlsConfig]:
        rule = (
            await db.execute(
                select(GrowthPricingRule).where(
                    GrowthPricingRule.meli_account_id == meli_account_id,
                    GrowthPricingRule.meli_item_id == meli_item_id,
                    GrowthPricingRule.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()

        if rule is None:
            return None, PricingControlsConfig()

        return rule, PricingControlsConfig(
            min_margin_pct=Decimal(str(rule.min_margin_pct)),
            target_margin_pct=Decimal(str(rule.target_margin_pct)),
            max_price_variation_pct=Decimal(str(rule.max_price_variation_pct)),
            max_discount_pct=Decimal(str(rule.max_discount_pct)),
            min_change_threshold_pct=Decimal(str(rule.min_change_threshold_pct)),
            cooldown_hours=int(rule.cooldown_hours),
            allow_loss_override=bool(rule.allow_loss_override),
        )

    # ------------------------------------------------------------------
    # Recolección de variables reales ERP y MeLi
    # ------------------------------------------------------------------

    async def _resolve_erp_cost_and_config(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        meli_item_id: str,
        seller_custom_field: str | None,
        rule: GrowthPricingRule | None,
    ) -> tuple[Decimal | None, str, Decimal, Decimal]:
        cfg = (
            await db.execute(
                select(ProfitabilityConfig)
                .where(ProfitabilityConfig.company_id == company_id, ProfitabilityConfig.is_active.is_(True))
                .order_by(desc(ProfitabilityConfig.created_at))
            )
        ).scalars().first()

        additional = Decimal(str(rule.additional_unit_cost)) if rule is not None else Decimal("0.00")
        tax_rate = Decimal("0.0000")
        if cfg is not None:
            if cfg.include_operational_in_net:
                additional += Decimal(str(cfg.default_packaging_cost or 0)) + Decimal(str(cfg.default_handling_cost or 0))
            if cfg.include_taxes_in_net:
                tax_rate = Decimal(str(cfg.sat_iva_retention_rate or 0)) + Decimal(str(cfg.sat_isr_retention_rate or 0))
        if rule is not None and rule.applicable_tax_rate is not None:
            tax_rate = Decimal(str(rule.applicable_tax_rate))

        if rule is not None and rule.override_unit_cost is not None and rule.override_unit_cost > 0:
            return Decimal(str(rule.override_unit_cost)), "pricing_rule_override", additional, tax_rate

        pair = (
            await db.execute(
                select(ProductVariant, Product)
                .join(ProductSKU, ProductSKU.variant_id == ProductVariant.id)
                .join(Product, Product.id == ProductVariant.product_id)
                .where(
                    ProductSKU.meli_account_id == meli_account_id,
                    ProductSKU.meli_item_id == meli_item_id,
                )
            )
        ).first()
        if pair is None and seller_custom_field:
            pair = (
                await db.execute(
                    select(ProductVariant, Product)
                    .join(Product, Product.id == ProductVariant.product_id)
                    .where(Product.company_id == company_id, ProductVariant.sku == seller_custom_field)
                )
            ).first()

        if pair is not None:
            variant, product = pair
            if variant.cogs_cost and Decimal(str(variant.cogs_cost)) > 0:
                return Decimal(str(variant.cogs_cost)), "erp_variant_cogs", additional, tax_rate
            if product.cost_price and Decimal(str(product.cost_price)) > 0:
                return Decimal(str(product.cost_price)), "erp_product_cost", additional, tax_rate

        return None, "unavailable", additional, tax_rate

    async def _resolve_discounts_and_promotions(
        self,
        db: AsyncSession,
        *,
        meli_account_id: UUID,
        listing: GrowthMeliListing,
    ) -> tuple[Decimal, Decimal, str | None]:
        current_price = listing.price or Decimal("0.00")
        discount_pct = Decimal("0.00")
        promo_id: str | None = None

        # 1. Precio promocional en snapshots /items/{id}/prices
        promo_snap = (
            await db.execute(
                select(GrowthMeliPriceSnapshot)
                .where(
                    GrowthMeliPriceSnapshot.meli_account_id == meli_account_id,
                    GrowthMeliPriceSnapshot.meli_item_id == listing.meli_item_id,
                    GrowthMeliPriceSnapshot.price_type == "promotion",
                )
                .order_by(desc(GrowthMeliPriceSnapshot.observed_at))
            )
        ).scalars().first()

        if promo_snap is not None and promo_snap.regular_amount and promo_snap.regular_amount > promo_snap.amount:
            list_ref = promo_snap.regular_amount
            eff = promo_snap.amount
            discount_pct = q2(((list_ref - eff) / list_ref) * Decimal("100"))
            promo_id = promo_snap.price_id
            return list_ref, discount_pct, promo_id

        # 2. Revisar promociones activas registradas para el vendedor
        promos = (
            await db.execute(
                select(GrowthMeliPromotionSnapshot)
                .where(
                    GrowthMeliPromotionSnapshot.meli_account_id == meli_account_id,
                    GrowthMeliPromotionSnapshot.status == "started",
                )
            )
        ).scalars().all()
        for pr in promos:
            for sample in pr.items_sample or []:
                if isinstance(sample, dict) and str(sample.get("id") or "") == listing.meli_item_id:
                    promo_id = pr.promotion_id
                    break
            if promo_id:
                break

        if listing.original_price and listing.original_price > current_price and current_price > 0:
            discount_pct = q2(((listing.original_price - current_price) / listing.original_price) * Decimal("100"))
            return listing.original_price, discount_pct, promo_id

        return current_price, discount_pct, promo_id

    async def _resolve_fees_logistics_and_comp(
        self,
        db: AsyncSession,
        *,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        listing: GrowthMeliListing,
    ) -> dict[str, Any]:
        # Reusar análisis competitivo reciente si ya tiene comisión/logística/competencia, o consultar oficial
        latest_comp = (
            await db.execute(
                select(GrowthCompetitiveAnalysis).where(
                    GrowthCompetitiveAnalysis.meli_account_id == account.id,
                    GrowthCompetitiveAnalysis.meli_item_id == listing.meli_item_id,
                    GrowthCompetitiveAnalysis.is_latest.is_(True),
                )
            )
        ).scalar_one_or_none()

        comm_amt: Decimal | None = None
        comm_pct: Decimal | None = None
        fixed_fee = Decimal("0.00")
        comm_source = "unavailable"
        ship_cost: Decimal | None = None
        ship_source = "unavailable"

        price_val = float(listing.price or Decimal("0.00"))
        if price_val > 0:
            try:
                lp = await client.get_listing_prices(
                    site_id=account.site_id,
                    price=price_val,
                    category_id=listing.category_id,
                    listing_type_id=listing.listing_type_id,
                )
                entry = lp[0] if isinstance(lp, list) and lp else (lp if isinstance(lp, dict) else None)
                if isinstance(lp, list) and listing.listing_type_id:
                    entry = next((e for e in lp if e.get("listing_type_id") == listing.listing_type_id), entry)
                if isinstance(entry, dict) and entry.get("sale_fee_amount") is not None:
                    details = entry.get("sale_fee_details") or {}
                    fixed_fee = _to_dec(details.get("fixed_fee")) or Decimal("0.00")
                    pct_raw = _to_dec(details.get("percentage_fee"))
                    if pct_raw is not None:
                        comm_pct = (pct_raw / Decimal("100")) if pct_raw > Decimal("1") else pct_raw
                    comm_amt = _to_dec(entry.get("sale_fee_amount"))
                    comm_source = "meli_listing_prices"
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                pass

        if comm_source == "unavailable" and latest_comp is not None and latest_comp.commission_source != "unavailable":
            comm_amt = latest_comp.commission_amount
            comm_pct = latest_comp.commission_pct
            fixed_fee = latest_comp.fixed_fee_amount or Decimal("0.00")
            comm_source = latest_comp.commission_source

        if not listing.free_shipping:
            ship_cost = Decimal("0.00")
            ship_source = "buyer_pays"
        else:
            try:
                s_resp = await client.get_item_shipping_options(listing.meli_item_id)
                opts = s_resp.get("options") or []
                if opts and isinstance(opts[0], dict):
                    sc = _to_dec(opts[0].get("list_cost") or opts[0].get("cost"))
                    if sc is not None:
                        ship_cost = sc
                        ship_source = "meli_shipping_options"
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                pass
            if ship_source == "unavailable" and latest_comp is not None and latest_comp.shipping_cost is not None:
                ship_cost = latest_comp.shipping_cost
                ship_source = latest_comp.shipping_source

        return {
            "comm_amt": comm_amt,
            "comm_pct": comm_pct,
            "fixed_fee": fixed_fee,
            "comm_source": comm_source,
            "ship_cost": ship_cost,
            "ship_source": ship_source,
            "comp_min_price": latest_comp.comp_min_price if latest_comp else None,
            "comp_median_price": latest_comp.comp_median_price if latest_comp else None,
            "comparable_count": latest_comp.comparable_count if latest_comp else 0,
        }

    # ------------------------------------------------------------------
    # Evaluación masiva / puntual de precios (solo lectura y cálculo)
    # ------------------------------------------------------------------

    async def evaluate_account_pricing(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        actor_user_id: UUID | None = None,
        item_ids: list[str] | None = None,
        max_listings: int = 25,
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

        stmt = select(GrowthMeliListing).where(
            GrowthMeliListing.company_id == company_id,
            GrowthMeliListing.meli_account_id == account.id,
        )
        if item_ids:
            stmt = stmt.where(GrowthMeliListing.meli_item_id.in_(item_ids))
        listings = list((await db.execute(stmt.order_by(desc(GrowthMeliListing.last_synced_at)).limit(max_listings))).scalars().all())

        now = datetime.now(timezone.utc)
        since_30d = now - timedelta(days=30)
        orders_30d = (
            await db.execute(
                select(GrowthMeliOrderSnapshot).where(
                    GrowthMeliOrderSnapshot.meli_account_id == account.id,
                    GrowthMeliOrderSnapshot.meli_date_created >= since_30d,
                    GrowthMeliOrderSnapshot.status != "cancelled",
                )
            )
        ).scalars().all()
        units_by_item: dict[str, int] = {}
        for o in orders_30d:
            for oi in o.order_items or []:
                iid = str(oi.get("item_id") or "")
                if iid:
                    units_by_item[iid] = units_by_item.get(iid, 0) + int(oi.get("quantity") or 0)

        proposals: list[GrowthPricingProposal] = []
        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=account.id,
            company_id=company_id,
            auth_service=self.auth_service,
            http_transport=self._http_transport,
        ) as client:
            for listing in listings:
                prop = await self._evaluate_single_listing(
                    db,
                    client=client,
                    account=account,
                    listing=listing,
                    units_sold_30d=units_by_item.get(listing.meli_item_id),
                    actor_user_id=actor_user_id,
                )
                proposals.append(prop)

        await db.flush()
        return {
            "meli_account_id": str(account.id),
            "listings_evaluated": len(proposals),
            "changes_sent_to_meli": 0,
            "proposals": [
                {
                    "id": str(p.id),
                    "meli_item_id": p.meli_item_id,
                    "current_price": float(p.current_price),
                    "recommended_price": float(p.recommended_price) if p.recommended_price is not None else None,
                    "approval_status": p.approval_status,
                }
                for p in proposals
            ],
        }

    async def _evaluate_single_listing(
        self,
        db: AsyncSession,
        *,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        listing: GrowthMeliListing,
        units_sold_30d: int | None,
        actor_user_id: UUID | None,
    ) -> GrowthPricingProposal:
        rule, controls = await self._get_controls_for_listing(
            db, meli_account_id=account.id, meli_item_id=listing.meli_item_id
        )
        acq_cost, acq_source, additional_costs, tax_rate = await self._resolve_erp_cost_and_config(
            db,
            company_id=account.company_id,
            meli_account_id=account.id,
            meli_item_id=listing.meli_item_id,
            seller_custom_field=listing.seller_custom_field,
            rule=rule,
        )
        list_price, discount_pct, promo_id = await self._resolve_discounts_and_promotions(
            db, meli_account_id=account.id, listing=listing
        )
        market = await self._resolve_fees_logistics_and_comp(
            db, client=client, account=account, listing=listing
        )

        # Buscar última modificación de precio real (para respetar cooldown anti-repetitivo)
        last_applied = (
            await db.execute(
                select(GrowthPriceHistory)
                .where(
                    GrowthPriceHistory.meli_account_id == account.id,
                    GrowthPriceHistory.meli_item_id == listing.meli_item_id,
                    GrowthPriceHistory.event_type.in_(["applied_to_meli", "change_prepared", "authorized"]),
                )
                .order_by(desc(GrowthPriceHistory.recorded_at))
            )
        ).scalars().first()

        calc = compute_pricing_recommendation_and_scenarios(
            current_price=list_price,
            discount_pct=discount_pct,
            acquisition_cost=acq_cost,
            additional_costs=additional_costs,
            commission_pct=market["comm_pct"],
            commission_fixed_amount=market["comm_amt"],
            fixed_fee_amount=market["fixed_fee"],
            logistic_cost=market["ship_cost"],
            tax_rate=tax_rate,
            controls=controls,
            comp_min_price=market["comp_min_price"],
            comp_median_price=market["comp_median_price"],
            available_quantity=int(listing.available_quantity or 0),
            units_sold_30d=units_sold_30d,
            last_change_at=last_applied.recorded_at if last_applied else None,
        )

        await db.execute(
            update(GrowthPricingProposal)
            .where(
                GrowthPricingProposal.meli_account_id == account.id,
                GrowthPricingProposal.meli_item_id == listing.meli_item_id,
                GrowthPricingProposal.is_latest.is_(True),
            )
            .values(is_latest=False)
        )

        curr_econ = calc.get("current_econ")
        rec_econ = calc.get("recommended_econ")
        now = datetime.now(timezone.utc)
        eff_curr = q2(list_price * (Decimal("1.00") - discount_pct / Decimal("100.00")))

        prop = GrowthPricingProposal(
            company_id=account.company_id,
            meli_account_id=account.id,
            listing_id=listing.id,
            rule_id=rule.id if rule else None,
            meli_item_id=listing.meli_item_id,
            seller_sku=listing.seller_custom_field,
            title=listing.title,
            currency_id=listing.currency_id,
            is_latest=True,
            current_price=list_price,
            effective_price_after_discount=curr_econ.effective_price if curr_econ else eff_curr,
            active_discount_pct=discount_pct,
            active_promotion_id=promo_id,
            acquisition_cost=acq_cost,
            acquisition_cost_source=acq_source,
            additional_costs=additional_costs,
            commission_amount=curr_econ.commission_amount if curr_econ else market["comm_amt"],
            commission_pct=market["comm_pct"],
            fixed_fee_amount=market["fixed_fee"],
            commission_source=market["comm_source"],
            logistic_cost=market["ship_cost"],
            logistic_source=market["ship_source"],
            applicable_tax_rate=tax_rate,
            applicable_tax_amount=curr_econ.applicable_tax_amount if curr_econ else None,
            total_unit_cost=curr_econ.total_unit_cost if curr_econ else None,
            available_quantity=int(listing.available_quantity or 0),
            units_sold_30d=units_sold_30d,
            daily_rotation_units=calc["daily_rotation_units"],
            days_of_inventory=calc["days_of_inventory"],
            comp_min_price=market["comp_min_price"],
            comp_median_price=market["comp_median_price"],
            comparable_count=market["comparable_count"],
            current_net_profit=curr_econ.net_profit if curr_econ else None,
            current_margin_pct=curr_econ.net_margin_pct if curr_econ else None,
            min_profitable_price=calc.get("min_profitable_price"),
            target_price=calc.get("target_price"),
            recommended_price=calc.get("recommended_price"),
            recommended_net_profit=rec_econ.net_profit if rec_econ else None,
            recommended_margin_pct=rec_econ.net_margin_pct if rec_econ else None,
            price_variation_pct=calc.get("price_variation_pct"),
            is_uncompetitive=calc["is_uncompetitive"],
            insufficient_margin=calc["insufficient_margin"],
            controls_passed=calc["controls_passed"],
            control_checks=calc["control_checks"],
            scenarios=calc["scenarios"],
            missing_data_notices=calc["missing_data_notices"],
            recommendation_reason=calc["recommendation_reason"],
            approval_status=calc["approval_status"],
            evaluated_at=now,
        )
        db.add(prop)
        await db.flush()

        db.add(
            GrowthPriceHistory(
                company_id=account.company_id,
                meli_account_id=account.id,
                proposal_id=prop.id,
                meli_item_id=listing.meli_item_id,
                event_type="recommendation_generated",
                previous_price=list_price,
                new_price=prop.recommended_price or list_price,
                net_margin_pct=prop.recommended_margin_pct,
                actor_user_id=actor_user_id,
                notes=prop.recommendation_reason[:500],
                metadata_json={"approval_status": prop.approval_status, "controls_passed": prop.controls_passed},
                recorded_at=now,
            )
        )
        await db.flush()
        return prop

    # ------------------------------------------------------------------
    # Simulación personalizada, preparación, autorización y envío explícito
    # ------------------------------------------------------------------

    async def simulate_custom_scenario(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        proposal_id: UUID,
        candidate_price: Decimal,
        discount_pct: Decimal = Decimal("0.00"),
    ) -> dict[str, Any]:
        prop = (
            await db.execute(
                select(GrowthPricingProposal).where(
                    GrowthPricingProposal.id == proposal_id,
                    GrowthPricingProposal.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if prop is None:
            raise MeliAPIException("Propuesta de precio no encontrada para esta empresa", status_code=404)

        if prop.acquisition_cost is None or prop.logistic_cost is None or (prop.commission_pct is None and prop.commission_amount is None):
            raise MeliAPIException(
                "No se puede simular rentabilidad sin costo de adquisición, comisión y logística reales.",
                status_code=422,
            )

        _, controls = await self._get_controls_for_listing(
            db, meli_account_id=prop.meli_account_id, meli_item_id=prop.meli_item_id
        )
        econ = evaluate_price_point(
            list_price=candidate_price,
            discount_pct=discount_pct,
            acquisition_cost=prop.acquisition_cost,
            additional_costs=prop.additional_costs,
            commission_pct=prop.commission_pct,
            commission_fixed_amount=prop.commission_amount,
            fixed_fee_amount=prop.fixed_fee_amount,
            logistic_cost=prop.logistic_cost,
            tax_rate=prop.applicable_tax_rate,
        )
        checks = validate_candidate_controls(
            candidate_price=candidate_price,
            current_price=prop.current_price,
            candidate_discount_pct=discount_pct,
            economics=econ,
            controls=controls,
            last_change_at=None,
        )
        return {
            "meli_item_id": prop.meli_item_id,
            "list_price": float(econ.list_price),
            "discount_pct": float(econ.discount_pct),
            "effective_price": float(econ.effective_price),
            "acquisition_cost": float(econ.acquisition_cost),
            "additional_costs": float(econ.additional_costs),
            "commission_amount": float(econ.commission_amount),
            "logistic_cost": float(econ.logistic_cost),
            "applicable_tax_amount": float(econ.applicable_tax_amount),
            "total_unit_cost": float(econ.total_unit_cost),
            "net_profit": float(econ.net_profit),
            "net_margin_pct": float(econ.net_margin_pct),
            "controls": checks,
        }

    async def prepare_price_change(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        proposal_id: UUID,
        actor_user_id: UUID,
        prepared_price: Decimal | None = None,
        discount_pct: Decimal = Decimal("0.00"),
        notes: str | None = None,
    ) -> GrowthPricingProposal:
        prop = (
            await db.execute(
                select(GrowthPricingProposal).where(
                    GrowthPricingProposal.id == proposal_id,
                    GrowthPricingProposal.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if prop is None:
            raise MeliAPIException("Propuesta no encontrada para esta empresa", status_code=404)

        if prop.acquisition_cost is None or prop.logistic_cost is None or (prop.commission_pct is None and prop.commission_amount is None):
            raise MeliAPIException(
                "No se puede preparar un cambio de precio sin costo, comisión ni logística reales.",
                status_code=422,
            )

        target_p = q2(prepared_price if prepared_price is not None else (prop.recommended_price or prop.current_price))
        _, controls = await self._get_controls_for_listing(
            db, meli_account_id=prop.meli_account_id, meli_item_id=prop.meli_item_id
        )
        last_applied = (
            await db.execute(
                select(GrowthPriceHistory)
                .where(
                    GrowthPriceHistory.meli_account_id == prop.meli_account_id,
                    GrowthPriceHistory.meli_item_id == prop.meli_item_id,
                    GrowthPriceHistory.event_type == "applied_to_meli",
                )
                .order_by(desc(GrowthPriceHistory.recorded_at))
            )
        ).scalars().first()

        econ = evaluate_price_point(
            list_price=target_p,
            discount_pct=discount_pct,
            acquisition_cost=prop.acquisition_cost,
            additional_costs=prop.additional_costs,
            commission_pct=prop.commission_pct,
            commission_fixed_amount=prop.commission_amount,
            fixed_fee_amount=prop.fixed_fee_amount,
            logistic_cost=prop.logistic_cost,
            tax_rate=prop.applicable_tax_rate,
        )
        checks = validate_candidate_controls(
            candidate_price=target_p,
            current_price=prop.current_price,
            candidate_discount_pct=discount_pct,
            economics=econ,
            controls=controls,
            last_change_at=last_applied.recorded_at if last_applied else None,
        )

        if checks["blocked_reasons"] or checks["skipped_reasons"]:
            reasons = checks["blocked_reasons"] + checks["skipped_reasons"]
            if checks["loss_blocked"]:
                prop.approval_status = "blocked_loss_risk"
                await db.flush()
            raise MeliAPIException(f"Cambio bloqueado por controles de seguridad: {'; '.join(reasons)}", status_code=422)

        prop.prepared_price = target_p
        prop.active_discount_pct = q2(discount_pct)
        prop.effective_price_after_discount = econ.effective_price
        prop.recommended_net_profit = econ.net_profit
        prop.recommended_margin_pct = econ.net_margin_pct
        prop.control_checks = checks
        prop.controls_passed = True
        prop.approval_status = "pending_authorization"
        prop.decision_notes = notes
        now = datetime.now(timezone.utc)

        db.add(
            GrowthPriceHistory(
                company_id=prop.company_id,
                meli_account_id=prop.meli_account_id,
                proposal_id=prop.id,
                meli_item_id=prop.meli_item_id,
                event_type="change_prepared",
                previous_price=prop.current_price,
                new_price=target_p,
                net_margin_pct=econ.net_margin_pct,
                actor_user_id=actor_user_id,
                notes=notes or "Cambio preparado en espera de autorización humana.",
                recorded_at=now,
            )
        )
        await db.flush()
        return prop

    async def authorize_or_reject_proposal(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        proposal_id: UUID,
        actor_user_id: UUID,
        action: str,
        notes: str | None = None,
    ) -> GrowthPricingProposal:
        prop = (
            await db.execute(
                select(GrowthPricingProposal).where(
                    GrowthPricingProposal.id == proposal_id,
                    GrowthPricingProposal.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if prop is None:
            raise MeliAPIException("Propuesta no encontrada para esta empresa", status_code=404)

        now = datetime.now(timezone.utc)
        if action == "reject":
            prop.approval_status = "rejected"
            prop.authorized_by_user_id = actor_user_id
            prop.authorized_at = now
            prop.decision_notes = notes
            db.add(
                GrowthPriceHistory(
                    company_id=prop.company_id,
                    meli_account_id=prop.meli_account_id,
                    proposal_id=prop.id,
                    meli_item_id=prop.meli_item_id,
                    event_type="rejected",
                    previous_price=prop.current_price,
                    new_price=prop.prepared_price or prop.recommended_price or prop.current_price,
                    net_margin_pct=prop.recommended_margin_pct,
                    actor_user_id=actor_user_id,
                    notes=notes,
                    recorded_at=now,
                )
            )
            await db.flush()
            return prop

        if action != "authorize":
            raise MeliAPIException(f"Acción inválida: {action}", status_code=400)

        target_p = prop.prepared_price or prop.recommended_price
        if target_p is None:
            raise MeliAPIException("No hay precio preparado o recomendado para autorizar", status_code=422)

        if prop.acquisition_cost is None or prop.logistic_cost is None:
            raise MeliAPIException("Faltan costos reales para autorizar el precio", status_code=422)

        _, controls = await self._get_controls_for_listing(
            db, meli_account_id=prop.meli_account_id, meli_item_id=prop.meli_item_id
        )
        econ = evaluate_price_point(
            list_price=target_p,
            discount_pct=prop.active_discount_pct,
            acquisition_cost=prop.acquisition_cost,
            additional_costs=prop.additional_costs,
            commission_pct=prop.commission_pct,
            commission_fixed_amount=prop.commission_amount,
            fixed_fee_amount=prop.fixed_fee_amount,
            logistic_cost=prop.logistic_cost,
            tax_rate=prop.applicable_tax_rate,
        )
        if (econ.net_profit <= Decimal("0.00") or econ.net_margin_pct < controls.min_margin_pct) and not controls.allow_loss_override:
            prop.approval_status = "blocked_loss_risk"
            await db.flush()
            raise MeliAPIException(
                f"Autorización denegada: el precio ${target_p} genera margen ({econ.net_margin_pct}%) por debajo del mínimo ({controls.min_margin_pct}%).",
                status_code=422,
            )

        prop.prepared_price = target_p
        prop.approval_status = "authorized"
        prop.authorized_by_user_id = actor_user_id
        prop.authorized_at = now
        prop.decision_notes = notes

        db.add(
            GrowthPriceHistory(
                company_id=prop.company_id,
                meli_account_id=prop.meli_account_id,
                proposal_id=prop.id,
                meli_item_id=prop.meli_item_id,
                event_type="authorized",
                previous_price=prop.current_price,
                new_price=target_p,
                net_margin_pct=econ.net_margin_pct,
                actor_user_id=actor_user_id,
                notes=notes or "Autorizado por usuario; listo para envío explícito a MeLi.",
                recorded_at=now,
            )
        )
        await db.flush()
        return prop

    async def execute_authorized_price_change(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        proposal_id: UUID,
        actor_user_id: UUID,
        confirm_send_to_meli: bool,
        notes: str | None = None,
    ) -> GrowthPricingProposal:
        """Envía PUT /items/{id} a Mercado Libre SOLO tras autorización previa y confirmación explícita."""
        if not confirm_send_to_meli:
            raise MeliAPIException(
                "Debes confirmar explícitamente 'confirm_send_to_meli=true' para enviar el cambio a Mercado Libre.",
                status_code=400,
            )

        prop = (
            await db.execute(
                select(GrowthPricingProposal).where(
                    GrowthPricingProposal.id == proposal_id,
                    GrowthPricingProposal.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if prop is None:
            raise MeliAPIException("Propuesta no encontrada para esta empresa", status_code=404)

        if prop.approval_status != "authorized" or prop.authorized_by_user_id is None:
            raise MeliAPIException(
                f"El cambio debe estar autorizado por un usuario antes de enviarse (estado actual: {prop.approval_status}).",
                status_code=403,
            )

        target_p = prop.prepared_price
        if target_p is None:
            raise MeliAPIException("No hay precio preparado para enviar", status_code=422)

        now = datetime.now(timezone.utc)
        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=prop.meli_account_id,
            company_id=company_id,
            auth_service=self.auth_service,
            http_transport=self._http_transport,
        ) as client:
            try:
                meli_resp = await client.update_item_price_authorized(
                    prop.meli_item_id,
                    float(target_p),
                    authorization_confirmed=True,
                )
            except Exception as exc:
                prop.approval_status = "execution_failed"
                prop.execution_result = {"error": str(exc)}
                db.add(
                    GrowthPriceHistory(
                        company_id=prop.company_id,
                        meli_account_id=prop.meli_account_id,
                        proposal_id=prop.id,
                        meli_item_id=prop.meli_item_id,
                        event_type="execution_failed",
                        previous_price=prop.current_price,
                        new_price=target_p,
                        net_margin_pct=prop.recommended_margin_pct,
                        actor_user_id=actor_user_id,
                        notes=str(exc)[:1000],
                        recorded_at=now,
                    )
                )
                await db.flush()
                raise

        listing = (
            await db.execute(
                select(GrowthMeliListing).where(
                    GrowthMeliListing.meli_account_id == prop.meli_account_id,
                    GrowthMeliListing.meli_item_id == prop.meli_item_id,
                )
            )
        ).scalar_one_or_none()
        if listing is not None:
            listing.price = target_p

        prev_p = prop.current_price
        prop.approval_status = "applied"
        prop.executed_at = now
        prop.execution_result = {"meli_price": meli_resp.get("price"), "item_id": prop.meli_item_id}
        if notes:
            prop.decision_notes = notes

        db.add(
            GrowthPriceHistory(
                company_id=prop.company_id,
                meli_account_id=prop.meli_account_id,
                proposal_id=prop.id,
                meli_item_id=prop.meli_item_id,
                event_type="applied_to_meli",
                previous_price=prev_p,
                new_price=target_p,
                net_margin_pct=prop.recommended_margin_pct,
                actor_user_id=actor_user_id,
                notes=notes or "Precio aplicado a Mercado Libre tras autorización humana.",
                metadata_json={"authorized_by": str(prop.authorized_by_user_id)},
                recorded_at=now,
            )
        )
        await db.flush()
        return prop

    async def list_proposals(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        approval_status: str | None = None,
        insufficient_margin: bool | None = None,
        is_uncompetitive: bool | None = None,
        search: str | None = None,
        latest_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[GrowthPricingProposal]:
        conditions = [GrowthPricingProposal.company_id == company_id]
        if latest_only:
            conditions.append(GrowthPricingProposal.is_latest.is_(True))
        if meli_account_id is not None:
            conditions.append(GrowthPricingProposal.meli_account_id == meli_account_id)
        if approval_status:
            conditions.append(GrowthPricingProposal.approval_status == approval_status)
        if insufficient_margin is not None:
            conditions.append(GrowthPricingProposal.insufficient_margin.is_(insufficient_margin))
        if is_uncompetitive is not None:
            conditions.append(GrowthPricingProposal.is_uncompetitive.is_(is_uncompetitive))
        if search and search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    GrowthPricingProposal.title.ilike(term),
                    GrowthPricingProposal.meli_item_id.ilike(term),
                    GrowthPricingProposal.seller_sku.ilike(term),
                )
            )
        stmt = (
            select(GrowthPricingProposal)
            .where(and_(*conditions))
            .order_by(desc(GrowthPricingProposal.evaluated_at))
            .offset(offset)
            .limit(limit)
        )
        return list((await db.execute(stmt)).scalars().all())
