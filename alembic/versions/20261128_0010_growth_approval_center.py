"""Tablas del módulo APPROVAL CENTER (MELI GROWTH AI).

Revision ID: 20261128_0010
Revises: 20261128_0009
Create Date: 2026-11-28 01:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0010"
down_revision: str | Sequence[str] | None = "20261128_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_approval_proposals",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("source_module", sa.String(48), nullable=False),
        sa.Column("source_reference_id", GUID(), nullable=True),
        sa.Column("action_type", sa.String(48), nullable=False),
        sa.Column("target_resource_type", sa.String(48), nullable=False),
        sa.Column("target_resource_id", sa.String(128), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("before_state", JSON_COMPAT, nullable=False),
        sa.Column("after_state", JSON_COMPAT, nullable=False),
        sa.Column("modified_after_state", JSON_COMPAT, nullable=True),
        sa.Column("before_after_diff", JSON_COMPAT, nullable=False),
        sa.Column("estimated_financial_impact_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("estimated_impact_detail", JSON_COMPAT, nullable=False),
        sa.Column("risk_level", sa.String(24), nullable=False),
        sa.Column("risk_reason", sa.Text(), nullable=False),
        sa.Column("data_version_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("proposed_by_user_id", GUID(), nullable=True),
        sa.Column("proposed_by_email", sa.String(255), nullable=True),
        sa.Column("authorized_by_user_id", GUID(), nullable=True),
        sa.Column("authorized_by_email", sa.String(255), nullable=True),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backend_authorization_id", GUID(), nullable=True),
        sa.Column("executed_by_user_id", GUID(), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("execution_idempotency_key", sa.String(128), nullable=True),
        sa.Column("verification_status", sa.String(32), nullable=False),
        sa.Column("verified_state_after", JSON_COMPAT, nullable=True),
        sa.Column("rollback_payload", JSON_COMPAT, nullable=True),
        sa.Column("recovered_by_user_id", GUID(), nullable=True),
        sa.Column("recovered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["authorized_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["executed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["recovered_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_idempotency_key"),
    )
    op.create_index(
        "ix_growth_approval_comp_status",
        "growth_approval_proposals",
        ["company_id", "status", "created_at"],
    )
    op.create_index(
        "ix_growth_approval_acct_action",
        "growth_approval_proposals",
        ["meli_account_id", "action_type", "status"],
    )
    op.create_index("ix_growth_approval_proposals_expires_at", "growth_approval_proposals", ["expires_at"])

    op.create_table(
        "growth_approval_decisions",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("proposal_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("action_type", sa.String(48), nullable=False),
        sa.Column("bound_data_version_hash", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("actor_user_id", GUID(), nullable=True),
        sa.Column("actor_email", sa.String(255), nullable=False),
        sa.Column("actor_role", sa.String(50), nullable=False),
        sa.Column("before_snapshot", JSON_COMPAT, nullable=False),
        sa.Column("after_snapshot", JSON_COMPAT, nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposal_id"], ["growth_approval_proposals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_approval_dec_proposal", "growth_approval_decisions", ["proposal_id", "decided_at"]
    )

    op.create_table(
        "growth_approval_execution_logs",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("proposal_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("action_type", sa.String(48), nullable=False),
        sa.Column("operation_kind", sa.String(24), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("bound_data_version_hash", sa.String(64), nullable=False),
        sa.Column("actor_user_id", GUID(), nullable=True),
        sa.Column("actor_email", sa.String(255), nullable=False),
        sa.Column("target_endpoint", sa.String(255), nullable=False),
        sa.Column("request_method", sa.String(16), nullable=False),
        sa.Column("request_payload", JSON_COMPAT, nullable=False),
        sa.Column("meli_http_status", sa.Integer(), nullable=True),
        sa.Column("meli_response_payload", JSON_COMPAT, nullable=True),
        sa.Column("verification_passed", sa.Boolean(), nullable=True),
        sa.Column("verified_snapshot", JSON_COMPAT, nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposal_id"], ["growth_approval_proposals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_approval_exec_proposal",
        "growth_approval_execution_logs",
        ["proposal_id", "executed_at"],
    )
    op.create_index(
        "ix_growth_approval_exec_idem", "growth_approval_execution_logs", ["idempotency_key"]
    )

    op.create_table(
        "growth_approval_action_policies",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("action_type", sa.String(48), nullable=False),
        sa.Column("allowed_approve_roles", JSON_COMPAT, nullable=False),
        sa.Column("allowed_execute_roles", JSON_COMPAT, nullable=False),
        sa.Column("max_financial_impact_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("requires_dual_control", sa.Boolean(), nullable=False),
        sa.Column("default_ttl_hours", sa.Integer(), nullable=False),
        sa.Column("auto_recover_on_mismatch", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id", "action_type", name="uq_growth_approval_policy_comp_action"
        ),
    )


def downgrade() -> None:
    op.drop_table("growth_approval_action_policies")
    op.drop_table("growth_approval_execution_logs")
    op.drop_table("growth_approval_decisions")
    op.drop_table("growth_approval_proposals")
