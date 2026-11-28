"""Esquemas Pydantic para LISTING OPTIMIZER (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AnalyzeListingsRequest(BaseModel):
    item_ids: list[str] | None = Field(default=None, description="IDs específicos MLM a optimizar en modo lectura")
    max_listings: int = Field(default=10, ge=1, le=50)


class OptimizationDecisionRequest(BaseModel):
    action: Literal["approve", "edit_and_approve", "reject"]
    edited_title: str | None = Field(default=None, max_length=255)
    edited_description: str | None = None
    edited_pictures_order: list[str] | None = None
    notes: str | None = Field(default=None, max_length=2000)


class OptimizationAuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_type: str
    actor_user_id: UUID | None = None
    previous_status: str | None = None
    new_status: str
    changes_diff: dict[str, Any] | None = None
    notes: str | None = None
    created_at: datetime


class ListingOptimizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    meli_account_id: UUID
    meli_item_id: str
    version_number: int
    is_latest: bool

    original_title: str
    original_description: str
    original_pictures: list[dict[str, Any]]
    original_attributes: list[dict[str, Any]]
    original_category_id: str | None = None
    original_domain_id: str | None = None
    original_catalog_product_id: str | None = None
    original_catalog_listing: bool
    original_status: str
    original_sub_status: list[str]

    title_audit: dict[str, Any]
    description_audit: dict[str, Any]
    pictures_audit: dict[str, Any]
    attributes_audit: dict[str, Any]
    incomplete_info_flags: list[str]
    keyword_opportunities: list[str]
    catalog_compatibility: dict[str, Any]
    publication_errors: list[dict[str, Any]]
    meli_health_available: bool
    meli_official_recommendations: dict[str, Any] | None = None

    overall_quality_score: int
    quality_classification: str

    ai_provider_used: str
    ai_model_name: str
    ai_semantic_analysis: dict[str, Any]
    proposed_primary_title: str
    proposed_alternative_titles: list[dict[str, Any]]
    proposed_description: str
    proposed_pictures_order: dict[str, Any]
    proposed_attribute_actions: list[dict[str, Any]]
    policy_validation: dict[str, Any]

    approval_status: str
    human_modified_title: str | None = None
    human_modified_description: str | None = None
    human_modified_pictures_order: list[str] | None = None
    decision_notes: str | None = None
    decided_by_user_id: UUID | None = None
    decided_at: datetime | None = None
    publication_applied: bool
    analyzed_at: datetime


class ListingOptimizationDetailOut(ListingOptimizationOut):
    audit_logs: list[OptimizationAuditLogOut] = Field(default_factory=list)
