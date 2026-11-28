"""Endpoints REST de ADVERTISING ANALYTICS (MELI GROWTH AI - Centro de Recomendaciones)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth_context import CompanyContext, require_company_permission
from src.core.database import get_db
from src.core.permissions import ActionEnum, ModuleEnum
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.exceptions import MeliAPIException
from src.growth.models.advertising_analytics import (
    GrowthAdsCampaignAnalysis,
    GrowthAdsProductPerformance,
    GrowthAdsRecommendation,
)
from src.growth.schemas.advertising_analytics import (
    AdsCampaignAnalysisOut,
    AdsGuardrailOut,
    AdsGuardrailUpsertRequest,
    AdsProductPerformanceOut,
    AdsRecommendationDecisionRequest,
    AdsRecommendationOut,
    AnalyzeAdsRequest,
    SimulateAdsInvestmentRequest,
)
from src.growth.services.advertising_analytics_service import AdvertisingAnalyticsService

router = APIRouter(prefix="/growth/ads", tags=["Growth - Advertising Analytics"])


def get_ads_auth_service() -> GrowthMeliAuthService:
    return GrowthMeliAuthService()


def get_ads_analytics_service(
    auth_service: GrowthMeliAuthService = Depends(get_ads_auth_service),
) -> AdvertisingAnalyticsService:
    return AdvertisingAnalyticsService(auth_service=auth_service)


@router.put("/accounts/{account_id}/guardrails", response_model=AdsGuardrailOut)
async def upsert_ads_guardrails(
    account_id: UUID,
    body: AdsGuardrailUpsertRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: AdvertisingAnalyticsService = Depends(get_ads_analytics_service),
) -> AdsGuardrailOut:
    row = await service.upsert_guardrail(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        payload=body.model_dump(),
    )
    await db.commit()
    return AdsGuardrailOut.model_validate(row)


@router.get("/accounts/{account_id}/guardrails", response_model=AdsGuardrailOut)
async def get_ads_guardrails(
    account_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: AdvertisingAnalyticsService = Depends(get_ads_analytics_service),
) -> AdsGuardrailOut:
    row = await service.get_or_create_guardrail(
        db, company_id=ctx.company_id, meli_account_id=account_id
    )
    await db.commit()
    return AdsGuardrailOut.model_validate(row)


@router.post("/accounts/{account_id}/analyze")
async def analyze_account_advertising(
    account_id: UUID,
    body: AnalyzeAdsRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.CREATE)),
    db: AsyncSession = Depends(get_db),
    service: AdvertisingAnalyticsService = Depends(get_ads_analytics_service),
) -> dict[str, Any]:
    """Consulta campañas Product Ads en solo lectura sin modificar presupuestos ni crear campañas."""
    req = body or AnalyzeAdsRequest()
    try:
        res = await service.analyze_account_ads(
            db, company_id=ctx.company_id, meli_account_id=account_id, days=req.days
        )
        await db.commit()
        return res
    except MeliAPIException as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/campaigns", response_model=list[AdsCampaignAnalysisOut])
async def list_analyzed_campaigns(
    account_id: UUID | None = Query(default=None),
    performance_status: str | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[AdsCampaignAnalysisOut]:
    stmt = select(GrowthAdsCampaignAnalysis).where(
        GrowthAdsCampaignAnalysis.company_id == ctx.company_id,
        GrowthAdsCampaignAnalysis.is_latest.is_(True),
    )
    if account_id is not None:
        stmt = stmt.where(GrowthAdsCampaignAnalysis.meli_account_id == account_id)
    if performance_status:
        stmt = stmt.where(GrowthAdsCampaignAnalysis.performance_status == performance_status)
    rows = (await db.execute(stmt.order_by(desc(GrowthAdsCampaignAnalysis.ad_spend)))).scalars().all()
    return [AdsCampaignAnalysisOut.model_validate(r) for r in rows]


@router.get("/products", response_model=list[AdsProductPerformanceOut])
async def list_advertised_products(
    account_id: UUID | None = Query(default=None),
    efficiency_tag: str | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[AdsProductPerformanceOut]:
    stmt = select(GrowthAdsProductPerformance).where(
        GrowthAdsProductPerformance.company_id == ctx.company_id,
        GrowthAdsProductPerformance.is_latest.is_(True),
    )
    if account_id is not None:
        stmt = stmt.where(GrowthAdsProductPerformance.meli_account_id == account_id)
    if efficiency_tag:
        stmt = stmt.where(GrowthAdsProductPerformance.efficiency_tag == efficiency_tag)
    rows = (await db.execute(stmt.order_by(desc(GrowthAdsProductPerformance.ad_spend)))).scalars().all()
    return [AdsProductPerformanceOut.model_validate(r) for r in rows]


@router.get("/recommendations", response_model=list[AdsRecommendationOut])
async def list_ad_recommendations(
    account_id: UUID | None = Query(default=None),
    approval_status: str | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[AdsRecommendationOut]:
    stmt = select(GrowthAdsRecommendation).where(GrowthAdsRecommendation.company_id == ctx.company_id)
    if account_id is not None:
        stmt = stmt.where(GrowthAdsRecommendation.meli_account_id == account_id)
    if approval_status:
        stmt = stmt.where(GrowthAdsRecommendation.approval_status == approval_status)
    rows = (await db.execute(stmt.order_by(desc(GrowthAdsRecommendation.created_at)))).scalars().all()
    return [AdsRecommendationOut.model_validate(r) for r in rows]


@router.post("/recommendations/{recommendation_id}/decision", response_model=AdsRecommendationOut)
async def decide_ad_recommendation(
    recommendation_id: UUID,
    body: AdsRecommendationDecisionRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: AdvertisingAnalyticsService = Depends(get_ads_analytics_service),
) -> AdsRecommendationOut:
    """Registra aprobación humana o rechazo validando topes de inversión configurados."""
    try:
        row = await service.decide_recommendation(
            db,
            company_id=ctx.company_id,
            recommendation_id=recommendation_id,
            actor_user_id=ctx.user_id,
            action=body.action,
            approved_budget=body.approved_budget,
            notes=body.notes,
        )
        await db.commit()
        return AdsRecommendationOut.model_validate(row)
    except MeliAPIException as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/accounts/{account_id}/simulate")
async def simulate_advertising_investment(
    account_id: UUID,
    body: SimulateAdsInvestmentRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: AdvertisingAnalyticsService = Depends(get_ads_analytics_service),
) -> dict[str, Any]:
    return await service.simulate_account_investment(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        daily_budget_mxn=body.daily_budget_mxn,
        days=body.days,
        campaign_id=body.campaign_id,
    )
