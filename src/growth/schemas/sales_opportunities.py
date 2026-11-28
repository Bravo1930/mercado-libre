"""Esquemas Pydantic para SALES OPPORTUNITIES (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ScanOpportunitiesRequest(BaseModel):
    item_ids: list[str] | None = None
    max_listings: int = Field(default=100, ge=1, le=500)


class OpportunityStatusUpdateRequest(BaseModel):
    action_status: Literal["open", "reviewed", "dismissed"]


class SalesOpportunityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    meli_account_id: UUID
    product_id: UUID | None = None
    listing_id: UUID | None = None
    product_name: str
    seller_sku: str | None = None
    meli_item_id: str
    opportunity_type: str
    all_detected_signals: list[str]
    classification: str
    detected_problem: str
    evidence: dict[str, Any]
    causality_note: str
    recommendation: str
    estimated_impact_mxn: Decimal | None = None
    estimated_impact_detail: str
    risk_level: str
    risk_detail: str
    confidence_level: str
    confidence_score: int
    proposed_action: str
    priority_score: int
    action_status: str
    detected_at: datetime


class Top20RankedItemOut(BaseModel):
    rank: int
    opportunity: SalesOpportunityOut


class ExecutivePanelOut(BaseModel):
    total_opportunities: int
    high_opportunities: int
    medium_opportunities: int
    low_opportunities: int
    requires_investigation: int
    total_verified_estimated_impact_mxn: Decimal
    avg_confidence_score: float
    by_signal_type: dict[str, int]
    by_risk_level: dict[str, int]
    missing_data_summary: list[dict[str, Any]]
    top_20_ranking: list[Top20RankedItemOut]
