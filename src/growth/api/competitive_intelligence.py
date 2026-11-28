"""Endpoints REST para Inteligencia Competitiva de MELI GROWTH AI (sin cambios automáticos)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth_context import CompanyContext, require_company_permission
from src.core.database import get_db
from src.core.permissions import ActionEnum, ModuleEnum
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.exceptions import MeliAPIException
from src.growth.models.competitive_intelligence import (
    GrowthComparableProduct,
    GrowthCompetitiveAnalysis,
    GrowthCompetitiveAnalysisRun,
)
from src.growth.schemas.competitive_intelligence import (
    AnalyzeAccountRequest,
    ComparableProductOut,
    CompetitiveAnalysisDetailOut,
    CompetitiveAnalysisOut,
    CompetitiveAnalysisRunOut,
    CompetitiveReportOut,
)
from src.growth.services.competitive_intelligence_service import CompetitiveIntelligenceService
from src.models.meli_account import MeliAccount

router = APIRouter(prefix="/growth/competitive", tags=["Growth - Competitive Intelligence"])


def get_competitive_auth_service() -> GrowthMeliAuthService:
    return GrowthMeliAuthService()


def get_competitive_service(
    auth_service: GrowthMeliAuthService = Depends(get_competitive_auth_service),
) -> CompetitiveIntelligenceService:
    return CompetitiveIntelligenceService(auth_service=auth_service)


@router.get("/accounts")
async def list_company_meli_accounts(
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Lista las cuentas activas de Mercado Libre de la empresa para seleccionar análisis."""
    stmt = (
        select(MeliAccount)
        .where(MeliAccount.company_id == ctx.company_id, MeliAccount.is_active.is_(True))
        .order_by(MeliAccount.nickname.asc())
    )
    accounts = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(a.id),
            "meli_user_id": a.meli_user_id,
            "nickname": a.nickname,
            "site_id": a.site_id,
        }
        for a in accounts
    ]


@router.post("/accounts/{account_id}/analyze")
async def run_competitive_analysis(
    account_id: UUID,
    body: AnalyzeAccountRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.CREATE)),
    db: AsyncSession = Depends(get_db),
    service: CompetitiveIntelligenceService = Depends(get_competitive_service),
) -> dict[str, Any]:
    """Analiza publicaciones, competencia observable, rentabilidad y catálogo sin modificar precios."""
    req = body or AnalyzeAccountRequest()
    try:
        result = await service.analyze_account(
            db,
            company_id=ctx.company_id,
            meli_account_id=account_id,
            item_ids=req.item_ids,
            max_listings=req.max_listings,
            lookback_days=req.lookback_days,
        )
        await db.commit()
        return result
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/analyses", response_model=list[CompetitiveAnalysisOut])
async def list_competitive_analyses(
    account_id: UUID | None = Query(default=None),
    classification: str | None = Query(default=None),
    confidence_level: str | None = Query(default=None),
    min_score: int | None = Query(default=None, ge=0, le=100),
    max_score: int | None = Query(default=None, ge=0, le=100),
    growth_potential: bool | None = Query(default=None),
    catalog_opportunity: bool | None = Query(default=None),
    profitable_only: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    latest_only: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: CompetitiveIntelligenceService = Depends(get_competitive_service),
) -> list[CompetitiveAnalysisOut]:
    rows = await service.list_analyses(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        classification=classification,
        confidence_level=confidence_level,
        min_score=min_score,
        max_score=max_score,
        growth_potential=growth_potential,
        catalog_opportunity=catalog_opportunity,
        profitable_only=profitable_only,
        search=search,
        latest_only=latest_only,
        limit=limit,
        offset=offset,
    )
    return [CompetitiveAnalysisOut.model_validate(r) for r in rows]


