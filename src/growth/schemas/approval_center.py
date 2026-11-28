"""Esquemas Pydantic del módulo APPROVAL CENTER (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

APPROVAL_ACTION_TYPES = Literal[
    "price_update",
    "listing_update",
    "photos_update",
    "promotion_activate",
    "promotion_deactivate",
    "ad_campaign_update",
    "ad_budget_update",
    "inventory_operation",
    "purchase_recommendation",
    "meli_account_action",
]

APPROVAL_RISK_LEVELS = Literal["low", "medium", "high", "critical"]


class CreateApprovalProposalRequest(BaseModel):
    meli_account_id: UUID
    source_module: str = Field(default="manual", max_length=48)
    source_reference_id: UUID | None = None
    action_type: APPROVAL_ACTION_TYPES
    target_resource_type: str = Field(default="meli_item", max_length=48)
    target_resource_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=3, max_length=255)
    summary: str = Field(default="", max_length=2000)
    before_state: dict[str, Any] = Field(default_factory=dict)
    after_state: dict[str, Any] = Field(default_factory=dict)
    estimated_financial_impact_mxn: Decimal | None = None
    estimated_impact_detail: dict[str, Any] = Field(default_factory=dict)
    risk_level: APPROVAL_RISK_LEVELS = "medium"
    risk_reason: str = Field(default="", max_length=1000)
    expires_in_hours: int | None = Field(default=None, ge=1, le=720)
    expires_at: datetime | None = None


class ImportFromGrowthRequest(BaseModel):
    source_module: Literal[
        "pricing_engine", "listing_optimizer", "advertising_analytics", "ai_agent"
    ]
    source_reference_id: UUID
    meli_account_id: UUID | None = None
    expires_in_hours: int = Field(default=48, ge=1, le=720)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approve", "reject", "modify"]
    reason: str | None = Field(default=None, max_length=1000)
    modified_after_state: dict[str, Any] | None = None


class ApprovalExecuteRequest(BaseModel):
    confirm_execution: bool = True
    expected_data_version_hash: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=500)


class ApprovalRecoverRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class ApprovalPolicyUpsertRequest(BaseModel):
    allowed_approve_roles: list[str] = Field(default_factory=lambda: ["company_admin", "director"])
    allowed_execute_roles: list[str] = Field(default_factory=lambda: ["company_admin", "director"])
    max_financial_impact_mxn: Decimal | None = None
    requires_dual_control: bool = False
    default_ttl_hours: int = Field(default=48, ge=1, le=720)
    auto_recover_on_mismatch: bool = True


class ApprovalProposalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    meli_account_id: UUID
    source_module: str
    source_reference_id: UUID | None = None
    action_type: str
    target_resource_type: str
    target_resource_id: str
    title: str
    summary: str
    before_state: dict[str, Any]
    after_state: dict[str, Any]
    modified_after_state: dict[str, Any] | None = None
    before_after_diff: list[dict[str, Any]]
    estimated_financial_impact_mxn: Decimal | None = None
    estimated_impact_detail: dict[str, Any]
    risk_level: str
    risk_reason: str
    data_version_hash: str
    expires_at: datetime
    status: str
    proposed_by_user_id: UUID | None = None
    proposed_by_email: str | None = None
    authorized_by_user_id: UUID | None = None
    authorized_by_email: str | None = None
    authorized_at: datetime | None = None
    backend_authorization_id: UUID | None = None
    executed_by_user_id: UUID | None = None
    executed_at: datetime | None = None
    execution_idempotency_key: str | None = None
    verification_status: str
    verified_state_after: dict[str, Any] | None = None
    rollback_payload: dict[str, Any] | None = None
    recovered_by_user_id: UUID | None = None
    recovered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ApprovalDecisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    proposal_id: UUID
    meli_account_id: UUID
    action_type: str
    bound_data_version_hash: str
    decision: str
    actor_user_id: UUID | None = None
    actor_email: str
    actor_role: str
    before_snapshot: dict[str, Any]
    after_snapshot: dict[str, Any]
    reason: str | None = None
    decided_at: datetime


class ApprovalExecutionLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    proposal_id: UUID
    meli_account_id: UUID
    action_type: str
    operation_kind: str
    idempotency_key: str
    bound_data_version_hash: str
    actor_user_id: UUID | None = None
    actor_email: str
    target_endpoint: str
    request_method: str
    request_payload: dict[str, Any]
    meli_http_status: int | None = None
    meli_response_payload: dict[str, Any] | None = None
    verification_passed: bool | None = None
    verified_snapshot: dict[str, Any] | None = None
    status: str
    error_message: str | None = None
    executed_at: datetime


class ApprovalPolicyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    action_type: str
    allowed_approve_roles: list[str]
    allowed_execute_roles: list[str]
    max_financial_impact_mxn: Decimal | None = None
    requires_dual_control: bool
    default_ttl_hours: int
    auto_recover_on_mismatch: bool
    updated_at: datetime
