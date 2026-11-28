"""Endpoints REST del módulo AI AGENT con Ollama local (MELI GROWTH AI)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth_context import CompanyContext, require_company_permission
from src.core.database import get_db
from src.core.permissions import ActionEnum, ModuleEnum
from src.growth.models.ai_agent import (
    GrowthAiAgentRecommendation,
    GrowthAiAgentReport,
    GrowthAiAgentRun,
)
from src.growth.schemas.ai_agent import (
    AiAgentConfigOut,
    AiAgentConfigUpdateRequest,
    AiAgentRecommendationOut,
    AiAgentReportOut,
    AiAgentRunOut,
    AiInferenceLogOut,
    AiKnowledgeChunkOut,
    AiKnowledgeUpsertRequest,
    AiRecommendationDecisionRequest,
    OllamaHealthOut,
    RunAiAgentRequest,
)
from src.growth.services.ai_agent_coordinator import AiAgentCoordinatorService
from src.growth.services.ollama_inference_service import OllamaInferenceService
from src.models.meli_account import MeliAccount

router = APIRouter(prefix="/growth/ai-agent", tags=["Growth - AI Agent (Ollama Local)"])


def get_ollama_inference_service() -> OllamaInferenceService:
    return OllamaInferenceService()


def get_ai_agent_coordinator(
    inference: OllamaInferenceService = Depends(get_ollama_inference_service),
) -> AiAgentCoordinatorService:
    return AiAgentCoordinatorService(inference_service=inference)


@router.get("/config", response_model=AiAgentConfigOut)
async def get_ai_agent_config(
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.SETTINGS, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> AiAgentConfigOut:
    """Consulta configuración de Ollama local (solo administradores)."""
    cfg = await coordinator.get_or_create_config(db, company_id=ctx.company_id)
    await db.commit()
    return AiAgentConfigOut.model_validate(cfg)


@router.put("/config", response_model=AiAgentConfigOut)
async def update_ai_agent_config(
    body: AiAgentConfigUpdateRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.SETTINGS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> AiAgentConfigOut:
    """Configura URL local/privada, modelos Ollama, timeout y RAG desde el administrador."""
    try:
        cfg = await coordinator.update_config(
            db, company_id=ctx.company_id, payload=body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return AiAgentConfigOut.model_validate(cfg)


@router.get("/health", response_model=OllamaHealthOut)
async def check_ollama_health(
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> OllamaHealthOut:
    """Evalúa disponibilidad, latencia y modelos instalados en Ollama local."""
    res = await coordinator.check_ollama_health(db, company_id=ctx.company_id)
    await db.commit()
    return OllamaHealthOut(**asdict(res))


@router.get("/knowledge", response_model=list[AiKnowledgeChunkOut])
async def list_knowledge_chunks(
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> list[AiKnowledgeChunkOut]:
    """Lista la base de conocimiento interna para RAG con embeddings locales."""
    rows = await coordinator.list_knowledge(db, company_id=ctx.company_id)
    return [AiKnowledgeChunkOut.model_validate(r) for r in rows]


@router.post("/knowledge", response_model=AiKnowledgeChunkOut)
async def upsert_knowledge_chunk(
    body: AiKnowledgeUpsertRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.SETTINGS, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> AiKnowledgeChunkOut:
    """Indexa un documento operativo interno usando embeddings de Ollama local."""
    row = await coordinator.upsert_knowledge(
        db,
        company_id=ctx.company_id,
        doc_key=body.doc_key,
        category=body.category,
        title=body.title,
        content_text=body.content_text,
    )
    await db.commit()
    return AiKnowledgeChunkOut.model_validate(row)


@router.post("/analyze")
async def run_ai_agent_coordinator(
    body: RunAiAgentRequest | None = None,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.CREATE)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> dict[str, Any]:
    """Ejecuta los 5 subagentes especialistas + coordinador comercial sobre Ollama local."""
    req = body or RunAiAgentRequest()

    if req.meli_account_id is not None:
        acct = (
            await db.execute(
                select(MeliAccount).where(
                    MeliAccount.id == req.meli_account_id,
                    MeliAccount.company_id == ctx.company_id,
                )
            )
        ).scalar_one_or_none()
        if acct is None:
            raise HTTPException(status_code=404, detail="Cuenta de Mercado Libre no encontrada.")

    try:
        res = await coordinator.run_coordinated_analysis(
            db,
            company_id=ctx.company_id,
            user_id=ctx.user_id,
            meli_account_id=req.meli_account_id,
            user_objective=req.user_objective,
            focus_area=req.focus_area,
            model_override=req.model_override,
            auto_detect_opportunities=req.auto_detect_opportunities,
        )
    except PermissionError as exc:
        await db.commit()  # Persiste el registro de evento bloqueado
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await db.commit()
    return {
        "run": AiAgentRunOut.model_validate(res["run"]).model_dump(mode="json"),
        "reports": [
            AiAgentReportOut.model_validate(r).model_dump(mode="json") for r in res["reports"]
        ],
        "recommendations": [
            AiAgentRecommendationOut.model_validate(rec).model_dump(mode="json")
            for rec in res["recommendations"]
        ],
        "rag_chunks_used": res["rag_chunks"],
    }


@router.get("/runs", response_model=list[AiAgentRunOut])
async def list_ai_agent_runs(
    limit: int = Query(20, ge=1, le=100),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[AiAgentRunOut]:
    rows = (
        await db.execute(
            select(GrowthAiAgentRun)
            .where(GrowthAiAgentRun.company_id == ctx.company_id)
            .order_by(desc(GrowthAiAgentRun.created_at))
            .limit(limit)
        )
    ).scalars().all()
    return [AiAgentRunOut.model_validate(r) for r in rows]


@router.get("/runs/{run_id}")
async def get_ai_agent_run_detail(
    run_id: UUID,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    run = (
        await db.execute(
            select(GrowthAiAgentRun).where(
                GrowthAiAgentRun.id == run_id,
                GrowthAiAgentRun.company_id == ctx.company_id,
            )
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="Ejecución de AI Agent no encontrada.")

    reports = (
        await db.execute(
            select(GrowthAiAgentReport)
            .where(
                GrowthAiAgentReport.run_id == run_id,
                GrowthAiAgentReport.company_id == ctx.company_id,
            )
            .order_by(GrowthAiAgentReport.created_at)
        )
    ).scalars().all()
    recs = (
        await db.execute(
            select(GrowthAiAgentRecommendation)
            .where(
                GrowthAiAgentRecommendation.run_id == run_id,
                GrowthAiAgentRecommendation.company_id == ctx.company_id,
            )
            .order_by(GrowthAiAgentRecommendation.priority_rank)
        )
    ).scalars().all()
    return {
        "run": AiAgentRunOut.model_validate(run).model_dump(mode="json"),
        "reports": [AiAgentReportOut.model_validate(r).model_dump(mode="json") for r in reports],
        "recommendations": [
            AiAgentRecommendationOut.model_validate(rec).model_dump(mode="json") for rec in recs
        ],
    }


@router.get("/recommendations", response_model=list[AiAgentRecommendationOut])
async def list_ai_agent_recommendations(
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
) -> list[AiAgentRecommendationOut]:
    stmt = select(GrowthAiAgentRecommendation).where(
        GrowthAiAgentRecommendation.company_id == ctx.company_id
    )
    if status_filter:
        stmt = stmt.where(GrowthAiAgentRecommendation.status == status_filter)
    stmt = stmt.order_by(
        desc(GrowthAiAgentRecommendation.created_at), GrowthAiAgentRecommendation.priority_rank
    ).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [AiAgentRecommendationOut.model_validate(r) for r in rows]


@router.post("/recommendations/{recommendation_id}/decision", response_model=AiAgentRecommendationOut)
async def decide_ai_agent_recommendation(
    recommendation_id: UUID,
    body: AiRecommendationDecisionRequest,
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.UPDATE)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> AiAgentRecommendationOut:
    """Aprueba o rechaza una propuesta del AI Agent sin ejecutar operaciones comerciales directo."""
    rec = await coordinator.decide_recommendation(
        db,
        company_id=ctx.company_id,
        recommendation_id=recommendation_id,
        user_id=ctx.user_id,
        decision=body.decision,
        note=body.note,
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Recomendación no encontrada.")
    await db.commit()
    return AiAgentRecommendationOut.model_validate(rec)


@router.get("/consumption")
async def get_ai_agent_consumption(
    limit: int = Query(50, ge=1, le=200),
    ctx: CompanyContext = Depends(require_company_permission(ModuleEnum.COMMERCIAL, ActionEnum.READ)),
    db: AsyncSession = Depends(get_db),
    coordinator: AiAgentCoordinatorService = Depends(get_ai_agent_coordinator),
) -> dict[str, Any]:
    """Retorna métricas de consumo, latencias y eventos de seguridad de Ollama local."""
    summary = await coordinator.get_consumption_summary(db, company_id=ctx.company_id, limit=limit)
    return {
        **{k: v for k, v in summary.items() if k != "logs"},
        "logs": [
            AiInferenceLogOut.model_validate(lg).model_dump(mode="json") for lg in summary["logs"]
        ],
    }
