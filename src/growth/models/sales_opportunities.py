"""Modelos ORM para el módulo SALES OPPORTUNITIES (MELI GROWTH AI)."""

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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, GUID, TimestampMixin

JSON_COMPAT = JSON().with_variant(JSONB, "postgresql")


class _OpportunitiesUUIDPKMixin:
    """Clave primaria UUID portátil para PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthSalesOpportunityRun(_OpportunitiesUUIDPKMixin, Base, TimestampMixin):
    """Corrida de detección ejecutiva de oportunidades de venta por cuenta."""

    __tablename__ = "growth_sales_opportunity_runs"
    __table_args__ = (
        Index("ix_growth_so_runs_acct_started", "meli_account_id", "started_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    listings_scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opportunities_detected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    high_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    medium_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    low_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    investigation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_by_signal: Mapped[dict[str, int]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GrowthSalesOpportunity(_OpportunitiesUUIDPKMixin, Base, TimestampMixin):
    """Oportunidad comercial detectada con evidencia, causalidad, riesgo y ranking."""

    __tablename__ = "growth_sales_opportunities"
    __table_args__ = (
        Index("ix_growth_so_company_latest_rank", "company_id", "is_latest", "priority_score"),
        Index("ix_growth_so_acct_item_type", "meli_account_id", "meli_item_id", "opportunity_type"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_sales_opportunity_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    product_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    listing_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_meli_listings.id", ondelete="SET NULL"), nullable=True
    )
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    # Identificación exigida: Producto, SKU, Publicación
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    seller_sku: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Clasificación y señales (1..10)
    opportunity_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    all_detected_signals: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    classification: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True
    )  # oportunidad_alta, oportunidad_media, oportunidad_baja, requiere_investigacion

    # Contenido analítico obligatorio
    detected_problem: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    causality_note: Mapped[str] = mapped_column(Text, nullable=False)
    recommendation: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_impact_mxn: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    estimated_impact_detail: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)  # low, medium, high
    risk_detail: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_level: Mapped[str] = mapped_column(String(16), nullable=False)  # high, medium, low
    confidence_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    proposed_action: Mapped[str] = mapped_column(Text, nullable=False)
    priority_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)

    # Seguimiento operativo (nunca ejecuta cambios automáticos)
    action_status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")  # open, reviewed, dismissed
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
