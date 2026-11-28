"""Endpoints REST del módulo APPROVAL CENTER (MELI GROWTH AI)."""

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
from src.growth.models.approval_center import (
    GrowthApprovalDecision,
    GrowthApprovalExecutionLog,
    GrowthApprovalProposal,
)
from src.growth.schemas.approval_center import (
    ApprovalDecisionOut,
    ApprovalDecisionRequest,
    ApprovalExecuteRequest,
    ApprovalExecutionLogOut,
    ApprovalPolicyOut,
    ApprovalPolicyUpsertRequest,
    ApprovalProposalOut,
    ApprovalRecoverRequest,
    CreateApprovalProposalRequest,
    ImportFromGrowthRequest,
)
from src.growth.services.approval_center_service import ApprovalCenterService

router = APIRouter(prefix="/growth/approvals", tags=["Growth - Approval Center"])


def get_approval_auth_service() -> GrowthMeliAuthService:
    return GrowthMeliAuthService()


def get_approval_center_service(
    auth_service: GrowthMeliAuthService = Depends(get_approval_auth_service),
) -> ApprovalCenterService:
    return ApprovalCenterService(auth_service=auth_service)


@router.get("/proposals", response_model=list[ApprovalProposalOut])
async def list_approval_proposals(
    status: str | None = Query(None),
    action_type: str | None = Query(None),
    risk_level: str | None = Query(None),
    meli_account_id: UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.READ)
    ),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> list[ApprovalProposalOut]:
    rows = await service.list_proposals(
        db,
        company_id=ctx.company_id,
        status=status,
        action_type=action_type,
        risk_level=risk_level,
        meli_account_id=meli_account_id,
        limit=limit,
    )
    return [ApprovalProposalOut.model_validate(r) for r in rows]


@router.post("/proposals", response_model=ApprovalProposalOut, status_code=201)
async def create_approval_proposal(
    body: CreateApprovalProposalRequest,
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.CREATE)
    ),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> ApprovalProposalOut:
    try:
        prop = await service.create_proposal(db, ctx=ctx, payload=body.model_dump())
    except MeliAPIException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await db.commit()
    return ApprovalProposalOut.model_validate(prop)


@router.post("/proposals/import", response_model=ApprovalProposalOut, status_code=201)
async def import_proposal_from_growth(
    body: ImportFromGrowthRequest,
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.CREATE)
    ),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> ApprovalProposalOut:
    try:
        prop = await service.import_from_growth_module(
            db,
            ctx=ctx,
            source_module=body.source_module,
            source_reference_id=body.source_reference_id,
            meli_account_id=body.meli_account_id,
            expires_in_hours=body.expires_in_hours,
        )
    except MeliAPIException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await db.commit()
    return ApprovalProposalOut.model_validate(prop)


@router.get("/proposals/{proposal_id}")
async def get_approval_proposal_detail(
    proposal_id: UUID,
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.READ)
    ),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    prop = (
        await db.execute(
            select(GrowthApprovalProposal).where(
                GrowthApprovalProposal.id == proposal_id,
                GrowthApprovalProposal.company_id == ctx.company_id,
            )
        )
    ).scalar_one_or_none()
    if prop is None:
        raise HTTPException(status_code=404, detail="Propuesta no encontrada.")

    decisions = (
        await db.execute(
            select(GrowthApprovalDecision)
            .where(
                GrowthApprovalDecision.proposal_id == proposal_id,
                GrowthApprovalDecision.company_id == ctx.company_id,
            )
            .order_by(desc(GrowthApprovalDecision.decided_at))
        )
    ).scalars().all()
    executions = (
        await db.execute(
            select(GrowthApprovalExecutionLog)
            .where(
                GrowthApprovalExecutionLog.proposal_id == proposal_id,
                GrowthApprovalExecutionLog.company_id == ctx.company_id,
            )
            .order_by(desc(GrowthApprovalExecutionLog.executed_at))
        )
    ).scalars().all()

    return {
        "proposal": ApprovalProposalOut.model_validate(prop).model_dump(mode="json"),
        "decisions": [ApprovalDecisionOut.model_validate(d).model_dump(mode="json") for d in decisions],
        "executions": [
            ApprovalExecutionLogOut.model_validate(e).model_dump(mode="json") for e in executions
        ],
    }


