"""Servicio agregador del DASHBOARD EJECUTIVO de MELI GROWTH AI (sin inventar cifras)."""

from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import io
from typing import Any
from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.models.advertising_analytics import (
    GrowthAdsCampaignAnalysis,
    GrowthAdsRecommendation,
)
from src.growth.models.ai_agent import GrowthAiAgentRecommendation
from src.growth.models.approval_center import (
    GrowthApprovalDecision,
    GrowthApprovalExecutionLog,
    GrowthApprovalProposal,
)
from src.growth.models.competitive_intelligence import GrowthCompetitiveAnalysis
from src.growth.models.listing_optimizer import GrowthListingOptimization
from src.growth.models.meli_integration import (
    GrowthMeliAccountAuth,
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
)
from src.growth.models.pricing_engine import GrowthPricingProposal
from src.growth.models.sales_opportunities import GrowthSalesOpportunity
from src.growth.services.sales_opportunities_service import SalesOpportunitiesService
from src.models.meli_account import MeliAccount
from src.models.order import Order, OrderItem
from src.models.product import Product, ProductVariant
from src.models.warehouse import Inventory, Warehouse


def _d(val: Any) -> Decimal:
    if val is None:
        return Decimal("0.00")
    return Decimal(str(val))


def _r2(val: Decimal | float | None) -> float | None:
    if val is None:
        return None
    return float(round(Decimal(str(val)), 2))


def _delta(curr: float | None, prev: float | None) -> tuple[float | None, float | None]:
    if curr is None or prev is None:
        return None, None
    diff = round(curr - prev, 2)
    pct = round((diff / prev) * 100.0, 2) if prev != 0 else None
    return diff, pct


def _resolve_date_windows(
    *,
    preset: str,
    date_from: date | None,
    date_to: date | None,
) -> tuple[date, date, date, date]:
    today = datetime.now(timezone.utc).date()
    if date_from and date_to:
        d_from, d_to = min(date_from, date_to), max(date_from, date_to)
    else:
        days_map = {"7d": 7, "14d": 14, "30d": 30, "60d": 60, "90d": 90}
        span = days_map.get(preset, 30)
        d_to = today
        d_from = today - timedelta(days=span - 1)

    span_days = (d_to - d_from).days + 1
    prev_to = d_from - timedelta(days=1)
    prev_from = prev_to - timedelta(days=span_days - 1)
    return d_from, d_to, prev_from, prev_to


