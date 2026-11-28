"""Endpoints REST de LISTING OPTIMIZER (MELI GROWTH AI - modo lectura y aprobación)."""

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
from src.growth.models.listing_optimizer import (
    GrowthListingOptimization,
    GrowthListingOptimizationAuditLog,
)
from src.growth.schemas.listing_optimizer import (
    AnalyzeListingsRequest,
    ListingOptimizationDetailOut,
    ListingOptimizationOut,
    OptimizationAuditLogOut,
    OptimizationDecisionRequest,
)
from src.growth.services.listing_optimizer_service import ListingOptimizerService
from src.growth.services.ollama_listing_optimizer import OllamaListingOptimizerClient

router = APIRouter(prefix="/growth/optimizer", tags=["Growth - Listing Optimizer"])


def get_optimizer_auth_service() -> GrowthMeliAuthService:
    return GrowthMeliAuthService()


def get_optimizer_ollama_client() -> OllamaListingOptimizerClient:
    return OllamaListingOptimizerClient()


def get_listing_optimizer_service(
    auth_service: GrowthMeliAuthService = Depends(get_optimizer_auth_service),
    ollama_client: OllamaListingOptimizerClient = Depends(get_optimizer_ollama_client),
) -> ListingOptimizerService:
    return ListingOptimizerService(auth_service=auth_service, ollama_client=ollama_client)


@router.post("/accounts/{account_id}/analyze")
async def analyze_listings_for_optimization(
    account_id: UUID,
    body: AnalyzeListingsRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.CREATE)),
    db: AsyncSession = Depends(get_db),
    service: ListingOptimizerService = Depends(get_listing_optimizer_service),
) -> dict[str, Any]:
    """Analiza publicaciones reales en solo lectura y genera propuestas sin modificar Mercado Libre."""
    req = body or AnalyzeListingsRequest()
    try:
        res = await service.analyze_account_listings(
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


@router.get("/optimizations", response_model=list[ListingOptimizationOut])
async def list_optimizations(
    account_id: UUID | None = Query(default=None),
    approval_status: str | None = Query(default=None),
    quality_classification: str | None = Query(default=None),
    has_errors: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    latest_only: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: ListingOptimizerService = Depends(get_listing_optimizer_service),
) -> list[ListingOptimizationOut]:
    rows = await service.list_optimizations(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        approval_status=approval_status,
        quality_classification=quality_classification,
        has_errors=has_errors,
        search=search,
        latest_only=latest_only,
        limit=limit,
        offset=offset,
    )
    return [ListingOptimizationOut.model_validate(r) for r in rows]


@router.get("/optimizations/{optimization_id}", response_model=ListingOptimizationDetailOut)
async def get_optimization_detail(
    optimization_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> ListingOptimizationDetailOut:
    opt = (
        await db.execute(
            select(GrowthListingOptimization).where(
                GrowthListingOptimization.id == optimization_id,
                GrowthListingOptimization.company_id == ctx.company_id,
            )
        )
    ).scalar_one_or_none()
    if opt is None:
        raise HTTPException(status_code=404, detail="Propuesta de optimización no encontrada para esta empresa")

    logs = (
        await db.execute(
            select(GrowthListingOptimizationAuditLog)
            .where(
                GrowthListingOptimizationAuditLog.optimization_id == opt.id,
                GrowthListingOptimizationAuditLog.company_id == ctx.company_id,
            )
            .order_by(desc(GrowthListingOptimizationAuditLog.created_at))
        )
    ).scalars().all()
    out = ListingOptimizationDetailOut.model_validate(opt)
    out.audit_logs = [OptimizationAuditLogOut.model_validate(entry) for entry in logs]
    return out


@router.get("/accounts/{account_id}/listings/{meli_item_id}/versions", response_model=list[ListingOptimizationOut])
async def get_listing_optimization_versions(
    account_id: UUID,
    meli_item_id: str,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[ListingOptimizationOut]:
    """Devuelve todas las versiones preservadas (original + historial de propuestas)."""
    rows = (
        await db.execute(
            select(GrowthListingOptimization)
            .where(
                GrowthListingOptimization.company_id == ctx.company_id,
                GrowthListingOptimization.meli_account_id == account_id,
                GrowthListingOptimization.meli_item_id == meli_item_id,
            )
            .order_by(desc(GrowthListingOptimization.version_number))
        )
    ).scalars().all()
    return [ListingOptimizationOut.model_validate(r) for r in rows]


@router.post("/optimizations/{optimization_id}/decision", response_model=ListingOptimizationOut)
async def decide_optimization(
    optimization_id: UUID,
    body: OptimizationDecisionRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: ListingOptimizerService = Depends(get_listing_optimizer_service),
) -> ListingOptimizationOut:
    """Registra aprobación, edición humana o rechazo sin publicar cambios automáticamente."""
    try:
        opt = await service.decide_optimization(
            db,
            company_id=ctx.company_id,
            optimization_id=optimization_id,
            actor_user_id=ctx.user_id,
            action=body.action,
            edited_title=body.edited_title,
            edited_description=body.edited_description,
            edited_pictures_order=body.edited_pictures_order,
            notes=body.notes,
        )
        await db.commit()
        return ListingOptimizationOut.model_validate(opt)
    except MeliAPIException as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
