"""Coordinador multi-agente de MELI GROWTH AI con Ollama local, RAG y control de seguridad."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import time
from typing import Any
from uuid import UUID

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.models.ai_agent import (
    GrowthAiAgentConfig,
    GrowthAiAgentRecommendation,
    GrowthAiAgentReport,
    GrowthAiAgentRun,
    GrowthAiInferenceLog,
    GrowthAiKnowledgeChunk,
)
from src.growth.services.ai_agent_rag import AiAgentKnowledgeService
from src.growth.services.ai_agent_security import (
    redact_sensitive_data,
    validate_local_ollama_url,
    validate_user_prompt_safety,
)
from src.growth.services.ai_agent_specialists import (
    AgentCandidateRecommendation,
    SpecialistContextResult,
    collect_advertising_context,
    collect_analysis_context,
    collect_listings_context,
    collect_opportunities_context,
    collect_pricing_context,
    interpret_specialist_with_ollama,
)
from src.growth.services.ollama_inference_service import (
    OllamaAvailabilityResult,
    OllamaInferenceService,
)


def _confidence_label(score: Decimal) -> str:
    if score >= Decimal("0.80"):
        return "alta"
    if score >= Decimal("0.55"):
        return "media"
    return "baja"


def prioritize_and_deconflict_candidates(
    *,
    contexts: dict[str, SpecialistContextResult],
    candidates: list[AgentCandidateRecommendation],
) -> list[dict[str, Any]]:
    """
    Prioriza acciones comerciales mediante lógica determinista auditable en Python.
    Evita conflictos cross-agente (ej. no escalar Ads si hay quiebre de stock o margen negativo).
    """
    analysis_metrics = (
        contexts["analysis_agent"].deterministic_metrics if "analysis_agent" in contexts else {}
    )
    listings_metrics = (
        contexts["listings_agent"].deterministic_metrics if "listings_agent" in contexts else {}
    )

    low_skus = {
        str(x.get("sku") or x.get("meli_item_id") or "")
        for x in (analysis_metrics.get("low_stock_skus") or [])
        + (analysis_metrics.get("out_of_stock_skus") or [])
    }
    weak_listing_ids = {
        str(x.get("meli_item_id") or "")
        for x in (listings_metrics.get("weak_listings") or [])
    }

    prioritized: list[dict[str, Any]] = []
    for cand in candidates:
        score = float(cand.base_priority_score)
        conflict_notes: list[str] = []

        # Regla cross-agente 1: no escalar publicidad si el producto está sin/bajo stock o publicación débil
        if cand.agent_role == "advertising_agent" and "increase" in cand.action_type:
            if cand.target_sku and cand.target_sku in low_skus:
                score -= 25.0
                conflict_notes.append(
                    "Prioridad ajustada (-25 pts) por inventario crítico detectado por Agente de Análisis."
                )
            if cand.meli_item_id and cand.meli_item_id in weak_listing_ids:
                score -= 15.0
                conflict_notes.append(
                    "Prioridad ajustada (-15 pts): conviene optimizar publicación antes de aumentar pauta."
                )

        # Regla cross-agente 2: pérdida o quiebre reciben bono de urgencia financiera
        if cand.action_type in {"profitability_loss_alert", "pricing_margin_recovery"}:
            score += 4.0

        # Ajuste por nivel de confianza verificable
        score += float(cand.confidence_level) * 5.0
        bounded_score = Decimal(str(round(min(max(score, 5.0), 100.0), 2)))

        reasoning = cand.reasoning_summary
        if conflict_notes:
            reasoning = f"{reasoning} {' '.join(conflict_notes)}"

        prioritized.append(
            {
                "priority_score": bounded_score,
                "agent_role": cand.agent_role,
                "action_type": cand.action_type,
                "target_sku": cand.target_sku,
                "meli_item_id": cand.meli_item_id,
                "title": cand.title,
                "proposed_action": cand.proposed_action,
                "evidence": cand.evidence,
                "reasoning_summary": reasoning,
                "estimated_impact": cand.estimated_impact,
                "confidence_level": cand.confidence_level,
                "confidence_label": _confidence_label(cand.confidence_level),
            }
        )

    prioritized.sort(key=lambda x: x["priority_score"], reverse=True)
    for idx, item in enumerate(prioritized, start=1):
        item["priority_rank"] = idx
    return prioritized


class AiAgentCoordinatorService:
    """Orquestador principal del ecosistema AI AGENT sobre Ollama local."""

    def __init__(
        self,
        inference_service: OllamaInferenceService | None = None,
        rag_service: AiAgentKnowledgeService | None = None,
    ) -> None:
        self._inference = inference_service or OllamaInferenceService()
        self._rag = rag_service or AiAgentKnowledgeService(inference_service=self._inference)

    async def get_or_create_config(
        self, db: AsyncSession, *, company_id: UUID
    ) -> GrowthAiAgentConfig:
        stmt = select(GrowthAiAgentConfig).where(GrowthAiAgentConfig.company_id == company_id)
        cfg = (await db.execute(stmt)).scalar_one_or_none()
        if cfg is None:
            cfg = GrowthAiAgentConfig(
                company_id=company_id,
                provider="ollama_local",
                ollama_base_url=self._inference.DEFAULT_BASE_URL,
                primary_model=self._inference.DEFAULT_MODEL,
                fallback_model="qwen2.5:7b",
                embedding_model="nomic-embed-text",
                model_overrides_json={},
                timeout_seconds=20.0,
                temperature=0.15,
                max_tokens=1500,
                enable_rag=True,
                strict_local_only=True,
                available_models_cache=[],
                last_health_status="unchecked",
            )
            db.add(cfg)
            await db.flush()
        return cfg

    async def update_config(
        self, db: AsyncSession, *, company_id: UUID, payload: dict[str, Any]
    ) -> GrowthAiAgentConfig:
        cfg = await self.get_or_create_config(db, company_id=company_id)
        strict_local = bool(payload.get("strict_local_only", cfg.strict_local_only))
        clean_url = validate_local_ollama_url(
            str(payload.get("ollama_base_url") or cfg.ollama_base_url),
            strict_local_only=strict_local,
        )
        cfg.ollama_base_url = clean_url
        cfg.strict_local_only = strict_local
        if payload.get("primary_model"):
            cfg.primary_model = str(payload["primary_model"]).strip()[:100]
        if payload.get("fallback_model"):
            cfg.fallback_model = str(payload["fallback_model"]).strip()[:100]
        if payload.get("embedding_model"):
            cfg.embedding_model = str(payload["embedding_model"]).strip()[:100]
        if payload.get("model_overrides_json") is not None:
            cfg.model_overrides_json = dict(payload["model_overrides_json"])
        if payload.get("timeout_seconds") is not None:
            cfg.timeout_seconds = max(1.0, min(float(payload["timeout_seconds"]), 120.0))
        if payload.get("temperature") is not None:
            cfg.temperature = max(0.0, min(float(payload["temperature"]), 0.5))
        if payload.get("max_tokens") is not None:
            cfg.max_tokens = max(128, min(int(payload["max_tokens"]), 4096))
        if payload.get("enable_rag") is not None:
            cfg.enable_rag = bool(payload["enable_rag"])
        await db.flush()
        return cfg

    async def check_ollama_health(
        self, db: AsyncSession, *, company_id: UUID
    ) -> OllamaAvailabilityResult:
        cfg = await self.get_or_create_config(db, company_id=company_id)
        res = await self._inference.check_availability(
            base_url=cfg.ollama_base_url,
            model_name=cfg.primary_model,
            timeout_seconds=min(float(cfg.timeout_seconds), 8.0),
            strict_local_only=cfg.strict_local_only,
        )
        cfg.last_health_status = res.status
        cfg.last_health_checked_at = datetime.now(timezone.utc)
        cfg.last_latency_ms = res.latency_ms
        if res.installed_models:
            cfg.available_models_cache = res.installed_models
        await db.flush()
        return res

    async def upsert_knowledge(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        doc_key: str,
        category: str,
        title: str,
        content_text: str,
    ) -> GrowthAiKnowledgeChunk:
        cfg = await self.get_or_create_config(db, company_id=company_id)
        return await self._rag.upsert_chunk(
            db,
            company_id=company_id,
            doc_key=doc_key,
            category=category,
            title=title,
            content_text=content_text,
            ollama_base_url=cfg.ollama_base_url,
            embedding_model=cfg.embedding_model,
            strict_local_only=cfg.strict_local_only,
        )

    async def list_knowledge(
        self, db: AsyncSession, *, company_id: UUID
    ) -> list[GrowthAiKnowledgeChunk]:
        stmt = (
            select(GrowthAiKnowledgeChunk)
            .where(GrowthAiKnowledgeChunk.company_id == company_id)
            .order_by(GrowthAiKnowledgeChunk.category, GrowthAiKnowledgeChunk.doc_key)
        )
        return list((await db.execute(stmt)).scalars().all())

    async def run_coordinated_analysis(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        user_id: UUID | None = None,
        meli_account_id: UUID | None = None,
        user_objective: str | None = None,
        focus_area: str = "all",
        model_override: str | None = None,
        auto_detect_opportunities: bool = True,
    ) -> dict[str, Any]:
        """Ejecuta los 5 agentes especialistas + coordinador priorizando acciones con Ollama local."""
        cfg = await self.get_or_create_config(db, company_id=company_id)

        # 1. Control estricto contra prompt injection / SQL / código arbitrario / exfiltración
        guard = validate_user_prompt_safety(user_objective)
        if not guard.is_safe:
            db.add(
                GrowthAiInferenceLog(
                    company_id=company_id,
                    run_id=None,
                    agent_role="agent_coordinator",
                    provider_used="security_guard",
                    model_name=model_override or cfg.primary_model,
                    operation_type="security_check",
                    prompt_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                    latency_ms=0,
                    status="security_blocked",
                    error_message=guard.reason,
                    security_blocked=True,
                    security_flags=[guard.violation_type or "UNSAFE_INPUT"],
                )
            )
            await db.flush()
            raise PermissionError(guard.reason or "Instrucción bloqueada por política de seguridad.")

        t_run_start = time.perf_counter()
        requested_model = (model_override or cfg.primary_model).strip()

        run = GrowthAiAgentRun(
            company_id=company_id,
            meli_account_id=meli_account_id,
            requested_by_user_id=user_id,
            trigger_type="manual",
            focus_area=focus_area,
            user_objective_sanitized=guard.sanitized_text or None,
            model_used=requested_model,
            provider_used="ollama_local",
            status="running",
            security_events=[],
        )
        db.add(run)
        await db.flush()

        # 2. RAG local opcional (si está habilitado, indexa playbooks por defecto y recupera relevantes)
        rag_chunks: list[dict[str, Any]] = []
        if cfg.enable_rag:
            await self._rag.ensure_default_playbooks(
                db,
                company_id=company_id,
                ollama_base_url=cfg.ollama_base_url,
                embedding_model=cfg.embedding_model,
                strict_local_only=cfg.strict_local_only,
            )
            rag_chunks = await self._rag.retrieve_relevant_chunks(
                db,
                company_id=company_id,
                query_text=guard.sanitized_text or f"Mercado Libre México {focus_area} rentabilidad ventas",
                ollama_base_url=cfg.ollama_base_url,
                embedding_model=cfg.embedding_model,
                top_k=3,
                strict_local_only=cfg.strict_local_only,
            )

        # 3. Ejecutar los 5 recolectores deterministas en Python (cero cálculos en LLM)
        contexts: dict[str, SpecialistContextResult] = {}
        role_collectors = {
            "analysis_agent": collect_analysis_context(
                db, company_id=company_id, meli_account_id=meli_account_id
            ),
            "listings_agent": collect_listings_context(
                db, company_id=company_id, meli_account_id=meli_account_id
            ),
            "pricing_agent": collect_pricing_context(
                db, company_id=company_id, meli_account_id=meli_account_id
            ),
            "opportunities_agent": collect_opportunities_context(
                db,
                company_id=company_id,
                meli_account_id=meli_account_id,
                auto_detect=auto_detect_opportunities,
            ),
            "advertising_agent": collect_advertising_context(
                db, company_id=company_id, meli_account_id=meli_account_id
            ),
        }
        focus_map = {
            "analysis": "analysis_agent",
            "listings": "listings_agent",
            "pricing": "pricing_agent",
            "opportunities": "opportunities_agent",
            "advertising": "advertising_agent",
        }
        selected_role = focus_map.get(focus_area)

        all_candidates: list[AgentCandidateRecommendation] = []
        all_security_events: list[dict[str, Any]] = []
        for role_name, coro in role_collectors.items():
            res_ctx = await coro
            if selected_role is None or role_name == selected_role:
                contexts[role_name] = res_ctx
                all_candidates.extend(res_ctx.candidates)
                all_security_events.extend(res_ctx.security_events)
            else:
                # Conserva métricas solo para desconflictización cross-agente sin generar reportes extra
                contexts[role_name] = res_ctx
        if selected_role is not None:
            report_roles = [selected_role]
        else:
            report_roles = list(role_collectors.keys())

        # 4. Interpretar cada especialista vía Ollama local y registrar consumo por agente
        total_tokens = 0
        reports_out: list[GrowthAiAgentReport] = []
        overrides = dict(cfg.model_overrides_json or {})
        providers_seen: set[str] = set()

        for role_name in report_roles:
            ctx_res = contexts[role_name]
            agent_model = str(model_override or overrides.get(role_name) or cfg.primary_model)
            (
                interp,
                expl,
                provider_used,
                model_used,
                p_toks,
                c_toks,
                lat_ms,
                inf_status,
                err_msg,
                ol_dur_ms,
            ) = await interpret_specialist_with_ollama(
                inference=self._inference,
                agent_role=role_name,
                context=ctx_res,
                rag_chunks=rag_chunks,
                ollama_base_url=cfg.ollama_base_url,
                model_name=agent_model,
                fallback_model=cfg.fallback_model,
                temperature=cfg.temperature,
                max_tokens=cfg.max_tokens,
                timeout_seconds=cfg.timeout_seconds,
                strict_local_only=cfg.strict_local_only,
                user_objective=guard.sanitized_text or None,
            )
            providers_seen.add(provider_used)
            used_toks = p_toks + c_toks
            total_tokens += used_toks

            report = GrowthAiAgentReport(
                company_id=company_id,
                run_id=run.id,
                agent_role=role_name,
                status="completed",
                deterministic_metrics=ctx_res.deterministic_metrics,
                ai_interpretation=interp,
                decision_explanation=expl,
                confidence_level=ctx_res.default_confidence,
                provider_used=provider_used,
                model_used=model_used,
                latency_ms=lat_ms,
                tokens_used=used_toks,
            )
            db.add(report)
            reports_out.append(report)

            sec_flags = [
                str(ev.get("type") or "SECURITY_NOTICE")
                for ev in ctx_res.security_events
            ]
            db.add(
                GrowthAiInferenceLog(
                    company_id=company_id,
                    run_id=run.id,
                    agent_role=role_name,
                    provider_used=provider_used,
                    model_name=model_used,
                    operation_type="specialist_chat",
                    prompt_tokens=p_toks,
                    completion_tokens=c_toks,
                    total_tokens=used_toks,
                    latency_ms=lat_ms,
                    ollama_total_duration_ms=ol_dur_ms,
                    status=inf_status if provider_used == "ollama_local" else (inf_status or "fallback"),
                    error_message=err_msg,
                    security_blocked=False,
                    security_flags=sec_flags,
                )
            )

        # 5. Priorizar y desconflictizar acciones comerciales en Python
        prioritized_recs = prioritize_and_deconflict_candidates(
            contexts=contexts, candidates=all_candidates
        )

        # 6. Agente Coordinador (6to agente): sintetiza prioridades globales y explica decisiones
        coord_model = str(model_override or overrides.get("agent_coordinator") or cfg.primary_model)
        coord_system_prompt = (
            "Eres el Coordinador de Agentes Comerciales de MELI GROWTH AI para Mercado Libre México.\n"
            "REGLAS:\n"
            "1. NO calcules métricas ni inventes cifras; cita solo lo que está en `prioritized_actions` y `agent_summaries`.\n"
            "2. Explica por qué el top de acciones quedó priorizado arriba frente a otras opciones.\n"
            "3. Nunca ordenes aplicar cambios automáticos en Mercado Libre; toda acción requiere aprobación humana.\n"
            '4. Responde exclusivamente en JSON: {"overall_priority_summary": "...", "executive_decision_explanation": "..."}.'
        )
        coord_payload = {
            "user_objective": guard.sanitized_text or "Maximizar rentabilidad y crecimiento seguro en MLM",
            "agent_summaries": {
                r.agent_role: {
                    "interpretation": r.ai_interpretation,
                    "metrics": r.deterministic_metrics,
                }
                for r in reports_out
            },
            "prioritized_actions": [
                {
                    "rank": item["priority_rank"],
                    "score": float(item["priority_score"]),
                    "agent": item["agent_role"],
                    "title": item["title"],
                    "confidence_label": item["confidence_label"],
                }
                for item in prioritized_recs[:6]
            ],
            "rag_guidelines": [
                {"title": c["title"], "content": c["content_text"]} for c in rag_chunks[:2]
            ],
        }
        coord_inf = await self._inference.generate_structured_json(
            base_url=cfg.ollama_base_url,
            model_name=coord_model,
            system_prompt=coord_system_prompt,
            user_payload=coord_payload,
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
            timeout_seconds=cfg.timeout_seconds,
            strict_local_only=cfg.strict_local_only,
        )
        if coord_inf.success and coord_inf.parsed_json:
            coord_summary = redact_sensitive_data(
                str(coord_inf.parsed_json.get("overall_priority_summary") or "")
            ).strip()
            coord_expl = redact_sensitive_data(
                str(coord_inf.parsed_json.get("executive_decision_explanation") or "")
            ).strip()
            coord_provider = coord_inf.provider_used
            coord_status = "success"
        else:
            coord_summary = ""
            coord_expl = ""
            coord_provider = "deterministic_fallback"
            coord_status = coord_inf.status

        if not coord_summary:
            if prioritized_recs:
                top_item = prioritized_recs[0]
                coord_summary = (
                    f"Prioridad #1 ({top_item['priority_score']} pts): {top_item['title']} "
                    f"[{top_item['agent_role']}]. Total de acciones sugeridas: {len(prioritized_recs)}."
                )
            else:
                coord_summary = "No se detectaron alertas críticas ni acciones pendientes en los datos actuales."
        if not coord_expl:
            coord_expl = (
                "El coordinador evaluó los 5 subagentes usando cifras verificadas en Python, aplicó reglas de "
                "desconflictización (stock/margen antes de pauta) y dejó todas las propuestas en espera de aprobación humana."
            )

        providers_seen.add(coord_provider)
        coord_toks = coord_inf.total_tokens
        total_tokens += coord_toks

        coord_report = GrowthAiAgentReport(
            company_id=company_id,
            run_id=run.id,
            agent_role="agent_coordinator",
            status="completed",
            deterministic_metrics={
                "agents_executed": list(contexts.keys()),
                "total_recommendations": len(prioritized_recs),
                "top_priority_score": float(prioritized_recs[0]["priority_score"])
                if prioritized_recs
                else 0.0,
                "rag_chunks_used": len(rag_chunks),
                "security_events_count": len(all_security_events),
            },
            ai_interpretation=coord_summary,
            decision_explanation=coord_expl,
            confidence_level=Decimal("0.8800") if prioritized_recs else Decimal("0.7000"),
            provider_used=coord_provider,
            model_used=coord_inf.model_name,
            latency_ms=coord_inf.latency_ms,
            tokens_used=coord_toks,
        )
        db.add(coord_report)
        reports_out.append(coord_report)

        db.add(
            GrowthAiInferenceLog(
                company_id=company_id,
                run_id=run.id,
                agent_role="agent_coordinator",
                provider_used=coord_provider,
                model_name=coord_inf.model_name,
                operation_type="coordinator_chat",
                prompt_tokens=coord_inf.prompt_tokens,
                completion_tokens=coord_inf.completion_tokens,
                total_tokens=coord_toks,
                latency_ms=coord_inf.latency_ms,
                ollama_total_duration_ms=coord_inf.ollama_total_duration_ms,
                status=coord_status,
                error_message=coord_inf.error_message,
                security_blocked=False,
                security_flags=[ev["type"] for ev in all_security_events],
            )
        )

        # 7. Persistir recomendaciones priorizadas (SIEMPRE executed_directly=False, pending_approval)
        recs_models: list[GrowthAiAgentRecommendation] = []
        for item in prioritized_recs:
            rec = GrowthAiAgentRecommendation(
                company_id=company_id,
                run_id=run.id,
                meli_account_id=meli_account_id,
                priority_rank=item["priority_rank"],
                priority_score=item["priority_score"],
                agent_role=item["agent_role"],
                action_type=item["action_type"],
                target_sku=item["target_sku"],
                meli_item_id=item["meli_item_id"],
                title=item["title"],
                proposed_action=item["proposed_action"],
                evidence=item["evidence"],
                reasoning_summary=item["reasoning_summary"],
                estimated_impact=item["estimated_impact"],
                confidence_level=item["confidence_level"],
                confidence_label=item["confidence_label"],
                status="pending_approval",
                executed_directly=False,
            )
            db.add(rec)
            recs_models.append(rec)

        run.overall_priority_summary = coord_summary
        run.executive_decision_explanation = coord_expl
        run.total_recommendations = len(recs_models)
        run.total_latency_ms = int((time.perf_counter() - t_run_start) * 1000)
        run.total_tokens = total_tokens
        run.rag_chunks_used = len(rag_chunks)
        run.security_events = all_security_events
        run.provider_used = (
            "ollama_local"
            if "ollama_local" in providers_seen
            else "deterministic_fallback"
        )
        run.model_used = coord_inf.model_name
        run.status = "completed"
        await db.flush()

        return {
            "run": run,
            "reports": reports_out,
            "recommendations": recs_models,
            "rag_chunks": rag_chunks,
        }

    async def decide_recommendation(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        recommendation_id: UUID,
        user_id: UUID,
        decision: str,
        note: str | None = None,
    ) -> GrowthAiAgentRecommendation | None:
        """Registra aprobación o rechazo humano sin ejecutar cambios automáticos en MeLi."""
        stmt = select(GrowthAiAgentRecommendation).where(
            GrowthAiAgentRecommendation.id == recommendation_id,
            GrowthAiAgentRecommendation.company_id == company_id,
        )
        rec = (await db.execute(stmt)).scalar_one_or_none()
        if rec is None:
            return None

        rec.status = "approved" if decision == "approve" else "rejected"
        rec.executed_directly = False  # Regla estricta: el AI Agent nunca ejecuta operaciones directo
        rec.reviewed_by_user_id = user_id
        rec.reviewed_at = datetime.now(timezone.utc)
        rec.review_note = redact_sensitive_data(note) if note else None
        await db.flush()
        return rec

    async def get_consumption_summary(
        self, db: AsyncSession, *, company_id: UUID, limit: int = 50
    ) -> dict[str, Any]:
        """Consulta métricas agregadas y detalle reciente de consumo Ollama y eventos de seguridad."""
        agg_stmt = select(
            func.count(GrowthAiInferenceLog.id),
            func.coalesce(func.sum(GrowthAiInferenceLog.prompt_tokens), 0),
            func.coalesce(func.sum(GrowthAiInferenceLog.completion_tokens), 0),
            func.coalesce(func.sum(GrowthAiInferenceLog.total_tokens), 0),
            func.coalesce(func.avg(GrowthAiInferenceLog.latency_ms), 0),
        ).where(GrowthAiInferenceLog.company_id == company_id)
        cnt, p_sum, c_sum, t_sum, avg_lat = (await db.execute(agg_stmt)).one()

        logs = list(
            (
                await db.execute(
                    select(GrowthAiInferenceLog)
                    .where(GrowthAiInferenceLog.company_id == company_id)
                    .order_by(desc(GrowthAiInferenceLog.created_at))
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        blocked_count = sum(1 for lg in logs if lg.security_blocked)
        timeout_count = sum(1 for lg in logs if lg.status == "timeout")
        return {
            "total_inferences": int(cnt or 0),
            "prompt_tokens_total": int(p_sum or 0),
            "completion_tokens_total": int(c_sum or 0),
            "total_tokens": int(t_sum or 0),
            "avg_latency_ms": round(float(avg_lat or 0.0), 1),
            "timeouts_recent": timeout_count,
            "security_blocks_recent": blocked_count,
            "logs": logs,
        }
