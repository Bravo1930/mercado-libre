"""Endpoints REST del DASHBOARD EJECUTIVO de MELI GROWTH AI."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth_context import CompanyContext, require_company_permission
from src.core.database import get_db
from src.core.permissions import ActionEnum, ModuleEnum
from src.growth.schemas.growth_dashboard import GrowthDashboardRefreshRequest
from src.growth.services.growth_dashboard_service import GrowthDashboardService

router = APIRouter(prefix="/growth/dashboard", tags=["Growth - Executive Dashboard"])


def get_growth_dashboard_service() -> GrowthDashboardService:
    return GrowthDashboardService()


@router.get("/executive")
async def get_growth_executive_dashboard(
    preset: str = Query("30d"),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    meli_account_id: UUID | None = Query(None),
    sku: str | None = Query(None),
    category_id: str | None = Query(None),
    compare: bool = Query(True),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: GrowthDashboardService = Depends(get_growth_dashboard_service),
) -> dict[str, Any]:
    """Retorna el Centro de Control Ejecutivo de MELI GROWTH AI sin inventar cifras."""
    try:
        return await service.get_executive_overview(
            db,
            company_id=ctx.company_id,
            meli_account_id=meli_account_id,
            preset=preset,
            date_from=date_from,
            date_to=date_to,
            sku=sku,
            category_id=category_id,
            compare=compare,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/export")
async def export_growth_dashboard_report(
    format: Literal["csv", "json"] = Query("csv"),
    preset: str = Query("30d"),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    meli_account_id: UUID | None = Query(None),
    sku: str | None = Query(None),
    category_id: str | None = Query(None),
    compare: bool = Query(True),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: GrowthDashboardService = Depends(get_growth_dashboard_service),
) -> Any:
    """Exporta reporte ejecutivo (CSV o JSON) conservando naturaleza confirmado/estimado."""
    try:
        overview = await service.get_executive_overview(
            db,
            company_id=ctx.company_id,
            meli_account_id=meli_account_id,
            preset=preset,
            date_from=date_from,
            date_to=date_to,
            sku=sku,
            category_id=category_id,
            compare=compare,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if format == "json":
        return overview

    csv_text = service.build_csv_report(overview)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=meli_growth_ai_executive_report.csv"
        },
    )


@router.post("/refresh")
async def refresh_growth_dashboard(
    body: GrowthDashboardRefreshRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.CREATE)),
    db: AsyncSession = Depends(get_db),
    service: GrowthDashboardService = Depends(get_growth_dashboard_service),
) -> dict[str, Any]:
    """Actualiza análisis internos de oportunidades y devuelve vista ejecutiva fresca."""
    req = body or GrowthDashboardRefreshRequest()
    try:
        scanned = await service.refresh_data(
            db,
            company_id=ctx.company_id,
            meli_account_id=req.meli_account_id,
            rescan_opportunities=req.rescan_opportunities,
        )
        overview = await service.get_executive_overview(
            db,
            company_id=ctx.company_id,
            meli_account_id=req.meli_account_id,
            preset=req.preset,
            date_from=req.date_from,
            date_to=req.date_to,
            sku=req.sku,
            category_id=req.category_id,
            compare=req.compare,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return {"listings_refreshed": scanned, "dashboard": overview}