@router.post("/proposals/{proposal_id}/decide", response_model=ApprovalProposalOut)
async def decide_approval_proposal(
    proposal_id: UUID,
    body: ApprovalDecisionRequest,
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.READ)
    ),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> ApprovalProposalOut:
    # Verificación granular por tipo de decisión multiusuario
    from src.core.permissions import has_module_permission

    action_map = {
        "approve": ActionEnum.APPROVE.value,
        "reject": ActionEnum.REJECT.value,
        "modify": ActionEnum.MODIFY.value,
    }
    req_action = action_map[body.decision]
    custom_perms = ctx.company_user.permissions if ctx.company_user else None
    restricted = ctx.company_user.restricted_modules if ctx.company_user else None
    if not has_module_permission(
        ctx.effective_role,
        ModuleEnum.APPROVAL_CENTER.value,
        req_action,
        custom_permissions=custom_perms,
        restricted_modules=restricted,
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Tu rol '{ctx.effective_role}' no tiene permiso 'approval_center:{req_action}'.",
        )

    try:
        prop = await service.decide_proposal(
            db,
            ctx=ctx,
            proposal_id=proposal_id,
            decision=body.decision,
            reason=body.reason,
            modified_after_state=body.modified_after_state,
        )
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await db.commit()
    return ApprovalProposalOut.model_validate(prop)


@router.post("/proposals/{proposal_id}/execute")
async def execute_approved_proposal(
    proposal_id: UUID,
    body: ApprovalExecuteRequest | None = None,
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.EXECUTE)
    ),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> dict[str, Any]:
    req = body or ApprovalExecuteRequest()
    try:
        res = await service.execute_proposal(
            db,
            ctx=ctx,
            proposal_id=proposal_id,
            confirm_execution=req.confirm_execution,
            expected_data_version_hash=req.expected_data_version_hash,
        )
    except MeliAPIException as exc:
        await db.commit()  # Persiste estado blocked/expired/failed en bitácora
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await db.commit()
    return {
        "proposal": ApprovalProposalOut.model_validate(res["proposal"]).model_dump(mode="json"),
        "execution_log": ApprovalExecutionLogOut.model_validate(res["execution_log"]).model_dump(
            mode="json"
        ),
    }


@router.post("/proposals/{proposal_id}/recover")
async def recover_executed_proposal(
    proposal_id: UUID,
    body: ApprovalRecoverRequest,
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.RECOVER)
    ),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> dict[str, Any]:
    try:
        res = await service.recover_proposal(
            db, ctx=ctx, proposal_id=proposal_id, reason=body.reason
        )
    except MeliAPIException as exc:
        await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await db.commit()
    return {
        "proposal": ApprovalProposalOut.model_validate(res["proposal"]).model_dump(mode="json"),
        "recovery_log": ApprovalExecutionLogOut.model_validate(res["recovery_log"]).model_dump(
            mode="json"
        ),
    }


@router.get("/decisions", response_model=list[ApprovalDecisionOut])
async def list_decision_history(
    limit: int = Query(50, ge=1, le=200),
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.READ)
    ),
    db: AsyncSession = Depends(get_db),
) -> list[ApprovalDecisionOut]:
    rows = (
        await db.execute(
            select(GrowthApprovalDecision)
            .where(GrowthApprovalDecision.company_id == ctx.company_id)
            .order_by(desc(GrowthApprovalDecision.decided_at))
            .limit(limit)
        )
    ).scalars().all()
    return [ApprovalDecisionOut.model_validate(r) for r in rows]


@router.get("/permissions", response_model=list[ApprovalPolicyOut])
async def list_approval_policies(
    ctx: CompanyContext = Depends(
        require_company_permission(ModuleEnum.APPROVAL_CENTER, ActionEnum.READ)
    ),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> list[ApprovalPolicyOut]:
    rows = await service.list_policies(db, company_id=ctx.company_id)
    await db.commit()
    return [ApprovalPolicyOut.model_validate(r) for r in rows]


@router.put("/permissions/{action_type}", response_model=ApprovalPolicyOut)
async def upsert_approval_policy(
    action_type: str,
    body: ApprovalPolicyUpsertRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.SETTINGS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    service: ApprovalCenterService = Depends(get_approval_center_service),
) -> ApprovalPolicyOut:
    """Configura permisos multiusuario por tipo de acción (solo administradores)."""
    try:
        policy = await service.upsert_policy(
            db, company_id=ctx.company_id, action_type=action_type, payload=body.model_dump()
        )
    except MeliAPIException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await db.commit()
    return ApprovalPolicyOut.model_validate(policy)
