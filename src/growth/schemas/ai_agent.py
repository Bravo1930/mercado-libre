"""Esquemas Pydantic del módulo AI AGENT con Ollama local (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AiAgentConfigUpdateRequest(BaseModel):
    ollama_base_url: str | None = Field(default=None, max_length=255)
    primary_model: str | None = Field(default=None, min_length=2, max_length=100)
    fallback_model: str | None = Field(default=None, min_length=2, max_length=100)
    embedding_model: str | None = Field(default=None, min_length=2, max_length=100)
    model_overrides_json: dict[str, str] | None = None
    timeout_seconds: float | None = Field(default=None, ge=1.0, le=120.0)
    temperature: float | None = Field(default=None, ge=0.0, le=0.5)
    max_tokens: int | None = Field(default=None, ge=128, le=4096)
    enable_rag: bool | None = None
    strict_local_only: bool | None = None


class AiAgentConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    provider: str
    ollama_base_url: str
    primary_model: str
    fallback_model: str
    embedding_model: str
    model_overrides_json: dict[str, Any]
    timeout_seconds: float
    temperature: float
    max_tokens: int
    enable_rag: bool
    strict_local_only: bool
    available_models_cache: list[str]
    last_health_status: str
    last_health_checked_at: datetime | None = None
    last_latency_ms: int | None = None
    updated_at: datetime


class OllamaHealthOut(BaseModel):
    status: str
    reachable: bool
    model_available: bool
    base_url: str
    configured_model: str
    installed_models: list[str]
    latency_ms: int
    error_message: str | None = None


class AiKnowledgeUpsertRequest(BaseModel):
    doc_key: str = Field(..., min_length=2, max_length=120)
    category: str = Field(default="mlm_playbook", min_length=2, max_length=48)
    title: str = Field(..., min_length=3, max_length=200)
    content_text: str = Field(..., min_length=10, max_length=3000)


class AiKnowledgeChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    doc_key: str
    category: str
    title: str
    content_text: str
    embedding_model: str
    content_hash: str
    updated_at: datetime


class RunAiAgentRequest(BaseModel):
    meli_account_id: UUID | None = None
    user_objective: str | None = Field(default=None, max_length=1200)
    focus_area: Literal[
        "all", "analysis", "listings", "pricing", "opportunities", "advertising"
    ] = "all"
    model_override: str | None = Field(default=None, max_length=100)
    auto_detect_opportunities: bool = True


class AiAgentReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    agent_role: str
    status: str
    deterministic_metrics: dict[str, Any]
    ai_interpretation: str | None = None
    decision_explanation: str | None = None
    confidence_level: Decimal
    provider_used: str
    model_used: str
    latency_ms: int
    tokens_used: int
    created_at: datetime


class AiAgentRecommendationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    meli_account_id: UUID | None = None
    priority_rank: int
    priority_score: Decimal
    agent_role: str
    action_type: str
    target_sku: str | None = None
    meli_item_id: str | None = None
    title: str
    proposed_action: str
    evidence: dict[str, Any]
    reasoning_summary: str
    estimated_impact: dict[str, Any]
    confidence_level: Decimal
    confidence_label: str
    status: str
    executed_directly: bool
    reviewed_by_user_id: UUID | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    created_at: datetime


class AiAgentRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    meli_account_id: UUID | None = None
    trigger_type: str
    focus_area: str
    user_objective_sanitized: str | None = None
    model_used: str
    provider_used: str
    status: str
    overall_priority_summary: str | None = None
    executive_decision_explanation: str | None = None
    total_recommendations: int
    total_latency_ms: int
    total_tokens: int
    rag_chunks_used: int
    security_events: list[dict[str, Any]]
    created_at: datetime


class AiRecommendationDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=500)


class AiInferenceLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID | None = None
    agent_role: str
    provider_used: str
    model_name: str
    operation_type: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    ollama_total_duration_ms: int | None = None
    status: str
    error_message: str | None = None
    security_blocked: bool
    security_flags: list[str]
    created_at: datetime
