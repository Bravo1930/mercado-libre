"""Modelos ORM para el módulo de Inteligencia Competitiva (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, GUID, TimestampMixin

JSON_COMPAT = JSON().with_variant(JSONB, "postgresql")


class _CompetitiveUUIDPKMixin:
    """Clave primaria UUID portátil para PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthCompetitiveAnalysisRun(_CompetitiveUUIDPKMixin, Base, TimestampMixin):
    """Registro de ejecución de análisis competitivo por cuenta."""

    __tablename__ = "growth_competitive_analysis_runs"
    __table_args__ = (
        Index("ix_growth_comp_runs_acct_started", "meli_account_id", "started_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trigger_source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    listings_analyzed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opportunities_detected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    growth_candidates_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_opportunity_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    summary_metrics: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class GrowthCompetitiveAnalysis(_CompetitiveUUIDPKMixin, Base, TimestampMixin):
    """Snapshot histórico verificable de análisis competitivo y rentabilidad por publicación."""

    __tablename__ = "growth_competitive_analyses"
    __table_args__ = (
        Index("ix_growth_comp_latest_company", "company_id", "is_latest", "opportunity_score"),
        Index("ix_growth_comp_acct_item_hist", "meli_account_id", "meli_item_id", "analyzed_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_competitive_analysis_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    listing_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_meli_listings.id", ondelete="SET NULL"), nullable=True
    )

    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    # Datos de la publicación propia
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    domain_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    catalog_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    catalog_listing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    listing_type_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    logistic_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    free_shipping: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    currency_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MXN")

    # Economía unitaria determinista (sin asumir costos inexistentes)
    my_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    cost_source: Mapped[str] = mapped_column(String(64), nullable=False, default="unavailable")

    commission_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    commission_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), nullable=True)
    fixed_fee_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    commission_source: Mapped[str] = mapped_column(String(64), nullable=False, default="unavailable")

    shipping_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    shipping_source: Mapped[str] = mapped_column(String(64), nullable=False, default="unavailable")

    packaging_handling_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    tax_retention_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    net_margin_mxn: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    net_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    break_even_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    recommended_floor_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    profitable_at_current_price: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    profitable_to_match_min_comp: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # Competencia observable legalmente
    comparable_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    comp_min_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    comp_median_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    comp_avg_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    comp_max_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    price_diff_vs_min_mxn: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    price_diff_vs_min_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    price_diff_vs_median_mxn: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    price_diff_vs_median_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    price_position: Mapped[str] = mapped_column(String(32), nullable=False, default="no_comparables")

    # Atributos relevantes, catálogo y tendencias
    relevant_attributes: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    catalog_opportunity: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    catalog_opportunity_detail: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    trends_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    trends_data: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)

    # Demanda basada exclusivamente en evidencia propia / autorizada
    own_orders_30d: Mapped[int | None] = mapped_column(Integer, nullable=True)
    own_units_sold_30d: Mapped[int | None] = mapped_column(Integer, nullable=True)
    own_visits_30d: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_conversion_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    demand_evidence_level: Mapped[str] = mapped_column(String(32), nullable=False, default="no_evidence")

    # Disponibilidad de información, confianza y scoring 0..100
    data_availability: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    confidence_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confidence_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    opportunity_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    classification: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    growth_potential: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    growth_reasons: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    recommendations: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthComparableProduct(_CompetitiveUUIDPKMixin, Base, TimestampMixin):
    """Producto comparable observable legalmente durante un análisis competitivo."""

    __tablename__ = "growth_comparable_products"
    __table_args__ = (
        Index("ix_growth_comparables_analysis", "analysis_id", "price"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("growth_competitive_analyses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False)
    comparable_item_id: Mapped[str] = mapped_column(String(64), nullable=False)
    catalog_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    seller_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    original_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MXN")
    listing_type_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    logistic_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    free_shipping: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    catalog_listing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    condition: Mapped[str | None] = mapped_column(String(32), nullable=True)
    permalink: Mapped[str | None] = mapped_column(String(512), nullable=True)
    similarity_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    match_basis: Mapped[str] = mapped_column(String(64), nullable=False)
    key_attributes: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
