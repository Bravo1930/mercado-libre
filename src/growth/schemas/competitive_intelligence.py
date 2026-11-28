"""Esquemas Pydantic para Inteligencia Competitiva (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AnalyzeAccountRequest(BaseModel):
    item_ids: list[str] | None = Field(default=None, description="IDs específicos MLM a analizar")
    max_listings: int = Field(default=25, ge=1, le=200)
    lookback_days: int = Field(default=30, ge=7, le=90)


class ComparableProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    comparable_item_id: str
    catalog_product_id: str | None = None
    seller_id: int | None = None
    title: str
    price: Decimal
    original_price: Decimal | None = None
    currency_id: str
    listing_type_id: str | None = None
    logistic_type: str | None = None
    free_shipping: bool
    catalog_listing: bool
    condition: str | None = None
    permalink: str | None = None
    similarity_score: Decimal
    match_basis: str
    key_attributes: dict[str, Any] | None = None


class CompetitiveAnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meli_account_id: UUID
    run_id: UUID | None = None
    meli_item_id: str
    is_latest: bool
    title: str
    category_id: str | None = None
    domain_id: str | None = None
    catalog_product_id: str | None = None
    catalog_listing: bool
    listing_type_id: str | None = None
    logistic_type: str | None = None
    free_shipping: bool
    status: str
    currency_id: str

    my_price: Decimal
    unit_cost: Decimal | None = None
    cost_source: str
    commission_amount: Decimal | None = None
    commission_pct: Decimal | None = None
    fixed_fee_amount: Decimal | None = None
    commission_source: str
    shipping_cost: Decimal | None = None
    shipping_source: str
    packaging_handling_cost: Decimal | None = None
    tax_retention_amount: Decimal | None = None
    net_margin_mxn: Decimal | None = None
    net_margin_pct: Decimal | None = None
    break_even_price: Decimal | None = None
    recommended_floor_price: Decimal | None = None
    profitable_at_current_price: bool | None = None
    profitable_to_match_min_comp: bool | None = None

    comparable_count: int
    comp_min_price: Decimal | None = None
    comp_median_price: Decimal | None = None
    comp_avg_price: Decimal | None = None
    comp_max_price: Decimal | None = None
    price_diff_vs_min_mxn: Decimal | None = None
    price_diff_vs_min_pct: Decimal | None = None
    price_diff_vs_median_mxn: Decimal | None = None
    price_diff_vs_median_pct: Decimal | None = None
    price_position: str

    relevant_attributes: dict[str, Any] | None = None
    catalog_opportunity: bool
    catalog_opportunity_detail: dict[str, Any] | None = None
    trends_available: bool
    trends_data: dict[str, Any] | None = None

    own_orders_30d: int | None = None
    own_units_sold_30d: int | None = None
    own_visits_30d: int | None = None
    estimated_conversion_pct: Decimal | None = None
    demand_evidence_level: str

    data_availability: dict[str, Any]
    confidence_score: int
    confidence_level: str
    opportunity_score: int
    score_breakdown: dict[str, Any]
    classification: str
    growth_potential: bool
    growth_reasons: list[str]
    recommendations: list[dict[str, Any]]
    analyzed_at: datetime


class CompetitiveAnalysisDetailOut(CompetitiveAnalysisOut):
    comparables: list[ComparableProductOut] = Field(default_factory=list)


class CompetitiveAnalysisRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meli_account_id: UUID
    trigger_source: str
    status: str
    listings_analyzed: int
    opportunities_detected: int
    growth_candidates_count: int
    avg_opportunity_score: Decimal | None = None
    summary_metrics: dict[str, Any] | None = None
    started_at: datetime
    completed_at: datetime | None = None
    error_message: str | None = None


class CompetitiveReportOut(BaseModel):
    total_listings_analyzed: int
    avg_opportunity_score: float
    avg_confidence_score: float
    high_opportunity_count: int
    growth_candidates_count: int
    catalog_opportunities_count: int
    margin_at_risk_count: int
    uncompetitive_unprofitable_count: int
    insufficient_data_count: int
    by_classification: dict[str, int]
    by_confidence_level: dict[str, int]
    top_missing_data_reasons: list[dict[str, Any]]
    items: list[CompetitiveAnalysisOut]
