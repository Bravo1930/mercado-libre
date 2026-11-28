"""Tablas del módulo LISTING OPTIMIZER (MELI GROWTH AI).

Revision ID: 20261128_0005
Revises: 20261128_0004
Create Date: 2026-11-28 01:12:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0005"
down_revision: str | Sequence[str] | None = "20261128_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_listing_optimizations",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("listing_id", GUID(), nullable=True),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("original_title", sa.String(length=255), nullable=False),
        sa.Column("original_description", sa.Text(), nullable=False),
        sa.Column("original_pictures", JSON_COMPAT, nullable=False),
        sa.Column("original_attributes", JSON_COMPAT, nullable=False),
        sa.Column("original_category_id", sa.String(length=64), nullable=True),
        sa.Column("original_domain_id", sa.String(length=128), nullable=True),
        sa.Column("original_catalog_product_id", sa.String(length=64), nullable=True),
        sa.Column("original_catalog_listing", sa.Boolean(), nullable=False),
        sa.Column("original_status", sa.String(length=32), nullable=False),
        sa.Column("original_sub_status", JSON_COMPAT, nullable=False),
        sa.Column("title_audit", JSON_COMPAT, nullable=False),
        sa.Column("description_audit", JSON_COMPAT, nullable=False),
        sa.Column("pictures_audit", JSON_COMPAT, nullable=False),
        sa.Column("attributes_audit", JSON_COMPAT, nullable=False),
        sa.Column("incomplete_info_flags", JSON_COMPAT, nullable=False),
        sa.Column("keyword_opportunities", JSON_COMPAT, nullable=False),
        sa.Column("catalog_compatibility", JSON_COMPAT, nullable=False),
        sa.Column("publication_errors", JSON_COMPAT, nullable=False),
        sa.Column("meli_health_available", sa.Boolean(), nullable=False),
        sa.Column("meli_official_recommendations", JSON_COMPAT, nullable=True),
        sa.Column("overall_quality_score", sa.Integer(), nullable=False),
        sa.Column("quality_classification", sa.String(length=40), nullable=False),
        sa.Column("ai_provider_used", sa.String(length=64), nullable=False),
        sa.Column("ai_model_name", sa.String(length=100), nullable=False),
        sa.Column("ai_semantic_analysis", JSON_COMPAT, nullable=False),
        sa.Column("proposed_primary_title", sa.String(length=255), nullable=False),
        sa.Column("proposed_alternative_titles", JSON_COMPAT, nullable=False),
        sa.Column("proposed_description", sa.Text(), nullable=False),
        sa.Column("proposed_pictures_order", JSON_COMPAT, nullable=False),
        sa.Column("proposed_attribute_actions", JSON_COMPAT, nullable=False),
        sa.Column("policy_validation", JSON_COMPAT, nullable=False),
        sa.Column("approval_status", sa.String(length=32), nullable=False),
        sa.Column("human_modified_title", sa.String(length=255), nullable=True),
        sa.Column("human_modified_description", sa.Text(), nullable=True),
        sa.Column("human_modified_pictures_order", JSON_COMPAT, nullable=True),
        sa.Column("decision_notes", sa.Text(), nullable=True),
        sa.Column("decided_by_user_id", GUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("publication_applied", sa.Boolean(), nullable=False),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decided_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["listing_id"], ["growth_meli_listings.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_opt_company_latest",
        "growth_listing_optimizations",
        ["company_id", "is_latest", "approval_status"],
    )
    op.create_index(
        "ix_growth_opt_acct_item_ver",
        "growth_listing_optimizations",
        ["meli_account_id", "meli_item_id", "version_number"],
    )

    op.create_table(
        "growth_listing_optimization_audits",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("optimization_id", GUID(), nullable=False),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", GUID(), nullable=True),
        sa.Column("previous_status", sa.String(length=32), nullable=True),
        sa.Column("new_status", sa.String(length=32), nullable=False),
        sa.Column("changes_diff", JSON_COMPAT, nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["optimization_id"], ["growth_listing_optimizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_opt_audit_opt_created",
        "growth_listing_optimization_audits",
        ["optimization_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("growth_listing_optimization_audits")
    op.drop_table("growth_listing_optimizations")
