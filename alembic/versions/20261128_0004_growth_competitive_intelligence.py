"""Tablas de Inteligencia Competitiva (MELI GROWTH AI).

Revision ID: 20261128_0004
Revises: 20261128_0003
Create Date: 2026-11-28 01:05:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0004"
down_revision: str | Sequence[str] | None = "20261128_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_competitive_analysis_runs",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("trigger_source", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("listings_analyzed", sa.Integer(), nullable=False),
        sa.Column("opportunities_detected", sa.Integer(), nullable=False),
        sa.Column("growth_candidates_count", sa.Integer(), nullable=False),
        sa.Column("avg_opportunity_score", sa.Numeric(5, 2), nullable=True),
        sa.Column("summary_metrics", JSON_COMPAT, nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_comp_runs_acct_started",
        "growth_competitive_analysis_runs",
        ["meli_account_id", "started_at"],
    )

    op.create_table(
        "growth_competitive_analyses",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("run_id", GUID(), nullable=True),
        sa.Column("listing_id", GUID(), nullable=True),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("category_id", sa.String(length=64), nullable=True),
        sa.Column("domain_id", sa.String(length=128), nullable=True),
        sa.Column("catalog_product_id", sa.String(length=64), nullable=True),
        sa.Column("catalog_listing", sa.Boolean(), nullable=False),
        sa.Column("listing_type_id", sa.String(length=64), nullable=True),
        sa.Column("logistic_type", sa.String(length=64), nullable=True),
        sa.Column("free_shipping", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("currency_id", sa.String(length=10), nullable=False),
        sa.Column("my_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("unit_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("cost_source", sa.String(length=64), nullable=False),
        sa.Column("commission_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("commission_pct", sa.Numeric(7, 4), nullable=True),
        sa.Column("fixed_fee_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("commission_source", sa.String(length=64), nullable=False),
        sa.Column("shipping_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("shipping_source", sa.String(length=64), nullable=False),
        sa.Column("packaging_handling_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("tax_retention_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("net_margin_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("net_margin_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("break_even_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("recommended_floor_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("profitable_at_current_price", sa.Boolean(), nullable=True),
        sa.Column("profitable_to_match_min_comp", sa.Boolean(), nullable=True),
        sa.Column("comparable_count", sa.Integer(), nullable=False),
        sa.Column("comp_min_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("comp_median_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("comp_avg_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("comp_max_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("price_diff_vs_min_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("price_diff_vs_min_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("price_diff_vs_median_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("price_diff_vs_median_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("price_position", sa.String(length=32), nullable=False),
        sa.Column("relevant_attributes", JSON_COMPAT, nullable=True),
        sa.Column("catalog_opportunity", sa.Boolean(), nullable=False),
        sa.Column("catalog_opportunity_detail", JSON_COMPAT, nullable=True),
        sa.Column("trends_available", sa.Boolean(), nullable=False),
        sa.Column("trends_data", JSON_COMPAT, nullable=True),
        sa.Column("own_orders_30d", sa.Integer(), nullable=True),
        sa.Column("own_units_sold_30d", sa.Integer(), nullable=True),
        sa.Column("own_visits_30d", sa.Integer(), nullable=True),
        sa.Column("estimated_conversion_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("demand_evidence_level", sa.String(length=32), nullable=False),
        sa.Column("data_availability", JSON_COMPAT, nullable=False),
        sa.Column("confidence_score", sa.Integer(), nullable=False),
        sa.Column("confidence_level", sa.String(length=16), nullable=False),
        sa.Column("opportunity_score", sa.Integer(), nullable=False),
        sa.Column("score_breakdown", JSON_COMPAT, nullable=False),
        sa.Column("classification", sa.String(length=40), nullable=False),
        sa.Column("growth_potential", sa.Boolean(), nullable=False),
        sa.Column("growth_reasons", JSON_COMPAT, nullable=False),
        sa.Column("recommendations", JSON_COMPAT, nullable=False),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["listing_id"], ["growth_meli_listings.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["growth_competitive_analysis_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_comp_latest_company",
        "growth_competitive_analyses",
        ["company_id", "is_latest", "opportunity_score"],
    )
    op.create_index(
        "ix_growth_comp_acct_item_hist",
        "growth_competitive_analyses",
        ["meli_account_id", "meli_item_id", "analyzed_at"],
    )

    op.create_table(
        "growth_comparable_products",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("analysis_id", GUID(), nullable=False),
        sa.Column("source_meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("comparable_item_id", sa.String(length=64), nullable=False),
        sa.Column("catalog_product_id", sa.String(length=64), nullable=True),
        sa.Column("seller_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("price", sa.Numeric(14, 2), nullable=False),
        sa.Column("original_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("currency_id", sa.String(length=10), nullable=False),
        sa.Column("listing_type_id", sa.String(length=64), nullable=True),
        sa.Column("logistic_type", sa.String(length=64), nullable=True),
        sa.Column("free_shipping", sa.Boolean(), nullable=False),
        sa.Column("catalog_listing", sa.Boolean(), nullable=False),
        sa.Column("condition", sa.String(length=32), nullable=True),
        sa.Column("permalink", sa.String(length=512), nullable=True),
        sa.Column("similarity_score", sa.Numeric(5, 2), nullable=False),
        sa.Column("match_basis", sa.String(length=64), nullable=False),
        sa.Column("key_attributes", JSON_COMPAT, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["analysis_id"], ["growth_competitive_analyses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_growth_comparables_analysis", "growth_comparable_products", ["analysis_id", "price"])


def downgrade() -> None:
    op.drop_table("growth_comparable_products")
    op.drop_table("growth_competitive_analyses")
    op.drop_table("growth_competitive_analysis_runs")
