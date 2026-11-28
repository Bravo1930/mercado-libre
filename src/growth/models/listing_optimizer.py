"""Modelos ORM para el módulo LISTING OPTIMIZER de MELI GROWTH AI."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, GUID, TimestampMixin

JSON_COMPAT = JSON().with_variant(JSONB, "postgresql")


class _OptimizerUUIDPKMixin:
    """Clave primaria UUID portátil para PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthListingOptimization(_OptimizerUUIDPKMixin, Base, TimestampMixin):
    """Propuesta de optimización con preservación de originales, auditoría IA y flujo de aprobación."""

    __tablename__ = "growth_listing_optimizations"
    __table_args__ = (
        Index("ix_growth_opt_company_latest", "company_id", "is_latest", "approval_status"),
        Index("ix_growth_opt_acct_item_ver", "meli_account_id", "meli_item_id", "version_number"),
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
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    # Versión original intacta
    original_title: Mapped[str] = mapped_column(String(255), nullable=False)
    original_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    original_pictures: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    original_attributes: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    original_category_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    original_domain_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    original_catalog_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    original_catalog_listing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    original_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    original_sub_status: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)

    # Auditorías deterministas y salud oficial MeLi
    title_audit: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    description_audit: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    pictures_audit: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    attributes_audit: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    incomplete_info_flags: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    keyword_opportunities: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    catalog_compatibility: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    publication_errors: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    meli_health_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    meli_official_recommendations: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)

    overall_quality_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_classification: Mapped[str] = mapped_column(String(40), nullable=False, default="needs_improvement")

    # Salida estructurada de Ollama + guardrails anti-alucinación
    ai_provider_used: Mapped[str] = mapped_column(String(64), nullable=False, default="ollama")
    ai_model_name: Mapped[str] = mapped_column(String(100), nullable=False, default="llama3.2")
    ai_semantic_analysis: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    proposed_primary_title: Mapped[str] = mapped_column(String(255), nullable=False)
    proposed_alternative_titles: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    proposed_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    proposed_pictures_order: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)
    proposed_attribute_actions: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    policy_validation: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False, default=dict)

    # Flujo de aprobación humana (nunca aplica cambios automáticos)
    approval_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_review", index=True)
    human_modified_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    human_modified_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_modified_pictures_order: Mapped[list[str] | None] = mapped_column(JSON_COMPAT, nullable=True)
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    publication_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthListingOptimizationAuditLog(_OptimizerUUIDPKMixin, Base, TimestampMixin):
    """Bitácora inmutable de cada generación, modificación, aprobación o rechazo."""

    __tablename__ = "growth_listing_optimization_audits"
    __table_args__ = (
        Index("ix_growth_opt_audit_opt_created", "optimization_id", "created_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    optimization_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("growth_listing_optimizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)  # generated, edited, approved, rejected
    actor_user_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changes_diff: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
