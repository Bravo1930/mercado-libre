"""Modelos ORM para el módulo PRICING ENGINE de MELI GROWTH AI."""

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


class _PricingUUIDPKMixin:
    """Clave primaria UUID portátil para PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthPricingRule(_PricingUUIDPKMixin, Base, TimestampMixin):
    """Reglas y límites de control por SKU/publicación para proteger rentabilidad."""

    __tablename__ = "growth_pricing_rules"
    __table_args__ = (
        UniqueConstraint("meli_account_id", "meli_item_id", name="uq_growth_pricing_rule_acct_item"),
        Index("ix_growth_pricing_rules_company_sku", "company_id", "seller_sku"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    seller_sku: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Controles obligatorios
    min_margin_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("10.00"))
    target_margin_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("20.00"))
    max_price_variation_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("15.00"))
    max_discount_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("20.00"))
    min_change_threshold_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("1.50"))
    cooldown_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)

    # Ajustes opcionales declarados por el usuario (nunca inventados)
    override_unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    additional_unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    applicable_tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    allow_loss_override: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class GrowthPricingProposal(_PricingUUIDPKMixin, Base, TimestampMixin):
    """Propuesta determinista de precio, escenarios y flujo de autorización humana."""

    __tablename__ = "growth_pricing_proposals"
    __table_args__ = (
        Index("ix_growth_pricing_prop_company_latest", "company_id", "is_latest", "approval_status"),
        Index("ix_growth_pricing_prop_acct_item", "meli_account_id", "meli_item_id", "evaluated_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    listing_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_meli_listings.id", ondelete="SET NULL"), nullable=True
    )
    rule_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_pricing_rules.id", ondelete="SET NULL"), nullable=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    seller_sku: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    currency_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MXN")
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    # Estado actual y variables reales de entrada
    current_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    effective_price_after_discount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    active_discount_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("0.00"))
    active_promotion_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    acquisition_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    acquisition_cost_source: Mapped[str] = mapped_column(String(64), nullable=False, default="unavailable")
    additional_costs: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    commission_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    commission_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), nullable=True)
    fixed_fee_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    commission_source: Mapped[str] = mapped_column(String(64), nullable=False, default="unavailable")
    logistic_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    logistic_source: Mapped[str] = mapped_column(String(64), nullable=False, default="unavailable")
    applicable_tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), nullable=False, default=Decimal("0.0000"))
    applicable_tax_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    total_unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    # Inventario, rotación y competencia observable
    available_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    units_sold_30d: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_rotation_units: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    days_of_inventory: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    comp_min_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    comp_median_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    comparable_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Resultados deterministas de rentabilidad y precios calculados
    current_net_profit: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    current_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    min_profitable_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    recommended_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    recommended_net_profit: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    recommended_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    price_variation_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)

    # Diagnóstico y controles
    is_uncompetitive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    insufficient_margin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    controls_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    control_checks: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    scenarios: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    missing_data_notices: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    recommendation_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Flujo de preparación, autorización y ejecución explícita
    approval_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="recommended", index=True
    )  # recommended, pending_authorization, authorized, rejected, applied, blocked_loss_risk, skipped_cooldown, execution_failed
    prepared_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    authorized_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    execution_result: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthPriceHistory(_PricingUUIDPKMixin, Base, TimestampMixin):
    """Historial inmutable de precios, márgenes y autorizaciones por publicación."""

    __tablename__ = "growth_price_history"
    __table_args__ = (
        Index("ix_growth_price_hist_acct_item_rec", "meli_account_id", "meli_item_id", "recorded_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    proposal_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_pricing_proposals.id", ondelete="SET NULL"), nullable=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    new_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    net_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    actor_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
