"""Modelos ORM para el módulo ADVERTISING ANALYTICS (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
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


class _AdsUUIDPKMixin:
    """Clave primaria UUID portátil para PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthAdsBudgetGuardrail(_AdsUUIDPKMixin, Base, TimestampMixin):
    """Límites máximos de inversión y metas de rentabilidad publicitaria por cuenta."""

    __tablename__ = "growth_ads_budget_guardrails"

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    max_daily_budget_mxn: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("3000.00"))
    max_monthly_budget_mxn: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("90000.00"))
    max_campaign_budget_mxn: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("1500.00"))
    max_target_acos_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("25.00"))
    min_acceptable_roas: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False, default=Decimal("4.00"))
    auto_apply_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class GrowthAdsCampaignAnalysis(_AdsUUIDPKMixin, Base, TimestampMixin):
    """Análisis verificable de campañas Product Ads diferenciando ventas atribuidas vs totales."""

    __tablename__ = "growth_ads_campaign_analyses"
    __table_args__ = (
        Index("ix_growth_ads_camp_company_latest", "company_id", "is_latest", "performance_status"),
        Index("ix_growth_ads_camp_acct_cid", "meli_account_id", "campaign_id", "date_from"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    advertiser_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    campaign_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    campaign_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    budget: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MXN")
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    # Indicadores de inversión y atribución oficial
    ad_spend: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    attributed_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    direct_revenue: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    indirect_revenue: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    attributed_revenue: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    # Diferenciación estricta respecto a ventas totales de la cuenta en el mismo periodo
    total_account_revenue_period: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    attributed_share_of_total_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)

    roas: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    acos_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    cpc: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    impressions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ctr_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)

    # Rentabilidad estimada tras inversión publicitaria (solo si hay costos/márgenes reales)
    avg_product_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    estimated_net_profit_after_ads_mxn: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    performance_status: Mapped[str] = mapped_column(String(32), nullable=False, default="insufficient_attribution")
    period_comparison: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    missing_data_notices: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthAdsProductPerformance(_AdsUUIDPKMixin, Base, TimestampMixin):
    """Rendimiento por producto anunciado dentro de Product Ads."""

    __tablename__ = "growth_ads_product_performance"
    __table_args__ = (
        Index("ix_growth_ads_prod_acct_item", "meli_account_id", "meli_item_id", "is_latest"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    campaign_analysis_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("growth_ads_campaign_analyses.id", ondelete="CASCADE"), nullable=True
    )
    advertiser_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    campaign_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ad_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    ad_spend: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    attributed_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attributed_revenue: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    roas: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    acos_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    cpc: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    impressions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)

    pre_ads_margin_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    break_even_acos_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    estimated_net_profit_after_ads: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    efficiency_tag: Mapped[str] = mapped_column(String(32), nullable=False, default="insufficient_data")
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthAdsRecommendation(_AdsUUIDPKMixin, Base, TimestampMixin):
    """Centro de recomendaciones publicitarias con aprobación humana (sin cambios automáticos)."""

    __tablename__ = "growth_ads_recommendations"
    __table_args__ = (
        Index("ix_growth_ads_rec_company_status", "company_id", "approval_status", "created_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    advertiser_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    campaign_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    meli_item_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    recommendation_type: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)

    current_budget: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    recommended_budget: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    budget_delta_mxn: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    within_investment_limits: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    limit_check_detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expected_impact_detail: Mapped[str] = mapped_column(Text, nullable=False, default="")

    approval_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_approval", index=True)
    human_approved_budget: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_to_meli: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
