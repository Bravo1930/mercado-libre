"""Tablas del módulo AI AGENT con Ollama local (MELI GROWTH AI).

Revision ID: 20261128_0009
Revises: 20261128_0008
Create Date: 2026-11-28 01:35:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0009"
down_revision: str | Sequence[str] | None = "20261128_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_ai_agent_configs",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("ollama_base_url", sa.String(255), nullable=False),
        sa.Column("primary_model", sa.String(100), nullable=False),
        sa.Column("fallback_model", sa.String(100), nullable=False),
        sa.Column("embedding_model", sa.String(100), nullable=False),
        sa.Column("model_overrides_json", JSON_COMPAT, nullable=False),
        sa.Column("timeout_seconds", sa.Float(), nullable=False),
        sa.Column("temperature", sa.Float(), nullable=False),
        sa.Column("max_tokens", sa.Integer(), nullable=False),
        sa.Column("enable_rag", sa.Boolean(), nullable=False),
        sa.Column("strict_local_only", sa.Boolean(), nullable=False),
        sa.Column("available_models_cache", JSON_COMPAT, nullable=False),
        sa.Column("last_health_status", sa.String(32), nullable=False),
        sa.Column("last_health_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_latency_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", name="uq_growth_ai_agent_configs_company"),
    )
    op.create_index("ix_growth_ai_agent_configs_company_id", "growth_ai_agent_configs", ["company_id"])

    op.create_table(
        "growth_ai_agent_runs",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=True),
        sa.Column("requested_by_user_id", GUID(), nullable=True),
        sa.Column("trigger_type", sa.String(32), nullable=False),
        sa.Column("focus_area", sa.String(48), nullable=False),
        sa.Column("user_objective_sanitized", sa.Text(), nullable=True),
        sa.Column("model_used", sa.String(100), nullable=False),
        sa.Column("provider_used", sa.String(48), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("overall_priority_summary", sa.Text(), nullable=True),
        sa.Column("executive_decision_explanation", sa.Text(), nullable=True),
        sa.Column("total_recommendations", sa.Integer(), nullable=False),
        sa.Column("total_latency_ms", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("rag_chunks_used", sa.Integer(), nullable=False),
        sa.Column("security_events", JSON_COMPAT, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requested_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_growth_ai_runs_company_created", "growth_ai_agent_runs", ["company_id", "created_at"])
    op.create_index("ix_growth_ai_runs_acct_created", "growth_ai_agent_runs", ["meli_account_id", "created_at"])

    op.create_table(
        "growth_ai_agent_reports",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("run_id", GUID(), nullable=False),
        sa.Column("agent_role", sa.String(48), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("deterministic_metrics", JSON_COMPAT, nullable=False),
        sa.Column("ai_interpretation", sa.Text(), nullable=True),
        sa.Column("decision_explanation", sa.Text(), nullable=True),
        sa.Column("confidence_level", sa.Numeric(5, 4), nullable=False),
        sa.Column("provider_used", sa.String(48), nullable=False),
        sa.Column("model_used", sa.String(100), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("tokens_used", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["growth_ai_agent_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_growth_ai_reports_run_role", "growth_ai_agent_reports", ["run_id", "agent_role"])

    op.create_table(
        "growth_ai_agent_recommendations",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("run_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=True),
        sa.Column("priority_rank", sa.Integer(), nullable=False),
        sa.Column("priority_score", sa.Numeric(6, 2), nullable=False),
        sa.Column("agent_role", sa.String(48), nullable=False),
        sa.Column("action_type", sa.String(64), nullable=False),
        sa.Column("target_sku", sa.String(120), nullable=True),
        sa.Column("meli_item_id", sa.String(64), nullable=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("proposed_action", sa.Text(), nullable=False),
        sa.Column("evidence", JSON_COMPAT, nullable=False),
        sa.Column("reasoning_summary", sa.Text(), nullable=False),
        sa.Column("estimated_impact", JSON_COMPAT, nullable=False),
        sa.Column("confidence_level", sa.Numeric(5, 4), nullable=False),
        sa.Column("confidence_label", sa.String(24), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("executed_directly", sa.Boolean(), nullable=False),
        sa.Column("reviewed_by_user_id", GUID(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["growth_ai_agent_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_growth_ai_recs_company_status", "growth_ai_agent_recommendations", ["company_id", "status"])
    op.create_index("ix_growth_ai_recs_run_rank", "growth_ai_agent_recommendations", ["run_id", "priority_rank"])

    op.create_table(
        "growth_ai_inference_logs",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("run_id", GUID(), nullable=True),
        sa.Column("agent_role", sa.String(48), nullable=False),
        sa.Column("provider_used", sa.String(48), nullable=False),
        sa.Column("model_name", sa.String(100), nullable=False),
        sa.Column("operation_type", sa.String(32), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("ollama_total_duration_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("security_blocked", sa.Boolean(), nullable=False),
        sa.Column("security_flags", JSON_COMPAT, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["growth_ai_agent_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_growth_ai_logs_company_created", "growth_ai_inference_logs", ["company_id", "created_at"])
    op.create_index("ix_growth_ai_logs_model_status", "growth_ai_inference_logs", ["model_name", "status"])

    op.create_table(
        "growth_ai_knowledge_chunks",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("doc_key", sa.String(120), nullable=False),
        sa.Column("category", sa.String(48), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("embedding_vector", JSON_COMPAT, nullable=False),
        sa.Column("embedding_model", sa.String(100), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "doc_key", name="uq_growth_ai_kb_company_key"),
    )
    op.create_index("ix_growth_ai_knowledge_chunks_company_id", "growth_ai_knowledge_chunks", ["company_id"])


def downgrade() -> None:
    op.drop_table("growth_ai_knowledge_chunks")
    op.drop_table("growth_ai_inference_logs")
    op.drop_table("growth_ai_agent_recommendations")
    op.drop_table("growth_ai_agent_reports")
    op.drop_table("growth_ai_agent_runs")
    op.drop_table("growth_ai_agent_configs")
