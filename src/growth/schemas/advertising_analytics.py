"""Esquemas Pydantic para ADVERTISING ANALYTICS (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AdsGuardrailUpsertRequest(BaseModel):
    max_daily_budget_mxn: Decimal = Field(default=Decimal("3000.00"), gt=Decimal("0.00"))
    max_monthly_budget_mxn: Decimal = Field(default=Decimal("90000.00"), gt=Decimal("0.00"))
    max_campaign_budget_mxn: Decimal = Field(default=Decimal("1500.00"), gt=Decimal("0.00"))
    max_target_acos_pct: Decimal = Field(default=Decimal("25.00"), gt=Decimal("0.00"), le=Decimal("100.00"))
    min_acceptable_roas: Decimal = Field(default=Decimal("4.00"), gt=Decimal("0.00"))


class AdsGuardrailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    meli_account_id: UUID
    max_daily_budget_mxn: Decimal
    max_monthly_budget_mxn: Decimal
    max_campaign_budget_mxn: Decimal
    max_target_acos_pct: Decimal
    min_acceptable_roas: Decimal
    auto_apply_blocked: bool


class AnalyzeAdsRequest(BaseModel):
    days: int = Field(default=30, ge=1, le=90)


class SimulateAdsInvestmentRequest(BaseModel):
    daily_budget_mxn: Decimal = Field(..., gt=Decimal("0.00"))
    days: int = Field(default=30, ge=1, le=90)
    campaign_id: int | None = None


class AdsRecommendationDecisionRequest(BaseModel):
    action: Literal["approve", "modify_and_approve", "reject"]
    approved_budget: Decimal | None = Field(default=None, gt=Decimal("0.00"))
    notes: str | None = Field(default=None, max_length=1000)


class AdsCampaignAnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meli_account_id: UUID
    advertiser_id: int
    campaign_id: int
    campaign_name: str | None = None
    status: str
    budget: Decimal | None = None
    currency_id: str
    date_from: date
    date_to: date
    ad_spend: Decimal
    attributed_units: int | None = None
    direct_revenue: Decimal | None = None
    indirect_revenue: Decimal | None = None
    attributed_revenue: Decimal | None = None
    total_account_revenue_period: Decimal | None = None
    attributed_share_of_total_pct: Decimal | None = None
    roas: Decimal | None = None
    acos_pct: Decimal | None = None
    cpc: Decimal | None = None
    impressions: int | None = None
    clicks: int | None = None
    ctr_pct: Decimal | None = None
    avg_product_margin_pct: Decimal | None = None
    estimated_net_profit_after_ads_mxn: Decimal | None = None
    performance_status: str
    period_comparison: dict[str, Any] | None = None
    missing_data_notices: list[str]
    analyzed_at: datetime


class AdsProductPerformanceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    advertiser_id: int
    campaign_id: int | None = None
    meli_item_id: str
    title: str | None = None
    ad_status: str | None = None
    ad_spend: Decimal
    attributed_units: int | None = None
    attributed_revenue: Decimal | None = None
    roas: Decimal | None = None
    acos_pct: Decimal | None = None
    cpc: Decimal | None = None
    impressions: int | None = None
    clicks: int | None = None
    pre_ads_margin_pct: Decimal | None = None
    break_even_acos_pct: Decimal | None = None
    estimated_net_profit_after_ads: Decimal | None = None
    efficiency_tag: str
    analyzed_at: datetime


class AdsRecommendationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meli_account_id: UUID
    advertiser_id: int | None = None
    campaign_id: int | None = None
    meli_item_id: str | None = None
    recommendation_type: str
    title: str
    rationale: str
    evidence: dict[str, Any]
    current_budget: Decimal | None = None
    recommended_budget: Decimal | None = None
    budget_delta_mxn: Decimal | None = None
    within_investment_limits: bool
    limit_check_detail: str
    expected_impact_detail: str
    approval_status: str
    human_approved_budget: Decimal | None = None
    decision_notes: str | None = None
    decided_by_user_id: UUID | None = None
    decided_at: datetime | None = None
    applied_to_meli: bool
    created_at: datetime
