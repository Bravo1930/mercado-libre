"""Endpoints REST de PRICING ENGINE (MELI GROWTH AI - controles y autorización explícita)."""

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
from src.growth.models.pricing_engine import GrowthPriceHistory, GrowthPricingRule
from src.growth.schemas.pricing_engine import (
    AuthorizeProposalRequest,
    EvaluatePricingRequest,
    ExecuteProposalRequest,
    PrepareChangeRequest,
    PriceHistoryOut,
    PricingProposalOut,
    PricingRuleOut,
    PricingRuleUpsertRequest,
    SimulatePriceRequest,
)
from src.growth.services.pricing_orchestrator_service import PricingOrchestratorService

router = APIRouter(prefix="/growth/pricing", tags=["Growth - Pricing Engine"])


def get_pricing_auth_service() -> GrowthMeliAuthService:
    return GrowthMeliAuthService()


def get_pricing_orchestrator_service(
    auth_service: GrowthMeliAuthService = Depends(get_pricing_auth_service),
) -> PricingOrchestratorService:
    return PricingOrchestratorService(auth_service=auth_service)


@router.put("/accounts/{account_id}/rules/{meli_item_id}", response_model=PricingRuleOut)
async def upsert_sku_pricing_rule(
    account_id: UUID,
    meli_item_id: str,
    body: PricingRuleUpsertRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: PricingOrchestratorService = Depends(get_pricing_orchestrator_service),
) -> PricingRuleOut:
    """Configura margen mínimo, objetivo, variación máxima, límite de descuento y cooldown por SKU."""
    rule = await service.upsert_rule(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        meli_item_id=meli_item_id,
        payload=body.model_dump(),
    )
    await db.commit()
    return PricingRuleOut.model_validate(rule)


@router.get("/accounts/{account_id}/rules", response_model=list[PricingRuleOut])
async def list_account_pricing_rules(
    account_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[PricingRuleOut]:
    rows = (
        await db.execute(
            select(GrowthPricingRule)
            .where(
                GrowthPricingRule.company_id == ctx.company_id,
                GrowthPricingRule.meli_account_id == account_id,
            )
            .order_by(GrowthPricingRule.meli_item_id.asc())
        )
    ).scalars().all()
    return [PricingRuleOut.model_validate(r) for r in rows]


@router.post("/accounts/{account_id}/evaluate")
async def evaluate_account_prices(
    account_id: UUID,
    body: EvaluatePricingRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.CREATE)),
    db: AsyncSession = Depends(get_db),
    service: PricingOrchestratorService = Depends(get_pricing_orchestrator_service),
) -> dict[str, Any]:
    """Calcula costos totales, margen neto, pisos mínimos, precios objetivo y escenarios sin modificar MeLi."""
    req = body or EvaluatePricingRequest()
    try:
        res = await service.evaluate_account_pricing(
            db,
            company_id=ctx.company_id,
            meli_account_id=account_id,
            actor_user_id=ctx.user_id,
            item_ids=req.item_ids,
            max_listings=req.max_listings,
        )
        await db.commit()
        return res
    except MeliAPIException as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/proposals", response_model=list[PricingProposalOut])
async def list_pricing_proposals(
    account_id: UUID | None = Query(default=None),
    approval_status: str | None = Query(default=None),
    insufficient_margin: bool | None = Query(default=None),
    is_uncompetitive: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    latest_only: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: PricingOrchestratorService = Depends(get_pricing_orchestrator_service),
) -> list[PricingProposalOut]:
    rows = await service.list_proposals(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        approval_status=approval_status,
        insufficient_margin=insufficient_margin,
        is_uncompetitive=is_uncompetitive,
        search=search,
        latest_only=latest_only,
        limit=limit,
        offset=offset,
    )
    return [PricingProposalOut.model_validate(r) for r in rows]


@router.post("/proposals/{proposal_id}/simulate")
async def simulate_custom_price(
    proposal_id: UUID,
    body: SimulatePriceRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: PricingOrchestratorService = Depends(get_pricing_orchestrator_service),
) -> dict[str, Any]:
    """Simula un precio/descuento personalizado verificando controles sin modificar datos."""
    try:
        return await service.simulate_custom_scenario(
            db,
            company_id=ctx.company_id,
            proposal_id=proposal_id,
            candidate_price=body.candidate_price,
            discount_pct=body.discount_pct,
        )
    except MeliAPIException as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/prepare", response_model=PricingProposalOut)
async def prepare_price_change(
    proposal_id: UUID,
    body: PrepareChangeRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: PricingOrchestratorService = Depends(get_pricing_orchestrator_service),
) -> PricingProposalOut:
    """Prepara un cambio sujeto a controles de margen, variación, descuento y cooldown."""
    req = body or PrepareChangeRequest()
    try:
        prop = await service.prepare_price_change(
            db,
            company_id=ctx.company_id,
            proposal_id=proposal_id,
            actor_user_id=ctx.user_id,
            prepared_price=req.prepared_price,
            discount_pct=req.discount_pct,
            notes=req.notes,
        )
        await db.commit()
        return PricingProposalOut.model_validate(prop)
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/authorize", response_model=PricingProposalOut)
async def authorize_or_reject_price_proposal(
    proposal_id: UUID,
    body: AuthorizeProposalRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: PricingOrchestratorService = Depends(get_pricing_orchestrator_service),
) -> PricingProposalOut:
    """Autoriza o rechaza un cambio preparado (aún no lo envía a MeLi hasta execute)."""
    try:
        prop = await service.authorize_or_reject_proposal(
            db,
            company_id=ctx.company_id,
            proposal_id=proposal_id,
            actor_user_id=ctx.user_id,
            action=body.action,
            notes=body.notes,
        )
        await db.commit()
        return PricingProposalOut.model_validate(prop)
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/proposals/{proposal_id}/execute", response_model=PricingProposalOut)
async def execute_authorized_price_change(
    proposal_id: UUID,
    body: ExecuteProposalRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: PricingOrchestratorService = Depends(get_pricing_orchestrator_service),
) -> PricingProposalOut:
    """Envía el nuevo precio a Mercado Libre ÚNICAMENTE tras autorización y confirmación explícita."""
    try:
        prop = await service.execute_authorized_price_change(
            db,
            company_id=ctx.company_id,
            proposal_id=proposal_id,
            actor_user_id=ctx.user_id,
            confirm_send_to_meli=body.confirm_send_to_meli,
            notes=body.notes,
        )
        await db.commit()
        return PricingProposalOut.model_validate(prop)
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/accounts/{account_id}/listings/{meli_item_id}/history", response_model=list[PriceHistoryOut])
async def get_listing_price_history(
    account_id: UUID,
    meli_item_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[PriceHistoryOut]:
    rows = (
        await db.execute(
            select(GrowthPriceHistory)
            .where(
                GrowthPriceHistory.company_id == ctx.company_id,
                GrowthPriceHistory.meli_account_id == account_id,
                GrowthPriceHistory.meli_item_id == meli_item_id,
            )
            .order_by(desc(GrowthPriceHistory.recorded_at))
            .limit(limit)
        )
    ).scalars().all()
    return [PriceHistoryOut.model_validate(r) for r in rows]
