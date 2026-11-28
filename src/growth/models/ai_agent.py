"""Modelos ORM para el módulo AI AGENT con Ollama local (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, GUID, TimestampMixin

JSON_COMPAT = JSON().with_variant(JSONB, "postgresql")


class _AiAgentUUIDPKMixin:
    """Clave primaria UUID portátil para PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthAiAgentConfig(_AiAgentUUIDPKMixin, Base, TimestampMixin):
    """Configuración administrativa por empresa para el motor Ollama local del AI Agent."""

    __tablename__ = "growth_ai_agent_configs"
    __table_args__ = (UniqueConstraint("company_id", name="uq_growth_ai_agent_configs_company"),)

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False, default="ollama_local")
    ollama_base_url: Mapped[str] = mapped_column(
        String(255), nullable=False, default="http://127.0.0.1:11434"
    )
    primary_model: Mapped[str] = mapped_column(String(100), nullable=False, default="llama3.2")
    fallback_model: Mapped[str] = mapped_column(String(100), nullable=False, default="qwen2.5:7b")
    embedding_model: Mapped[str] = mapped_column(
        String(100), nullable=False, default="nomic-embed-text"
    )
    model_overrides_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_COMPAT, nullable=False, default=dict
    )
    timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    temperature: Mapped[float] = mapped_column(Float, nullable=False, default=0.15)
    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=1500)
    enable_rag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    strict_local_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    available_models_cache: Mapped[list[str]] = mapped_column(
        JSON_COMPAT, nullable=False, default=list
    )
    last_health_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unchecked")
    last_health_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class GrowthAiAgentRun(_AiAgentUUIDPKMixin, Base, TimestampMixin):
    """Corrida coordinada de los 5 subagentes + coordinador comercial para Mercado Libre México."""

    __tablename__ = "growth_ai_agent_runs"
    __table_args__ = (
        Index("ix_growth_ai_runs_company_created", "company_id", "created_at"),
        Index("ix_growth_ai_runs_acct_created", "meli_account_id", "created_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    requested_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    focus_area: Mapped[str] = mapped_column(String(48), nullable=False, default="all")
    user_objective_sanitized: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_used: Mapped[str] = mapped_column(String(100), nullable=False, default="llama3.2")
    provider_used: Mapped[str] = mapped_column(String(48), nullable=False, default="ollama_local")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    overall_priority_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    executive_decision_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_recommendations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rag_chunks_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    security_events: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_COMPAT, nullable=False, default=list
    )


class GrowthAiAgentReport(_AiAgentUUIDPKMixin, Base, TimestampMixin):
    """Resultado individual de cada agente especializado (análisis, publicaciones, precios, etc.)."""

    __tablename__ = "growth_ai_agent_reports"
    __table_args__ = (Index("ix_growth_ai_reports_run_role", "run_id", "agent_role"),)

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("growth_ai_agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # analysis_agent | listings_agent | pricing_agent | opportunities_agent | advertising_agent | agent_coordinator
    agent_role: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    deterministic_metrics: Mapped[dict[str, Any]] = mapped_column(
        JSON_COMPAT, nullable=False, default=dict
    )
    ai_interpretation: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence_level: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, default=Decimal("0.0000")
    )
    provider_used: Mapped[str] = mapped_column(String(48), nullable=False, default="ollama_local")
    model_used: Mapped[str] = mapped_column(String(100), nullable=False, default="llama3.2")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class GrowthAiAgentRecommendation(_AiAgentUUIDPKMixin, Base, TimestampMixin):
    """Recomendación comercial priorizada por el coordinador con evidencia y aprobación humana."""

    __tablename__ = "growth_ai_agent_recommendations"
    __table_args__ = (
        Index("ix_growth_ai_recs_company_status", "company_id", "status"),
        Index("ix_growth_ai_recs_run_rank", "run_id", "priority_rank"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("growth_ai_agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    priority_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    priority_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("0.00")
    )
    agent_role: Mapped[str] = mapped_column(String(48), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_sku: Mapped[str | None] = mapped_column(String(120), nullable=True)
    meli_item_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    proposed_action: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    reasoning_summary: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_impact: Mapped[dict[str, Any]] = mapped_column(
        JSON_COMPAT, nullable=False, default=dict
    )
    confidence_level: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, default=Decimal("0.0000")
    )
    confidence_label: Mapped[str] = mapped_column(String(24), nullable=False, default="media")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_approval")
    executed_directly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reviewed_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class GrowthAiInferenceLog(_AiAgentUUIDPKMixin, Base, TimestampMixin):
    """Registro auditable de consumo, tiempos de respuesta, errores y seguridad de Ollama."""

    __tablename__ = "growth_ai_inference_logs"
    __table_args__ = (
        Index("ix_growth_ai_logs_company_created", "company_id", "created_at"),
        Index("ix_growth_ai_logs_model_status", "model_name", "status"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_ai_agent_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    agent_role: Mapped[str] = mapped_column(String(48), nullable=False)
    provider_used: Mapped[str] = mapped_column(String(48), nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    operation_type: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ollama_total_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    security_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    security_flags: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)


class GrowthAiKnowledgeChunk(_AiAgentUUIDPKMixin, Base, TimestampMixin):
    """Base de conocimiento interna verificada con embeddings locales para RAG."""

    __tablename__ = "growth_ai_knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("company_id", "doc_key", name="uq_growth_ai_kb_company_key"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    doc_key: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(48), nullable=False, default="mlm_playbook")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_vector: Mapped[list[float]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False, default="nomic-embed-text")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
