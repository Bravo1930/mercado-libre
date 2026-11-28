"""Modelos ORM para el módulo APPROVAL CENTER (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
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


class _ApprovalUUIDPKMixin:
    """Clave primaria UUID portátil para PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthApprovalProposal(_ApprovalUUIDPKMixin, Base, TimestampMixin):
    """Propuesta comercial centralizada sujeta a autorización humana y validación pre/post ejecución."""

    __tablename__ = "growth_approval_proposals"
    __table_args__ = (
        Index("ix_growth_approval_comp_status", "company_id", "status", "created_at"),
        Index("ix_growth_approval_acct_action", "meli_account_id", "action_type", "status"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_module: Mapped[str] = mapped_column(String(48), nullable=False, default="ai_agent")
    source_reference_id: Mapped[UUID | None] = mapped_column(GUID(), nullable=True)

    # 10 acciones oficiales:
    # price_update | listing_update | photos_update | promotion_activate | promotion_deactivate |
    # ad_campaign_update | ad_budget_update | inventory_operation | purchase_recommendation | meli_account_action
    action_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    target_resource_type: Mapped[str] = mapped_column(String(48), nullable=False, default="meli_item")
    target_resource_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")

    before_state: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    after_state: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    modified_after_state: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    before_after_diff: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_COMPAT, nullable=False, default=list
    )

    estimated_financial_impact_mxn: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    estimated_impact_detail: Mapped[dict[str, Any]] = mapped_column(
        JSON_COMPAT, nullable=False, default=dict
    )
    risk_level: Mapped[str] = mapped_column(String(24), nullable=False, default="medium")
    risk_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Vinculación estricta a acción, cuenta y versión de los datos
    data_version_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)

    # pending | approved | rejected | expired | executing | executed | execution_failed | recovered | recovery_failed
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)

    proposed_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    proposed_by_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    authorized_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    authorized_by_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    backend_authorization_id: Mapped[UUID | None] = mapped_column(GUID(), nullable=True)

    executed_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    execution_idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True
    )

    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    verified_state_after: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    rollback_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    recovered_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GrowthApprovalDecision(_ApprovalUUIDPKMixin, Base, TimestampMixin):
    """Historial inmutable de decisiones humanas ligadas a cuenta, acción y versión de datos."""

    __tablename__ = "growth_approval_decisions"
    __table_args__ = (
        Index("ix_growth_approval_dec_proposal", "proposal_id", "decided_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    proposal_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("growth_approval_proposals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    bound_data_version_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    # create | modify | approve | reject | expire | recover
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_email: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(50), nullable=False)
    before_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    after_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthApprovalExecutionLog(_ApprovalUUIDPKMixin, Base, TimestampMixin):
    """Bitácora de ejecuciones, respuestas de Mercado Libre, verificaciones post-ejecución y recuperaciones."""

    __tablename__ = "growth_approval_execution_logs"
    __table_args__ = (
        Index("ix_growth_approval_exec_proposal", "proposal_id", "executed_at"),
        Index("ix_growth_approval_exec_idem", "idempotency_key"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    proposal_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("growth_approval_proposals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    # execute | verify | recover
    operation_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="execute")
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    bound_data_version_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    actor_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_email: Mapped[str] = mapped_column(String(255), nullable=False)

    target_endpoint: Mapped[str] = mapped_column(String(255), nullable=False)
    request_method: Mapped[str] = mapped_column(String(16), nullable=False)
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)

    meli_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    meli_response_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)

    verification_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    verified_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)

    # succeeded | failed | mismatch | blocked | recovered
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthApprovalActionPolicy(_ApprovalUUIDPKMixin, Base, TimestampMixin):
    """Política multiusuario configurable por tipo de acción comercial para SaaS."""

    __tablename__ = "growth_approval_action_policies"
    __table_args__ = (
        UniqueConstraint("company_id", "action_type", name="uq_growth_approval_policy_comp_action"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    allowed_approve_roles: Mapped[list[str]] = mapped_column(
        JSON_COMPAT, nullable=False, default=lambda: ["company_admin", "director"]
    )
    allowed_execute_roles: Mapped[list[str]] = mapped_column(
        JSON_COMPAT, nullable=False, default=lambda: ["company_admin", "director"]
    )
    max_financial_impact_mxn: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    requires_dual_control: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    default_ttl_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=48)
    auto_recover_on_mismatch: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
