"""Esquemas Pydantic para PRICING ENGINE (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PricingRuleUpsertRequest(BaseModel):
    seller_sku: str | None = Field(default=None, max_length=128)
    min_margin_pct: Decimal = Field(default=Decimal("10.00"), ge=Decimal("0.00"), le=Decimal("90.00"))
    target_margin_pct: Decimal = Field(default=Decimal("20.00"), ge=Decimal("0.00"), le=Decimal("95.00"))
    max_price_variation_pct: Decimal = Field(default=Decimal("15.00"), ge=Decimal("0.50"), le=Decimal("80.00"))
    max_discount_pct: Decimal = Field(default=Decimal("20.00"), ge=Decimal("0.00"), le=Decimal("70.00"))
    min_change_threshold_pct: Decimal = Field(default=Decimal("1.50"), ge=Decimal("0.10"), le=Decimal("50.00"))
    cooldown_hours: int = Field(default=24, ge=0, le=720)
    override_unit_cost: Decimal | None = Field(default=None, gt=Decimal("0.00"))
    additional_unit_cost: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    applicable_tax_rate: Decimal | None = Field(default=None, ge=Decimal("0.0000"), le=Decimal("0.5000"))
    allow_loss_override: bool = False


class PricingRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    meli_account_id: UUID
    meli_item_id: str
    seller_sku: str | None = None
    min_margin_pct: Decimal
    target_margin_pct: Decimal
    max_price_variation_pct: Decimal
    max_discount_pct: Decimal
    min_change_threshold_pct: Decimal
    cooldown_hours: int
    override_unit_cost: Decimal | None = None
    additional_unit_cost: Decimal
    applicable_tax_rate: Decimal | None = None
    allow_loss_override: bool
    is_active: bool


class EvaluatePricingRequest(BaseModel):
    item_ids: list[str] | None = None
    max_listings: int = Field(default=25, ge=1, le=200)


class SimulatePriceRequest(BaseModel):
    candidate_price: Decimal = Field(..., gt=Decimal("0.00"))
    discount_pct: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), le=Decimal("90.00"))


class PrepareChangeRequest(BaseModel):
    prepared_price: Decimal | None = Field(default=None, gt=Decimal("0.00"))
    discount_pct: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), le=Decimal("90.00"))
    notes: str | None = Field(default=None, max_length=1000)


class AuthorizeProposalRequest(BaseModel):
    action: Literal["authorize", "reject"]
    notes: str | None = Field(default=None, max_length=1000)


class ExecuteProposalRequest(BaseModel):
    confirm_send_to_meli: bool = Field(
        default=False,
        description="Debe ser explícitamente True después de la autorización del usuario.",
    )
    notes: str | None = Field(default=None, max_length=1000)


class PricingProposalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    meli_account_id: UUID
    meli_item_id: str
    seller_sku: str | None = None
    title: str
    currency_id: str
    is_latest: bool

    current_price: Decimal
    effective_price_after_discount: Decimal
    active_discount_pct: Decimal
    active_promotion_id: str | None = None

    acquisition_cost: Decimal | None = None
    acquisition_cost_source: str
    additional_costs: Decimal
    commission_amount: Decimal | None = None
    commission_pct: Decimal | None = None
    fixed_fee_amount: Decimal
    commission_source: str
    logistic_cost: Decimal | None = None
    logistic_source: str
    applicable_tax_rate: Decimal
    applicable_tax_amount: Decimal | None = None
    total_unit_cost: Decimal | None = None

    available_quantity: int
    units_sold_30d: int | None = None
    daily_rotation_units: Decimal | None = None
    days_of_inventory: Decimal | None = None
    comp_min_price: Decimal | None = None
    comp_median_price: Decimal | None = None
    comparable_count: int

    current_net_profit: Decimal | None = None
    current_margin_pct: Decimal | None = None
    min_profitable_price: Decimal | None = None
    target_price: Decimal | None = None
    recommended_price: Decimal | None = None
    recommended_net_profit: Decimal | None = None
    recommended_margin_pct: Decimal | None = None
    price_variation_pct: Decimal | None = None

    is_uncompetitive: bool
    insufficient_margin: bool
    controls_passed: bool
    control_checks: dict[str, Any]
    scenarios: list[dict[str, Any]]
    missing_data_notices: list[str]
    recommendation_reason: str

    approval_status: str
    prepared_price: Decimal | None = None
    authorized_by_user_id: UUID | None = None
    authorized_at: datetime | None = None
    executed_at: datetime | None = None
    execution_result: dict[str, Any] | None = None
    decision_notes: str | None = None
    evaluated_at: datetime


class PriceHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meli_item_id: str
    event_type: str
    previous_price: Decimal | None = None
    new_price: Decimal
    net_margin_pct: Decimal | None = None
    actor_user_id: UUID | None = None
    notes: str | None = None
    recorded_at: datetime