class GrowthDashboardService:
    """Consolida los 12 indicadores y las 12 secciones de MELI GROWTH AI con trazabilidad total."""

    async def get_executive_overview(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        preset: str = "30d",
        date_from: date | None = None,
        date_to: date | None = None,
        sku: str | None = None,
        category_id: str | None = None,
        compare: bool = True,
    ) -> dict[str, Any]:
        d_from, d_to, prev_from, prev_to = _resolve_date_windows(
            preset=preset, date_from=date_from, date_to=date_to
        )
        dt_from = datetime.combine(d_from, time.min, tzinfo=timezone.utc)
        dt_to = datetime.combine(d_to, time.max, tzinfo=timezone.utc)
        p_dt_from = datetime.combine(prev_from, time.min, tzinfo=timezone.utc)
        p_dt_to = datetime.combine(prev_to, time.max, tzinfo=timezone.utc)

        # 1. Cuentas de la empresa y validación de cuenta filtrada
        accts = list(
            (await db.execute(select(MeliAccount).where(MeliAccount.company_id == company_id)))
            .scalars()
            .all()
        )
        acct_ids = [a.id for a in accts]
        if meli_account_id is not None:
            if meli_account_id not in acct_ids:
                raise LookupError("Cuenta de Mercado Libre no encontrada para esta empresa.")
            active_acct_ids = [meli_account_id]
        else:
            active_acct_ids = acct_ids

        sku_filter = sku.strip().upper() if sku and sku.strip() else None
        cat_filter = category_id.strip() if category_id and category_id.strip() else None

        # 2. Publicaciones base (sirve también para cruzar SKU, categoría e inventario)
        lst_stmt = select(GrowthMeliListing).where(GrowthMeliListing.company_id == company_id)
        if meli_account_id is not None:
            lst_stmt = lst_stmt.where(GrowthMeliListing.meli_account_id == meli_account_id)
        all_listings = list((await db.execute(lst_stmt)).scalars().all())

        available_categories = sorted(
            {lst.category_id for lst in all_listings if lst.category_id}
        )
        available_skus = sorted(
            {lst.seller_custom_field for lst in all_listings if lst.seller_custom_field}
        )

        filtered_listings = [
            lst
            for lst in all_listings
            if (not sku_filter or (lst.seller_custom_field and sku_filter in lst.seller_custom_field.upper()))
            and (not cat_filter or lst.category_id == cat_filter)
        ]
        filtered_item_ids = {lst.meli_item_id for lst in filtered_listings}
        item_to_sku = {lst.meli_item_id: lst.seller_custom_field for lst in all_listings}
        item_to_cat = {lst.meli_item_id: lst.category_id for lst in all_listings}

        # 3. Última sincronización real verificada (never fabricated)
        sync_timestamps: list[datetime] = []
        cur_stmt = select(GrowthMeliSyncCursor).where(GrowthMeliSyncCursor.company_id == company_id)
        if meli_account_id is not None:
            cur_stmt = cur_stmt.where(GrowthMeliSyncCursor.meli_account_id == meli_account_id)
        for cur in (await db.execute(cur_stmt)).scalars().all():
            if cur.last_completed_at:
                sync_timestamps.append(cur.last_completed_at)
        for lst in all_listings:
            if lst.last_synced_at:
                sync_timestamps.append(lst.last_synced_at)

        auth_stmt = select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.company_id == company_id)
        if meli_account_id is not None:
            auth_stmt = auth_stmt.where(GrowthMeliAccountAuth.meli_account_id == meli_account_id)
        for a_auth in (await db.execute(auth_stmt)).scalars().all():
            if a_auth.last_capability_check_at:
                sync_timestamps.append(a_auth.last_capability_check_at)
        last_sync_at = max(sync_timestamps) if sync_timestamps else None

        # 4. Ventas, productos vendidos y utilidad (ERP Orders -> OrderItems; complemento MeLi Snapshots)
        async def _aggregate_sales(w_from: datetime, w_to: datetime) -> dict[str, Any]:
            rev = Decimal("0.00")
            profit: Decimal | None = Decimal("0.00")
            units = 0
            orders_cnt = 0
            has_profit_data = False
            daily: dict[str, dict[str, float]] = {}

            if active_acct_ids:
                ord_rows = list(
                    (
                        await db.execute(
                            select(Order).where(
                                Order.meli_account_id.in_(active_acct_ids),
                                Order.status.notin_(["cancelled"]),
                                Order.date_created_meli >= w_from,
                                Order.date_created_meli <= w_to,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if ord_rows:
                    order_ids = [o.id for o in ord_rows]
                    items_rows = list(
                        (
                            await db.execute(
                                select(OrderItem).where(OrderItem.order_id.in_(order_ids))
                            )
                        )
                        .scalars()
                        .all()
                    )
                    items_by_order: dict[UUID, list[OrderItem]] = {}
                    for it in items_rows:
                        items_by_order.setdefault(it.order_id, []).append(it)

                    for o in ord_rows:
                        o_items = items_by_order.get(o.id, [])
                        if sku_filter or cat_filter:
                            matched_items = [
                                it
                                for it in o_items
                                if (
                                    not sku_filter
                                    or (it.seller_sku and sku_filter in it.seller_sku.upper())
                                )
                                and (not cat_filter or item_to_cat.get(it.meli_item_id) == cat_filter)
                            ]
                            if not matched_items:
                                continue
                            o_rev = sum(
                                (
                                    _d(it.unit_price) * Decimal(int(it.quantity or 0))
                                    - _d(it.discount_amount)
                                    for it in matched_items
                                ),
                                Decimal("0.00"),
                            )
                            o_units = sum(int(it.quantity or 0) for it in matched_items)
                            ratio = (
                                (o_rev / _d(o.total_amount))
                                if _d(o.total_amount) > 0
                                else Decimal("0.00")
                            )
                            o_prof = _d(o.estimated_profit) * ratio
                        else:
                            o_rev = _d(o.total_amount)
                            o_units = sum(int(it.quantity or 0) for it in o_items) if o_items else 1
                            o_prof = _d(o.estimated_profit)

                        orders_cnt += 1
                        rev += o_rev
                        units += o_units
                        if o.cogs_total and _d(o.cogs_total) > 0 or o.estimated_profit != 0:
                            has_profit_data = True
                        profit = (profit or Decimal("0.00")) + o_prof

                        day_key = o.date_created_meli.date().isoformat()
                        bucket = daily.setdefault(day_key, {"revenue": 0.0, "profit": 0.0})
                        bucket["revenue"] = round(bucket["revenue"] + float(o_rev), 2)
                        bucket["profit"] = round(bucket["profit"] + float(o_prof), 2)

                    return {
                        "source": "erp_orders",
                        "revenue": rev,
                        "profit": profit if has_profit_data else None,
                        "units_sold": units,
                        "orders_count": orders_cnt,
                        "profit_nature": "confirmed" if has_profit_data else "unavailable",
                        "daily": daily,
                    }

            # Complemento con snapshots MeLi Growth cuando no existen órdenes ERP
            snap_stmt = select(GrowthMeliOrderSnapshot).where(
                GrowthMeliOrderSnapshot.company_id == company_id,
                GrowthMeliOrderSnapshot.status.notin_(["cancelled"]),
                GrowthMeliOrderSnapshot.meli_date_created >= w_from,
                GrowthMeliOrderSnapshot.meli_date_created <= w_to,
            )
            if meli_account_id is not None:
                snap_stmt = snap_stmt.where(GrowthMeliOrderSnapshot.meli_account_id == meli_account_id)
            snaps = list((await db.execute(snap_stmt)).scalars().all())
            for s in snaps:
                s_items = list(s.order_items or [])
                if sku_filter or cat_filter:
                    matched = [
                        it
                        for it in s_items
                        if (
                            not sku_filter
                            or sku_filter in str(it.get("seller_sku") or item_to_sku.get(str(it.get("item_id") or ""), "") or "").upper()
                        )
                        and (not cat_filter or item_to_cat.get(str(it.get("item_id") or "")) == cat_filter)
                    ]
                    if not matched:
                        continue
                    s_units = sum(int(it.get("quantity") or 0) for it in matched)
                    s_rev = _d(s.total_amount)
                else:
                    s_units = sum(int(it.get("quantity") or 1) for it in s_items) if s_items else 1
                    s_rev = _d(s.total_amount)
                orders_cnt += 1
                rev += s_rev
                units += s_units
                day_key = s.meli_date_created.date().isoformat()
                bucket = daily.setdefault(day_key, {"revenue": 0.0, "profit": 0.0})
                bucket["revenue"] = round(bucket["revenue"] + float(s_rev), 2)

            return {
                "source": "meli_order_snapshots" if orders_cnt else "none",
                "revenue": rev,
                "profit": None,
                "units_sold": units,
                "orders_count": orders_cnt,
                "profit_nature": "unavailable",
                "daily": daily,
            }

        curr_sales = await _aggregate_sales(dt_from, dt_to)
        prev_sales = await _aggregate_sales(p_dt_from, p_dt_to) if compare else {
            "revenue": None, "profit": None, "units_sold": None, "orders_count": None
        }

        curr_rev_f = _r2(curr_sales["revenue"]) if curr_sales["orders_count"] > 0 else 0.0
        prev_rev_f = (
            _r2(prev_sales["revenue"])
            if (compare and prev_sales["revenue"] is not None and (prev_sales.get("orders_count") or 0) > 0)
            else None
        )
        curr_prof_f = _r2(curr_sales["profit"])
        prev_prof_f = _r2(prev_sales["profit"]) if compare else None
        curr_margin = (
            round((curr_prof_f / curr_rev_f) * 100.0, 2)
            if (curr_prof_f is not None and curr_rev_f > 0)
            else None
        )
        prev_margin = (
            round((prev_prof_f / prev_rev_f) * 100.0, 2)
            if (prev_prof_f is not None and prev_rev_f is not None and prev_rev_f > 0)
            else None
        )

        # 5. Visitas y conversión (nunca inventar si no hay métricas de visitas)
        async def _aggregate_visits(v_from: date, v_to: date) -> int | None:
            v_stmt = select(GrowthMeliVisitMetric).where(
                GrowthMeliVisitMetric.company_id == company_id,
                GrowthMeliVisitMetric.metric_date >= v_from,
                GrowthMeliVisitMetric.metric_date <= v_to,
            )
            if meli_account_id is not None:
                v_stmt = v_stmt.where(GrowthMeliVisitMetric.meli_account_id == meli_account_id)
            rows = list((await db.execute(v_stmt)).scalars().all())
            if sku_filter or cat_filter:
                rows = [r for r in rows if r.meli_item_id in filtered_item_ids]
            if not rows:
                return None
            return sum(int(r.visits_count or 0) for r in rows)

        curr_visits = await _aggregate_visits(d_from, d_to)
        prev_visits = await _aggregate_visits(prev_from, prev_to) if compare else None

        curr_conv = (
            round((curr_sales["units_sold"] / curr_visits) * 100.0, 2)
            if (curr_visits is not None and curr_visits > 0)
            else None
        )
        prev_conv = (
            round((prev_sales["units_sold"] / prev_visits) * 100.0, 2)
            if (compare and prev_visits is not None and prev_visits > 0 and prev_sales.get("units_sold") is not None)
            else None
        )

        # 6. Inventario real (ERP Warehouse Inventory o fallback a GrowthMeliListing)
        inv_rows = (
            await db.execute(
                select(Product, ProductVariant, Inventory)
                .join(ProductVariant, ProductVariant.product_id == Product.id)
                .join(Inventory, Inventory.variant_id == ProductVariant.id)
                .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
                .where(Product.company_id == company_id, Warehouse.company_id == company_id)
            )
        ).all()
        if inv_rows and not cat_filter:
            inv_units = sum(
                int(inv.quantity_available or 0)
                for _, var, inv in inv_rows
                if not sku_filter or (var.sku and sku_filter in var.sku.upper())
            )
            low_stock_skus = [
                {"sku": var.sku, "name": prod.name, "available": int(inv.quantity_available or 0)}
                for prod, var, inv in inv_rows
                if int(inv.quantity_available or 0) <= max(int(inv.safety_stock or 0), 5)
                and (not sku_filter or (var.sku and sku_filter in var.sku.upper()))
            ]
        else:
            inv_units = sum(int(lst.available_quantity or 0) for lst in filtered_listings)
            low_stock_skus = [
                {"sku": lst.seller_custom_field or lst.meli_item_id, "name": lst.title, "available": int(lst.available_quantity or 0)}
                for lst in filtered_listings
                if int(lst.available_quantity or 0) <= 5
            ]

        # 7. Inteligencia competitiva
        comp_stmt = select(GrowthCompetitiveAnalysis).where(
            GrowthCompetitiveAnalysis.company_id == company_id,
            GrowthCompetitiveAnalysis.is_latest.is_(True),
        )
        if meli_account_id is not None:
            comp_stmt = comp_stmt.where(GrowthCompetitiveAnalysis.meli_account_id == meli_account_id)
        comp_rows = [
            c
            for c in (await db.execute(comp_stmt)).scalars().all()
            if (not sku_filter and not cat_filter) or c.meli_item_id in filtered_item_ids
        ]

        # 8. Publicaciones por optimizar
        opt_stmt = select(GrowthListingOptimization).where(
            GrowthListingOptimization.company_id == company_id,
            GrowthListingOptimization.is_latest.is_(True),
        )
        if meli_account_id is not None:
            opt_stmt = opt_stmt.where(GrowthListingOptimization.meli_account_id == meli_account_id)
        opt_rows = [
            o
            for o in (await db.execute(opt_stmt)).scalars().all()
            if (not sku_filter and not cat_filter) or o.meli_item_id in filtered_item_ids
        ]
        listings_to_optimize = [
            {
                "id": str(o.id),
                "meli_item_id": o.meli_item_id,
                "original_title": o.original_title,
                "quality_score": int(o.overall_quality_score or 0),
                "classification": o.quality_classification,
                "approval_status": o.approval_status,
            }
            for o in sorted(opt_rows, key=lambda x: x.overall_quality_score)
            if int(o.overall_quality_score or 0) < 85 or o.approval_status == "pending_review"
        ]

        # 9. Recomendaciones de precios
        price_stmt = select(GrowthPricingProposal).where(
            GrowthPricingProposal.company_id == company_id,
            GrowthPricingProposal.is_latest.is_(True),
        )
        if meli_account_id is not None:
            price_stmt = price_stmt.where(GrowthPricingProposal.meli_account_id == meli_account_id)
        price_rows = [
            p
            for p in (await db.execute(price_stmt)).scalars().all()
            if (not sku_filter or (p.seller_sku and sku_filter in p.seller_sku.upper()))
            and (not cat_filter or p.meli_item_id in filtered_item_ids)
        ]

        # 10. Rendimiento publicitario (estrictamente atribuido vs total)
        ads_stmt = select(GrowthAdsCampaignAnalysis).where(
            GrowthAdsCampaignAnalysis.company_id == company_id,
            GrowthAdsCampaignAnalysis.is_latest.is_(True),
        )
        if meli_account_id is not None:
            ads_stmt = ads_stmt.where(GrowthAdsCampaignAnalysis.meli_account_id == meli_account_id)
        ads_rows = list((await db.execute(ads_stmt)).scalars().all())
        ad_spend = sum((_d(c.ad_spend) for c in ads_rows), Decimal("0.00"))
        attr_revs = [_d(c.attributed_revenue) for c in ads_rows if c.attributed_revenue is not None]
        attr_rev_sum = sum(attr_revs, Decimal("0.00")) if attr_revs else None
        roas_val = (
            float(round(attr_rev_sum / ad_spend, 2))
            if (attr_rev_sum is not None and ad_spend > 0)
            else None
        )
        acos_val = (
            float(round((ad_spend / attr_rev_sum) * Decimal("100"), 2))
            if (attr_rev_sum is not None and attr_rev_sum > 0)
            else None
        )
        ads_rec_stmt = select(GrowthAdsRecommendation).where(
            GrowthAdsRecommendation.company_id == company_id,
            GrowthAdsRecommendation.approval_status == "pending_approval",
        )
        if meli_account_id is not None:
            ads_rec_stmt = ads_rec_stmt.where(GrowthAdsRecommendation.meli_account_id == meli_account_id)
        ads_pending_recs = len((await db.execute(ads_rec_stmt)).scalars().all())

        # 11. Oportunidades detectadas
        opp_stmt = (
            select(GrowthSalesOpportunity)
            .where(
                GrowthSalesOpportunity.company_id == company_id,
                GrowthSalesOpportunity.is_latest.is_(True),
            )
            .order_by(desc(GrowthSalesOpportunity.priority_score))
        )
        if meli_account_id is not None:
            opp_stmt = opp_stmt.where(GrowthSalesOpportunity.meli_account_id == meli_account_id)
        opp_rows = [
            o
            for o in (await db.execute(opp_stmt)).scalars().all()
            if (not sku_filter or (o.seller_sku and sku_filter in o.seller_sku.upper()))
            and (not cat_filter or o.meli_item_id in filtered_item_ids)
        ]

        # 12. Recomendaciones del agente IA
        ai_stmt = (
            select(GrowthAiAgentRecommendation)
            .where(GrowthAiAgentRecommendation.company_id == company_id)
            .order_by(desc(GrowthAiAgentRecommendation.created_at), GrowthAiAgentRecommendation.priority_rank)
        )
        if meli_account_id is not None:
            ai_stmt = ai_stmt.where(GrowthAiAgentRecommendation.meli_account_id == meli_account_id)
        ai_recs = [
            r
            for r in (await db.execute(ai_stmt.limit(30))).scalars().all()
            if (not sku_filter or (r.target_sku and sku_filter in r.target_sku.upper()))
            and (not cat_filter or (r.meli_item_id and r.meli_item_id in filtered_item_ids))
        ]

        # 13. Autorizaciones pendientes & Historial de resultados (Approval Center)
        ac_stmt = (
            select(GrowthApprovalProposal)
            .where(GrowthApprovalProposal.company_id == company_id)
            .order_by(desc(GrowthApprovalProposal.created_at))
        )
        if meli_account_id is not None:
            ac_stmt = ac_stmt.where(GrowthApprovalProposal.meli_account_id == meli_account_id)
        ac_props = list((await db.execute(ac_stmt)).scalars().all())
        pending_auths = [p for p in ac_props if p.status == "pending"]
        approved_count = sum(1 for p in ac_props if p.status in {"approved", "executed", "recovered"})

        # También contar decisiones aprobadas en Approval Center / AI Agent
        dec_approve_count = len(
            (
                await db.execute(
                    select(GrowthApprovalDecision).where(
                        GrowthApprovalDecision.company_id == company_id,
                        GrowthApprovalDecision.decision == "approve",
                    )
                )
            )
            .scalars()
            .all()
        )
        ai_approved_count = sum(1 for r in ai_recs if r.status == "approved")
        total_approved_recommendations = max(approved_count, dec_approve_count) + ai_approved_count

        exec_stmt = (
            select(GrowthApprovalExecutionLog)
            .where(GrowthApprovalExecutionLog.company_id == company_id)
            .order_by(desc(GrowthApprovalExecutionLog.executed_at))
        )
        if meli_account_id is not None:
            exec_stmt = exec_stmt.where(GrowthApprovalExecutionLog.meli_account_id == meli_account_id)
        exec_logs = list((await db.execute(exec_stmt.limit(30))).scalars().all())
        succeeded_execs = sum(1 for e in exec_logs if e.status == "succeeded")
        recovered_execs = sum(1 for e in exec_logs if e.status == "recovered")

        # 14. Productos ganadores vs productos con problemas (basados en evidencia real)
        winning_products: list[dict[str, Any]] = []
        problem_products: list[dict[str, Any]] = []
        for p in price_rows:
            margin_v = float(p.current_margin_pct) if p.current_margin_pct is not None else None
            if p.insufficient_margin or (p.available_quantity or 0) <= 3:
                problem_products.append(
                    {
                        "meli_item_id": p.meli_item_id,
                        "sku": p.seller_sku,
                        "title": p.title,
                        "issue": "margen_insuficiente" if p.insufficient_margin else "stock_critico",
                        "margin_pct": margin_v,
                        "available_quantity": p.available_quantity,
                    }
                )
            elif margin_v is not None and margin_v >= 20.0:
                winning_products.append(
                    {
                        "meli_item_id": p.meli_item_id,
                        "sku": p.seller_sku,
                        "title": p.title,
                        "margin_pct": margin_v,
                        "units_sold_30d": p.units_sold_30d,
                        "net_profit_unit_mxn": _r2(p.current_net_profit),
                    }
                )
        for ls in low_stock_skus[:5]:
            if not any(pp["sku"] == ls["sku"] for pp in problem_products):
                problem_products.append(
                    {
                        "meli_item_id": ls["sku"],
                        "sku": ls["sku"],
                        "title": ls["name"],
                        "issue": "stock_bajo",
                        "margin_pct": None,
                        "available_quantity": ls["available"],
                    }
                )

        # 15. Construir los 12 Indicadores oficiales diferenciando Confirmados vs Estimados
        rev_d, rev_dp = _delta(curr_rev_f, prev_rev_f)
        prof_d, prof_dp = _delta(curr_prof_f, prev_prof_f)
        marg_d, marg_dp = _delta(curr_margin, prev_margin)
        vis_d, vis_dp = _delta(curr_visits, prev_visits)
        conv_d, conv_dp = _delta(curr_conv, prev_conv)
        units_d, units_dp = _delta(
            curr_sales["units_sold"],
            prev_sales["units_sold"] if compare and prev_sales.get("orders_count") else None,
        )

        indicators = [
            {
                "key": "sales",
                "label": "Ventas Confirmadas",
                "value": curr_rev_f,
                "unit": "MXN",
                "data_nature": "confirmed",
                "previous_value": prev_rev_f,
                "delta_value": rev_d,
                "delta_pct": rev_dp,
                "source_note": f"Fuente: {curr_sales['source']} ({curr_sales['orders_count']} órdenes).",
            },
            {
                "key": "net_profit",
                "label": "Utilidad Neta",
                "value": curr_prof_f,
                "unit": "MXN",
                "data_nature": curr_sales["profit_nature"],
                "previous_value": prev_prof_f,
                "delta_value": prof_d,
                "delta_pct": prof_dp,
                "source_note": "Calculado desde costos reales y comisiones ERP."
                if curr_prof_f is not None
                else "No disponible: faltan costos reales de adquisición en las órdenes del periodo.",
            },
            {
                "key": "margin_pct",
                "label": "Margen Neto",
                "value": curr_margin,
                "unit": "pct",
                "data_nature": "confirmed" if curr_margin is not None else "unavailable",
                "previous_value": prev_margin,
                "delta_value": marg_d,
                "delta_pct": marg_dp,
                "source_note": "Utilidad neta / ventas confirmadas."
                if curr_margin is not None
                else "No disponible sin costos reales.",
            },
            {
                "key": "conversion_pct",
                "label": "Tasa de Conversión",
                "value": curr_conv,
                "unit": "pct",
                "data_nature": "estimated" if curr_conv is not None else "unavailable",
                "previous_value": prev_conv,
                "delta_value": conv_d,
                "delta_pct": conv_dp,
                "source_note": "Estimación: unidades vendidas / visitas autorizadas."
                if curr_conv is not None
                else "No disponible: sin métricas de visitas autorizadas en el rango.",
            },
            {
                "key": "visits",
                "label": "Visitas",
                "value": curr_visits,
                "unit": "count",
                "data_nature": "confirmed" if curr_visits is not None else "unavailable",
                "previous_value": prev_visits,
                "delta_value": vis_d,
                "delta_pct": vis_dp,
                "source_note": "Visitas reportadas por API oficial de Mercado Libre."
                if curr_visits is not None
                else "No disponible: sin snapshots de visitas.",
            },
            {
                "key": "units_sold",
                "label": "Productos Vendidos",
                "value": curr_sales["units_sold"],
                "unit": "count",
                "data_nature": "confirmed",
                "previous_value": prev_sales.get("units_sold") if compare and prev_sales.get("orders_count") else None,
                "delta_value": units_d,
                "delta_pct": units_dp,
                "source_note": "Unidades en órdenes válidas del periodo.",
            },
            {
                "key": "roas",
                "label": "ROAS Publicitario",
                "value": roas_val,
                "unit": "ratio",
                "data_nature": "confirmed" if roas_val is not None else "unavailable",
                "previous_value": None,
                "delta_value": None,
                "delta_pct": None,
                "source_note": "Ingresos atribuidos a Product Ads / inversión publicitaria."
                if roas_val is not None
                else "No disponible: sin atribución publicitaria verificada.",
            },
            {
                "key": "acos_pct",
                "label": "ACOS Publicitario",
                "value": acos_val,
                "unit": "pct",
                "data_nature": "confirmed" if acos_val is not None else "unavailable",
                "previous_value": None,
                "delta_value": None,
                "delta_pct": None,
                "source_note": "Inversión publicitaria / ingresos atribuidos."
                if acos_val is not None
                else "No disponible sin ingresos atribuidos.",
            },
            {
                "key": "inventory_units",
                "label": "Inventario Disponible",
                "value": inv_units,
                "unit": "count",
                "data_nature": "confirmed",
                "previous_value": None,
                "delta_value": None,
                "delta_pct": None,
                "source_note": f"{len(low_stock_skus)} SKU(s) en stock bajo o agotado.",
            },
            {
                "key": "opportunities_detected",
                "label": "Oportunidades Detectadas",
                "value": len(opp_rows),
                "unit": "count",
                "data_nature": "confirmed",
                "previous_value": None,
                "delta_value": None,
                "delta_pct": None,
                "source_note": "Oportunidades activas con evidencia verificable.",
            },
            {
                "key": "approved_recommendations",
                "label": "Recomendaciones Aprobadas",
                "value": total_approved_recommendations,
                "unit": "count",
                "data_nature": "confirmed",
                "previous_value": None,
                "delta_value": None,
                "delta_pct": None,
                "source_note": "Aprobaciones humanas registradas en backend.",
            },
            {
                "key": "action_results",
                "label": "Resultados de Acciones",
                "value": succeeded_execs,
                "unit": "count",
                "data_nature": "confirmed",
                "previous_value": None,
                "delta_value": None,
                "delta_pct": None,
                "source_note": f"{succeeded_execs} ejecutadas con verificación y {recovered_execs} revertidas.",
            },
        ]

        # 16. Ensamblar las 12 Secciones solicitadas
        daily_series = [
            {"date": k, "revenue": v["revenue"], "profit": v["profit"]}
            for k, v in sorted(curr_sales["daily"].items())
        ]

        sections = {
            "growth_summary": {
                "active_accounts": len(active_acct_ids),
                "listings_tracked": len(filtered_listings),
                "sales_delta_pct": rev_dp,
                "opportunities_high": sum(1 for o in opp_rows if o.classification == "oportunidad_alta"),
                "pending_authorizations": len(pending_auths),
                "data_availability_note": (
                    f"Última sincronización: {last_sync_at.isoformat()}"
                    if last_sync_at
                    else "Sin sincronización registrada aún con Mercado Libre."
                ),
            },
            "sales_and_profitability": {
                "revenue_mxn": curr_rev_f,
                "previous_revenue_mxn": prev_rev_f,
                "net_profit_mxn": curr_prof_f,
                "profit_nature": curr_sales["profit_nature"],
                "margin_pct": curr_margin,
                "orders_count": curr_sales["orders_count"],
                "units_sold": curr_sales["units_sold"],
                "daily_series": daily_series,
            },
            "winning_products": winning_products[:10],
            "problem_products": problem_products[:10],
            "competitive_intelligence": {
                "analyzed_count": len(comp_rows),
                "avg_opportunity_score": round(
                    sum(int(c.opportunity_score or 0) for c in comp_rows) / len(comp_rows), 1
                )
                if comp_rows
                else None,
                "growth_potential_count": sum(1 for c in comp_rows if c.growth_potential),
                "items": [
                    {
                        "meli_item_id": c.meli_item_id,
                        "title": c.title,
                        "own_price": _r2(c.my_price),
                        "comp_median_price": _r2(c.comp_median_price),
                        "opportunity_score": int(c.opportunity_score or 0),
                        "classification": c.classification,
                    }
                    for c in sorted(comp_rows, key=lambda x: x.opportunity_score, reverse=True)[:8]
                ],
            },
            "listings_to_optimize": listings_to_optimize[:10],
            "pricing_recommendations": [
                {
                    "id": str(p.id),
                    "meli_item_id": p.meli_item_id,
                    "sku": p.seller_sku,
                    "current_price": _r2(p.current_price),
                    "recommended_price": _r2(p.recommended_price),
                    "current_margin_pct": float(p.current_margin_pct) if p.current_margin_pct is not None else None,
                    "recommended_margin_pct": float(p.recommended_margin_pct) if p.recommended_margin_pct is not None else None,
                    "approval_status": p.approval_status,
                }
                for p in price_rows[:10]
            ],
            "advertising_performance": {
                "campaigns_count": len(ads_rows),
                "ad_spend_mxn": _r2(ad_spend),
                "attributed_revenue_mxn": _r2(attr_rev_sum),
                "roas": roas_val,
                "acos_pct": acos_val,
                "pending_recommendations": ads_pending_recs,
                "campaigns": [
                    {
                        "campaign_id": c.campaign_id,
                        "campaign_name": c.campaign_name,
                        "ad_spend_mxn": _r2(c.ad_spend),
                        "attributed_revenue_mxn": _r2(c.attributed_revenue),
                        "roas": float(c.roas) if c.roas is not None else None,
                        "acos_pct": float(c.acos_pct) if c.acos_pct is not None else None,
                        "performance_status": c.performance_status,
                    }
                    for c in ads_rows[:8]
                ],
            },
            "detected_opportunities": [
                {
                    "id": str(o.id),
                    "meli_item_id": o.meli_item_id,
                    "sku": o.seller_sku,
                    "classification": o.classification,
                    "opportunity_type": o.opportunity_type,
                    "priority_score": int(o.priority_score or 0),
                    "estimated_impact_mxn": _r2(o.estimated_impact_mxn),
                    "impact_nature": "estimated",
                }
                for o in opp_rows[:10]
            ],
            "ai_agent_recommendations": [
                {
                    "id": str(r.id),
                    "priority_rank": r.priority_rank,
                    "priority_score": float(r.priority_score),
                    "agent_role": r.agent_role,
                    "title": r.title,
                    "status": r.status,
                    "confidence_label": r.confidence_label,
                }
                for r in ai_recs[:10]
            ],
            "pending_authorizations": [
                {
                    "id": str(p.id),
                    "action_type": p.action_type,
                    "target_resource_id": p.target_resource_id,
                    "title": p.title,
                    "risk_level": p.risk_level,
                    "estimated_financial_impact_mxn": _r2(p.estimated_financial_impact_mxn),
                    "expires_at": p.expires_at.isoformat(),
                }
                for p in pending_auths[:10]
            ],
            "results_history": [
                {
                    "id": str(e.id),
                    "proposal_id": str(e.proposal_id),
                    "action_type": e.action_type,
                    "operation_kind": e.operation_kind,
                    "status": e.status,
                    "verification_passed": e.verification_passed,
                    "meli_http_status": e.meli_http_status,
                    "executed_at": e.executed_at.isoformat(),
                }
                for e in exec_logs[:12]
            ],
        }

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "last_sync_at": last_sync_at.isoformat() if last_sync_at else None,
            "period": {
                "preset": preset,
                "date_from": d_from.isoformat(),
                "date_to": d_to.isoformat(),
                "previous_date_from": prev_from.isoformat() if compare else None,
                "previous_date_to": prev_to.isoformat() if compare else None,
            },
            "filters_applied": {
                "meli_account_id": str(meli_account_id) if meli_account_id else None,
                "sku": sku_filter,
                "category_id": cat_filter,
                "compare": compare,
            },
            "filter_options": {
                "accounts": [
                    {"id": str(a.id), "nickname": a.nickname or str(a.meli_user_id)} for a in accts
                ],
                "categories": available_categories,
                "skus": available_skus,
            },
            "indicators": indicators,
            "sections": sections,
        }

    async def refresh_data(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID | None = None,
        rescan_opportunities: bool = True,
    ) -> int:
        """Actualiza detección interna de oportunidades sin alterar operaciones comerciales."""
        if not rescan_opportunities:
            return 0
        stmt = select(MeliAccount).where(MeliAccount.company_id == company_id)
        if meli_account_id is not None:
            stmt = stmt.where(MeliAccount.id == meli_account_id)
        accounts = list((await db.execute(stmt)).scalars().all())
        svc = SalesOpportunitiesService()
        total_scanned = 0
        for acct in accounts:
            res = await svc.scan_account_opportunities(
                db, company_id=company_id, meli_account_id=acct.id
            )
            total_scanned += int(res.get("listings_scanned") or 0)
        await db.flush()
        return total_scanned

    @staticmethod
    def build_csv_report(overview: dict[str, Any]) -> str:
        """Exporta indicadores y resumen de secciones a CSV verificable (confirmado vs estimado)."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Indicador",
                "Valor Actual",
                "Unidad",
                "Naturaleza del Dato",
                "Valor Periodo Anterior",
                "Delta",
                "Delta %",
                "Nota / Fuente",
            ]
        )
        for ind in overview.get("indicators") or []:
            writer.writerow(
                [
                    ind["label"],
                    "" if ind["value"] is None else ind["value"],
                    ind["unit"],
                    ind["data_nature"],
                    "" if ind["previous_value"] is None else ind["previous_value"],
                    "" if ind["delta_value"] is None else ind["delta_value"],
                    "" if ind["delta_pct"] is None else ind["delta_pct"],
                    ind["source_note"],
                ]
            )
        writer.writerow([])
        writer.writerow(["Ultima Sincronizacion", overview.get("last_sync_at") or "No disponible"])
        writer.writerow(
            [
                "Periodo",
                f"{overview['period']['date_from']} -> {overview['period']['date_to']}",
            ]
        )
        return buf.getvalue()
