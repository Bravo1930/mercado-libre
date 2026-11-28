"""Endpoints REST de SALES OPPORTUNITIES (MELI GROWTH AI - Top 20 y Panel Ejecutivo)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth_context import CompanyContext, require_company_permission
from src.core.database import get_db
from src.core.permissions import ActionEnum, ModuleEnum
from src.growth.integrations.meli.exceptions import MeliAPIException
from src.growth.models.sales_opportunities import GrowthSalesOpportunity
from src.growth.schemas.sales_opportunities import (
    ExecutivePanelOut,
    OpportunityStatusUpdateRequest,
    SalesOpportunityOut,
    ScanOpportunitiesRequest,
    Top20RankedItemOut,
)
from src.growth.services.sales_opportunities_service import SalesOpportunitiesService

router = APIRouter(prefix="/growth/opportunities", tags=["Growth - Sales Opportunities"])


def get_sales_opportunities_service() -> SalesOpportunitiesService:
    return SalesOpportunitiesService()


@router.post("/accounts/{account_id}/scan")
async def scan_sales_opportunities(
    account_id: UUID,
    body: ScanOpportunitiesRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.CREATE)),
    db: AsyncSession = Depends(get_db),
    service: SalesOpportunitiesService = Depends(get_sales_opportunities_service),
) -> dict[str, Any]:
    """Escanea publicaciones y órdenes/visitas/márgenes reales detectando los 10 tipos de oportunidades."""
    req = body or ScanOpportunitiesRequest()
    try:
        res = await service.scan_account_opportunities(
            db,
            company_id=ctx.company_id,
            meli_account_id=account_id,
            item_ids=req.item_ids,
            max_listings=req.max_listings,
        )
        await db.commit()
        return res
    except MeliAPIException as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/executive-panel", response_model=ExecutivePanelOut)
async def get_executive_opportunities_panel(
    account_id: UUID | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: SalesOpportunitiesService = Depends(get_sales_opportunities_service),
) -> ExecutivePanelOut:
    panel = await service.get_executive_panel(
        db, company_id=ctx.company_id, meli_account_id=account_id
    )
    return ExecutivePanelOut(
        **{
            **panel,
            "top_20_ranking": [
                Top20RankedItemOut(
                    rank=item["rank"],
                    opportunity=SalesOpportunityOut.model_validate(item["opportunity"]),
                )
                for item in panel["top_20_ranking"]
            ],
        }
    )


@router.get("/top20", response_model=list[Top20RankedItemOut])
async def get_top_20_opportunities(
    account_id: UUID | None = Query(default=None),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: SalesOpportunitiesService = Depends(get_sales_opportunities_service),
) -> list[Top20RankedItemOut]:
    """Ranking de los 20 productos/publicaciones que merecen mayor atención comercial."""
    ranked = await service.get_top_20_ranking(db, company_id=ctx.company_id, meli_account_id=account_id)
    return [
        Top20RankedItemOut(rank=rank, opportunity=SalesOpportunityOut.model_validate(opp))
        for rank, opp in ranked
    ]


@router.get("", response_model=list[SalesOpportunityOut])
async def list_sales_opportunities(
    account_id: UUID | None = Query(default=None),
    classification: str | None = Query(default=None),
    opportunity_type: str | None = Query(default=None),
    confidence_level: str | None = Query(default=None),
    risk_level: str | None = Query(default=None),
    action_status: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    service: SalesOpportunitiesService = Depends(get_sales_opportunities_service),
) -> list[SalesOpportunityOut]:
    rows = await service.list_opportunities(
        db,
        company_id=ctx.company_id,
        meli_account_id=account_id,
        classification=classification,
        opportunity_type=opportunity_type,
        confidence_level=confidence_level,
        risk_level=risk_level,
        action_status=action_status,
        search=search,
        limit=limit,
        offset=offset,
    )
    return [SalesOpportunityOut.model_validate(r) for r in rows]


@router.patch("/{opportunity_id}/status", response_model=SalesOpportunityOut)
async def update_opportunity_status(
    opportunity_id: UUID,
    body: OpportunityStatusUpdateRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.MELI_ACCOUNTS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
) -> SalesOpportunityOut:
    row = (
        await db.execute(
            select(GrowthSalesOpportunity).where(
                GrowthSalesOpportunity.id == opportunity_id,
                GrowthSalesOpportunity.company_id == ctx.company_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Oportunidad no encontrada para esta empresa")
    row.action_status = body.action_status
    await db.commit()
    return SalesOpportunityOut.model_validate(row)
