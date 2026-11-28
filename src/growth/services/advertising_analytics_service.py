"""Servicio de ADVERTISING ANALYTICS con control de permisos, atribución real y aprobaciones."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import (
    MeliAPIException,
    MeliPermissionDeniedError,
    MeliResourceNotFoundException,
)
from src.growth.models.advertising_analytics import (
    GrowthAdsBudgetGuardrail,
    GrowthAdsCampaignAnalysis,
    GrowthAdsProductPerformance,
    GrowthAdsRecommendation,
)
from src.growth.models.competitive_intelligence import GrowthCompetitiveAnalysis
from src.growth.models.meli_integration import (
    GrowthMeliAccountAuth,
    GrowthMeliOrderSnapshot,
)
from src.growth.models.pricing_engine import GrowthPricingProposal
from src.growth.services.advertising_engine import (
    AdsGuardrailLimits,
    build_budget_reallocation_plan,
    compare_ad_periods,
    compute_ad_performance_metrics,
    q2,
    simulate_ad_investment,
)
from src.models.meli_account import MeliAccount

logger = logging.getLogger(__name__)


def _to_dec(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def _to_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


class AdvertisingAnalyticsService:
    """Analiza campañas e ítems de Product Ads respetando permisos, límites y aprobación humana."""

    def __init__(
        self,
        *,
        auth_service: GrowthMeliAuthService | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http_transport = http_transport
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)

    async def get_or_create_guardrail(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
    ) -> GrowthAdsBudgetGuardrail:
        row = (
            await db.execute(
                select(GrowthAdsBudgetGuardrail).where(
                    GrowthAdsBudgetGuardrail.company_id == company_id,
                    GrowthAdsBudgetGuardrail.meli_account_id == meli_account_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = GrowthAdsBudgetGuardrail(
                company_id=company_id,
                meli_account_id=meli_account_id,
                auto_apply_blocked=True,
            )
            db.add(row)
            await db.flush()
        return row

    async def upsert_guardrail(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        payload: dict[str, Any],
    ) -> GrowthAdsBudgetGuardrail:
        row = await self.get_or_create_guardrail(
            db, company_id=company_id, meli_account_id=meli_account_id
        )
        for k, v in payload.items():
            if hasattr(row, k) and v is not None:
                setattr(row, k, v)
        row.auto_apply_blocked = True
        await db.flush()
        return row

    @staticmethod
    def _to_limits(row: GrowthAdsBudgetGuardrail) -> AdsGuardrailLimits:
        return AdsGuardrailLimits(
            max_daily_budget_mxn=Decimal(str(row.max_daily_budget_mxn)),
            max_monthly_budget_mxn=Decimal(str(row.max_monthly_budget_mxn)),
            max_campaign_budget_mxn=Decimal(str(row.max_campaign_budget_mxn)),
            max_target_acos_pct=Decimal(str(row.max_target_acos_pct)),
            min_acceptable_roas=Decimal(str(row.min_acceptable_roas)),
        )

    async def _get_total_account_revenue(
        self,
        db: AsyncSession,
        *,
        meli_account_id: UUID,
        date_from: date,
        date_to: date,
    ) -> Decimal | None:
        start_dt = datetime.combine(date_from, datetime.min.time(), tzinfo=timezone.utc)
        end_dt = datetime.combine(date_to, datetime.max.time(), tzinfo=timezone.utc)
        orders = list(
            (
                await db.execute(
                    select(GrowthMeliOrderSnapshot).where(
                        GrowthMeliOrderSnapshot.meli_account_id == meli_account_id,
                        GrowthMeliOrderSnapshot.meli_date_created >= start_dt,
                        GrowthMeliOrderSnapshot.meli_date_created <= end_dt,
                        GrowthMeliOrderSnapshot.status != "cancelled",
                    )
                )
            )
            .scalars()
            .all()
        )
        if not orders:
            any_orders = (
                await db.execute(
                    select(GrowthMeliOrderSnapshot.id).where(GrowthMeliOrderSnapshot.meli_account_id == meli_account_id).limit(1)
                )
            ).scalar_one_or_none()
            return Decimal("0.00") if any_orders is not None else None
        return q2(sum((Decimal(str(o.total_amount)) for o in orders), Decimal("0.00")))

    async def _get_pre_ads_margins_map(
        self,
        db: AsyncSession,
        *,
        meli_account_id: UUID,
    ) -> dict[str, Decimal]:
        margins: dict[str, Decimal] = {}
        comps = (
            await db.execute(
                select(GrowthCompetitiveAnalysis).where(
                    GrowthCompetitiveAnalysis.meli_account_id == meli_account_id,
                    GrowthCompetitiveAnalysis.is_latest.is_(True),
                )
            )
        ).scalars().all()
        for c in comps:
            if c.net_margin_pct is not None:
                margins[c.meli_item_id] = Decimal(str(c.net_margin_pct))

        props = (
            await db.execute(
                select(GrowthPricingProposal).where(
                    GrowthPricingProposal.meli_account_id == meli_account_id,
                    GrowthPricingProposal.is_latest.is_(True),
                )
            )
        ).scalars().all()
        for p in props:
            if p.current_margin_pct is not None:
                margins[p.meli_item_id] = Decimal(str(p.current_margin_pct))
        return margins

    # ------------------------------------------------------------------
    # Análisis oficial de campañas y productos anunciados
    # ------------------------------------------------------------------

    async def analyze_account_ads(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        days: int = 30,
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

        guardrail = await self.get_or_create_guardrail(
            db, company_id=company_id, meli_account_id=account.id
        )
        limits = self._to_limits(guardrail)

        today = datetime.now(timezone.utc).date()
        date_to = today
        date_from = today - timedelta(days=days)
        prev_to = date_from - timedelta(days=1)
        prev_from = prev_to - timedelta(days=days)

        auth_rec = (
            await db.execute(select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.meli_account_id == account.id))
        ).scalar_one_or_none()

        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=account.id,
            company_id=company_id,
            auth_service=self.auth_service,
            http_transport=self._http_transport,
        ) as client:
            try:
                advertisers = await client.get_product_ads_advertisers()
            except (MeliPermissionDeniedError, MeliResourceNotFoundException) as exc:
                if auth_rec is not None:
                    auth_rec.can_read_ads = False
                    auth_rec.advertiser_id = None
                    await db.flush()
                return {
                    "meli_account_id": str(account.id),
                    "permission_available": False,
                    "reason": str(exc),
                    "campaigns_analyzed": 0,
                    "products_analyzed": 0,
                    "recommendations_generated": 0,
                    "auto_changes_applied": False,
                }

            if not advertisers:
                if auth_rec is not None:
                    auth_rec.can_read_ads = False
                    auth_rec.advertiser_id = None
                    await db.flush()
                return {
                    "meli_account_id": str(account.id),
                    "permission_available": False,
                    "reason": "La cuenta no cuenta con anunciantes Product Ads habilitados.",
                    "campaigns_analyzed": 0,
                    "products_analyzed": 0,
                    "recommendations_generated": 0,
                    "auto_changes_applied": False,
                }

            advertiser_id = int(advertisers[0]["advertiser_id"])
            if auth_rec is not None:
                auth_rec.can_read_ads = True
                auth_rec.advertiser_id = advertiser_id

            curr_resp = await client.get_product_ads_campaigns(advertiser_id, date_from=date_from, date_to=date_to)
            curr_campaigns = list(curr_resp.get("results") or [])

            prev_by_cid: dict[int, dict[str, Any]] = {}
            try:
                prev_resp = await client.get_product_ads_campaigns(advertiser_id, date_from=prev_from, date_to=prev_to)
                for pc in prev_resp.get("results") or []:
                    prev_by_cid[int(pc["id"])] = pc
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                prev_by_cid = {}

            ads_items: list[dict[str, Any]] = []
            try:
                ads_resp = await client.get_product_ads_ads(advertiser_id, date_from=date_from, date_to=date_to)
                ads_items = list(ads_resp.get("results") or [])
            except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                try:
                    items_resp = await client.get_product_ads_items(advertiser_id, date_from=date_from, date_to=date_to)
                    ads_items = list(items_resp.get("results") or [])
                except (MeliPermissionDeniedError, MeliResourceNotFoundException, MeliAPIException):
                    ads_items = []

        # Consolidar ventas totales de la cuenta y márgenes reales
        total_acct_rev = await self._get_total_account_revenue(
            db, meli_account_id=account.id, date_from=date_from, date_to=date_to
        )
        margins_map = await self._get_pre_ads_margins_map(db, meli_account_id=account.id)
        avg_margin: Decimal | None = None
        if margins_map:
            avg_margin = q2(sum(margins_map.values(), Decimal("0.00")) / Decimal(len(margins_map)))

        # Desmarcar snapshots anteriores
        await db.execute(
            update(GrowthAdsCampaignAnalysis)
            .where(GrowthAdsCampaignAnalysis.meli_account_id == account.id, GrowthAdsCampaignAnalysis.is_latest.is_(True))
            .values(is_latest=False)
        )
        await db.execute(
            update(GrowthAdsProductPerformance)
            .where(GrowthAdsProductPerformance.meli_account_id == account.id, GrowthAdsProductPerformance.is_latest.is_(True))
            .values(is_latest=False)
        )

        now = datetime.now(timezone.utc)
        saved_campaigns: list[GrowthAdsCampaignAnalysis] = []
        campaign_map_by_cid: dict[int, GrowthAdsCampaignAnalysis] = {}
        reallocation_inputs: list[dict[str, Any]] = []

        for camp in curr_campaigns:
            cid = int(camp["id"])
            m = camp.get("metrics") or {}
            spend = _to_dec(m.get("cost")) or Decimal("0.00")
            dir_rev = _to_dec(m.get("direct_amount"))
            ind_rev = _to_dec(m.get("indirect_amount"))
            tot_rev = _to_dec(m.get("total_amount"))
            impr = _to_int(m.get("prints"))
            clicks = _to_int(m.get("clicks"))
            d_units = _to_int(m.get("direct_units_quantity"))
            i_units = _to_int(m.get("indirect_units_quantity"))
            attr_units = (d_units or 0) + (i_units or 0) if (d_units is not None or i_units is not None) else None

            perf = compute_ad_performance_metrics(
                ad_spend=spend,
                direct_revenue=dir_rev,
                indirect_revenue=ind_rev,
                explicit_total_revenue=tot_rev,
                impressions=impr,
                clicks=clicks,
                attributed_units=attr_units,
                pre_ads_margin_pct=avg_margin,
                guardrails=limits,
            )

            prev_camp = prev_by_cid.get(cid)
            if prev_camp:
                pm = prev_camp.get("metrics") or {}
                p_spend = _to_dec(pm.get("cost")) or Decimal("0.00")
                p_perf = compute_ad_performance_metrics(
                    ad_spend=p_spend,
                    direct_revenue=_to_dec(pm.get("direct_amount")),
                    indirect_revenue=_to_dec(pm.get("indirect_amount")),
                    explicit_total_revenue=_to_dec(pm.get("total_amount")),
                    impressions=_to_int(pm.get("prints")),
                    clicks=_to_int(pm.get("clicks")),
                    attributed_units=None,
                    pre_ads_margin_pct=avg_margin,
                    guardrails=limits,
                )
                comparison = compare_ad_periods(
                    curr_spend=perf["ad_spend"],
                    curr_rev=perf["attributed_revenue"],
                    curr_roas=perf["roas"],
                    curr_acos=perf["acos_pct"],
                    prev_spend=p_perf["ad_spend"],
                    prev_rev=p_perf["attributed_revenue"],
                    prev_roas=p_perf["roas"],
                    prev_acos=p_perf["acos_pct"],
                )
            else:
                comparison = {"available": False, "notice": "Sin métricas del periodo previo"}

            attr_share: Decimal | None = None
            if perf["attributed_revenue"] is not None and total_acct_rev is not None and total_acct_rev > 0:
                attr_share = q2((perf["attributed_revenue"] / total_acct_rev) * Decimal("100"))

            row = GrowthAdsCampaignAnalysis(
                company_id=company_id,
                meli_account_id=account.id,
                advertiser_id=advertiser_id,
                campaign_id=cid,
                campaign_name=camp.get("name"),
                status=str(camp.get("status") or "unknown"),
                budget=_to_dec(camp.get("budget")),
                currency_id=str(camp.get("currency_id") or "MXN"),
                date_from=date_from,
                date_to=date_to,
                is_latest=True,
                ad_spend=perf["ad_spend"],
                attributed_units=attr_units,
                direct_revenue=dir_rev,
                indirect_revenue=ind_rev,
                attributed_revenue=perf["attributed_revenue"],
                total_account_revenue_period=total_acct_rev,
                attributed_share_of_total_pct=attr_share,
                roas=perf["roas"],
                acos_pct=perf["acos_pct"],
                cpc=perf["cpc"],
                impressions=impr,
                clicks=clicks,
                ctr_pct=perf["ctr_pct"],
                avg_product_margin_pct=avg_margin,
                estimated_net_profit_after_ads_mxn=perf["estimated_net_profit_after_ads_mxn"],
                performance_status=perf["performance_status"],
                period_comparison=comparison,
                missing_data_notices=perf["missing_data_notices"],
                analyzed_at=now,
            )
            db.add(row)
            saved_campaigns.append(row)
            await db.flush()
            campaign_map_by_cid[cid] = row
            reallocation_inputs.append(
                {
                    "campaign_id": cid,
                    "campaign_name": row.campaign_name,
                    "budget": row.budget,
                    "ad_spend": row.ad_spend,
                    "attributed_revenue": row.attributed_revenue,
                    "roas": row.roas,
                    "acos_pct": row.acos_pct,
                    "performance_status": row.performance_status,
                }
            )

        # Productos anunciados
        saved_products: list[GrowthAdsProductPerformance] = []
        product_recs: list[dict[str, Any]] = []
        for ad in ads_items:
            iid = str(ad.get("item_id") or ad.get("id") or "")
            if not iid:
                continue
            cid_raw = _to_int(ad.get("campaign_id"))
            pm = ad.get("metrics") or ad
            spend = _to_dec(pm.get("cost")) or Decimal("0.00")
            dir_rev = _to_dec(pm.get("direct_amount"))
            ind_rev = _to_dec(pm.get("indirect_amount"))
            tot_rev = _to_dec(pm.get("total_amount"))
            impr = _to_int(pm.get("prints"))
            clicks = _to_int(pm.get("clicks"))
            d_u = _to_int(pm.get("direct_units_quantity"))
            i_u = _to_int(pm.get("indirect_units_quantity"))
            attr_u = (d_u or 0) + (i_u or 0) if (d_u is not None or i_u is not None) else None

            pre_margin = margins_map.get(iid)
            ad_perf = compute_ad_performance_metrics(
                ad_spend=spend,
                direct_revenue=dir_rev,
                indirect_revenue=ind_rev,
                explicit_total_revenue=tot_rev,
                impressions=impr,
                clicks=clicks,
                attributed_units=attr_u,
                pre_ads_margin_pct=pre_margin,
                guardrails=limits,
            )

            eff_tag = "insufficient_data"
            if ad_perf["attributed_revenue"] is None:
                eff_tag = "insufficient_data"
            elif spend > 0 and ad_perf["attributed_revenue"] == 0:
                eff_tag = "no_conversions"
            elif pre_margin is not None and ad_perf["acos_pct"] is not None and ad_perf["acos_pct"] > pre_margin:
                eff_tag = "overspending_vs_margin"
                product_recs.append(
                    {
                        "campaign_id": cid_raw,
                        "meli_item_id": iid,
                        "recommendation_type": "pause_underperforming_item",
                        "title": f"Revisar/pausar anuncio deficitario en {iid}",
                        "rationale": f"ACOS del ítem ({ad_perf['acos_pct']}%) supera su margen pre-publicidad ({pre_margin}%).",
                        "evidence": {
                            "ad_spend": float(spend),
                            "attributed_revenue": float(ad_perf["attributed_revenue"]),
                            "acos_pct": float(ad_perf["acos_pct"]),
                            "pre_ads_margin_pct": float(pre_margin),
                        },
                        "within_investment_limits": True,
                        "limit_check_detail": "Recomendación de contención de pérdida sin exceder topes.",
                        "expected_impact_detail": f"Evita pérdida estimada de ${abs(ad_perf['estimated_net_profit_after_ads_mxn'] or Decimal('0'))} MXN.",
                    }
                )
            elif ad_perf["performance_status"] == "profitable":
                eff_tag = "star_winner"
            elif ad_perf["performance_status"] == "break_even":
                eff_tag = "profitable"

            parent_camp = campaign_map_by_cid.get(cid_raw) if cid_raw is not None else None
            p_row = GrowthAdsProductPerformance(
                company_id=company_id,
                meli_account_id=account.id,
                campaign_analysis_id=parent_camp.id if parent_camp else None,
                advertiser_id=advertiser_id,
                campaign_id=cid_raw,
                meli_item_id=iid,
                title=ad.get("title"),
                ad_status=ad.get("status"),
                date_from=date_from,
                date_to=date_to,
                is_latest=True,
                ad_spend=spend,
                attributed_units=attr_u,
                attributed_revenue=ad_perf["attributed_revenue"],
                roas=ad_perf["roas"],
                acos_pct=ad_perf["acos_pct"],
                cpc=ad_perf["cpc"],
                impressions=impr,
                clicks=clicks,
                pre_ads_margin_pct=pre_margin,
                break_even_acos_pct=pre_margin,
                estimated_net_profit_after_ads=ad_perf["estimated_net_profit_after_ads_mxn"],
                efficiency_tag=eff_tag,
                analyzed_at=now,
            )
            db.add(p_row)
            saved_products.append(p_row)

        # Centro de Recomendaciones (solo recomendaciones pendientes de aprobación humana!)
        plan_recs = build_budget_reallocation_plan(campaigns=reallocation_inputs, guardrails=limits)
        created_recs: list[GrowthAdsRecommendation] = []
        for rec_data in plan_recs + product_recs:
            rec = GrowthAdsRecommendation(
                company_id=company_id,
                meli_account_id=account.id,
                advertiser_id=advertiser_id,
                campaign_id=rec_data.get("campaign_id"),
                meli_item_id=rec_data.get("meli_item_id"),
                recommendation_type=rec_data["recommendation_type"],
                title=rec_data["title"][:255],
                rationale=rec_data["rationale"],
                evidence=rec_data["evidence"],
                current_budget=rec_data.get("current_budget"),
                recommended_budget=rec_data.get("recommended_budget"),
                budget_delta_mxn=rec_data.get("budget_delta_mxn"),
                within_investment_limits=bool(rec_data.get("within_investment_limits", True)),
                limit_check_detail=str(rec_data.get("limit_check_detail") or ""),
                expected_impact_detail=str(rec_data.get("expected_impact_detail") or ""),
                approval_status="pending_approval",
                applied_to_meli=False,
            )
            db.add(rec)
            created_recs.append(rec)

        await db.flush()
        return {
            "meli_account_id": str(account.id),
            "advertiser_id": advertiser_id,
            "permission_available": True,
            "campaigns_analyzed": len(saved_campaigns),
            "products_analyzed": len(saved_products),
            "recommendations_generated": len(created_recs),
            "total_account_revenue_period": float(total_acct_rev) if total_acct_rev is not None else None,
            "auto_changes_applied": False,
        }

    # ------------------------------------------------------------------
    # Centro de Recomendaciones (aprobación humana estricta + topes)
    # ------------------------------------------------------------------

    async def decide_recommendation(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        recommendation_id: UUID,
        actor_user_id: UUID,
        action: str,
        approved_budget: Decimal | None = None,
        notes: str | None = None,
    ) -> GrowthAdsRecommendation:
        rec = (
            await db.execute(
                select(GrowthAdsRecommendation).where(
                    GrowthAdsRecommendation.id == recommendation_id,
                    GrowthAdsRecommendation.company_id == company_id,
                )
            )
        ).scalar_one_or_none()
        if rec is None:
            raise MeliAPIException("Recomendación publicitaria no encontrada para esta empresa", status_code=404)

        guardrail = await self.get_or_create_guardrail(
            db, company_id=company_id, meli_account_id=rec.meli_account_id
        )
        now = datetime.now(timezone.utc)

        if action == "reject":
            rec.approval_status = "rejected"
            rec.decision_notes = notes
            rec.decided_by_user_id = actor_user_id
            rec.decided_at = now
            rec.applied_to_meli = False
            await db.flush()
            return rec

        target_budget = approved_budget if approved_budget is not None else rec.recommended_budget
        if target_budget is not None:
            if target_budget > guardrail.max_campaign_budget_mxn:
                raise MeliAPIException(
                    f"Presupuesto (${target_budget}) supera el límite máximo por campaña (${guardrail.max_campaign_budget_mxn}).",
                    status_code=422,
                )
            if target_budget > guardrail.max_daily_budget_mxn:
                raise MeliAPIException(
                    f"Presupuesto (${target_budget}) supera el límite máximo diario (${guardrail.max_daily_budget_mxn}).",
                    status_code=422,
                )

        if action == "approve":
            rec.approval_status = "approved"
            rec.human_approved_budget = target_budget
        elif action == "modify_and_approve":
            if approved_budget is None:
                raise MeliAPIException("Debes indicar approved_budget al modificar y aprobar", status_code=400)
            rec.approval_status = "approved_modified"
            rec.human_approved_budget = q2(approved_budget)
        else:
            raise MeliAPIException(f"Acción inválida: {action}", status_code=400)

        rec.decision_notes = notes
        rec.decided_by_user_id = actor_user_id
        rec.decided_at = now
        # Nunca aplica cambios automáticamente sobre Mercado Ads
        rec.applied_to_meli = False
        await db.flush()
        return rec

    async def simulate_account_investment(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        daily_budget_mxn: Decimal,
        days: int = 30,
        campaign_id: int | None = None,
    ) -> dict[str, Any]:
        guardrail = await self.get_or_create_guardrail(
            db, company_id=company_id, meli_account_id=meli_account_id
        )
        limits = self._to_limits(guardrail)

        stmt = select(GrowthAdsCampaignAnalysis).where(
            GrowthAdsCampaignAnalysis.company_id == company_id,
            GrowthAdsCampaignAnalysis.meli_account_id == meli_account_id,
            GrowthAdsCampaignAnalysis.is_latest.is_(True),
        )
        if campaign_id is not None:
            stmt = stmt.where(GrowthAdsCampaignAnalysis.campaign_id == campaign_id)
        rows = list((await db.execute(stmt)).scalars().all())

        total_spend = sum((r.ad_spend for r in rows), Decimal("0.00"))
        revs = [r.attributed_revenue for r in rows if r.attributed_revenue is not None]
        clicks_sum = sum((r.clicks or 0) for r in rows)
        obs_roas = (sum(revs, Decimal("0.00")) / total_spend) if (total_spend > 0 and revs) else None
        obs_cpc = (total_spend / Decimal(clicks_sum)) if (clicks_sum > 0 and total_spend > 0) else None
        margins = [r.avg_product_margin_pct for r in rows if r.avg_product_margin_pct is not None]
        avg_margin = (sum(margins, Decimal("0.00")) / Decimal(len(margins))) if margins else None

        return simulate_ad_investment(
            daily_budget_mxn=daily_budget_mxn,
            days=days,
            observed_roas=obs_roas,
            observed_cpc=obs_cpc,
            avg_product_margin_pct=avg_margin,
            guardrails=limits,
        )