@router.get("/analyses/{analysis_id}", response_model=CompetitiveAnalysisDetailOut)
async def get_competitive_analysis_detail(
    analysis_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> CompetitiveAnalysisDetailOut:
    stmt = select(GrowthCompetitiveAnalysis).where(
        GrowthCompetitiveAnalysis.id == analysis_id,
        GrowthCompetitiveAnalysis.company_id == ctx.company_id,
    )
    analysis = (await db.execute(stmt)).scalar_one_or_none()
    if analysis is None:
        raise HTTPException(status_code=404, detail="Análisis competitivo no encontrado para esta empresa")

    comp_stmt = (
        select(GrowthComparableProduct)
        .where(
            GrowthComparableProduct.analysis_id == analysis.id,
            GrowthComparableProduct.company_id == ctx.company_id,
        )
        .order_by(GrowthComparableProduct.price.asc())
    )
    comparables = (await db.execute(comp_stmt)).scalars().all()
    detail = CompetitiveAnalysisDetailOut.model_validate(analysis)
    detail.comparables = [ComparableProductOut.model_validate(c) for c in comparables]
    return detail


@router.get("/accounts/{account_id}/listings/{meli_item_id}/history", response_model=list[CompetitiveAnalysisOut])
async def get_listing_analysis_history(
    account_id: UUID,
    meli_item_id: str,
    limit: int = Query(default=30, ge=1, le=100),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[CompetitiveAnalysisOut]:
    """Devuelve la evolución histórica cronológica del análisis competitivo de una publicación."""
    stmt = (
        select(GrowthCompetitiveAnalysis)
        .where(
            GrowthCompetitiveAnalysis.company_id == ctx.company_id,
            GrowthCompetitiveAnalysis.meli_account_id == account_id,
            GrowthCompetitiveAnalysis.meli_item_id == meli_item_id,
        )
        .order_by(desc(GrowthCompetitiveAnalysis.analyzed_at))
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [CompetitiveAnalysisOut.model_validate(r) for r in rows]


@router.get("/runs", response_model=list[CompetitiveAnalysisRunOut])
async def list_analysis_runs(
    account_id: UUID | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[CompetitiveAnalysisRunOut]:
    stmt = select(GrowthCompetitiveAnalysisRun).where(GrowthCompetitiveAnalysisRun.company_id == ctx.company_id)
    if account_id is not None:
        stmt = stmt.where(GrowthCompetitiveAnalysisRun.meli_account_id == account_id)
    stmt = stmt.order_by(desc(GrowthCompetitiveAnalysisRun.started_at)).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [CompetitiveAnalysisRunOut.model_validate(r) for r in rows]


@router.get("/report", response_model=CompetitiveReportOut)
async def get_competitive_report(
    account_id: UUID | None = Query(default=None),
    classification: str | None = Query(default=None),
    confidence_level: str | None = Query(default=None),
    min_score: int | None = Query(default=None, ge=0, le=100),
    growth_potential: bool | None = Query(default=None),
    catalog_opportunity: bool | None = Query(default=None),
    profitable_only: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: CompetitiveIntelligenceService = Depends(get_competitive_service),
) -> CompetitiveReportOut:
    report = await service.build_report(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        classification=classification,
        confidence_level=confidence_level,
        min_score=min_score,
        growth_potential=growth_potential,
        catalog_opportunity=catalog_opportunity,
        profitable_only=profitable_only,
        search=search,
    )
    return CompetitiveReportOut(
        **{
            **report,
            "items": [CompetitiveAnalysisOut.model_validate(i) for i in report["items"]],
        }
    )


@router.get("/report/export")
async def export_competitive_report_csv(
    account_id: UUID | None = Query(default=None),
    classification: str | None = Query(default=None),
    confidence_level: str | None = Query(default=None),
    min_score: int | None = Query(default=None, ge=0, le=100),
    growth_potential: bool | None = Query(default=None),
    catalog_opportunity: bool | None = Query(default=None),
    profitable_only: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: CompetitiveIntelligenceService = Depends(get_competitive_service),
) -> Response:
    csv_text = await service.export_report_csv(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        classification=classification,
        confidence_level=confidence_level,
        min_score=min_score,
        growth_potential=growth_potential,
        catalog_opportunity=catalog_opportunity,
        profitable_only=profitable_only,
        search=search,
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="reporte_inteligencia_competitiva.csv"'},
    )
