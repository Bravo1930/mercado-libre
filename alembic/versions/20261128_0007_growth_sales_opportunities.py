"""Tablas del módulo SALES OPPORTUNITIES (MELI GROWTH AI).

Revision ID: 20261128_0007
Revises: 20261128_0006
Create Date: 2026-11-28 01:25:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0007"
down_revision: str | Sequence[str] | None = "20261128_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_sales_opportunity_runs",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("listings_scanned", sa.Integer(), nullable=False),
        sa.Column("opportunities_detected", sa.Integer(), nullable=False),
        sa.Column("high_count", sa.Integer(), nullable=False),
        sa.Column("medium_count", sa.Integer(), nullable=False),
        sa.Column("low_count", sa.Integer(), nullable=False),
        sa.Column("investigation_count", sa.Integer(), nullable=False),
        sa.Column("summary_by_signal", JSON_COMPAT, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_so_runs_acct_started",
        "growth_sales_opportunity_runs",
        ["meli_account_id", "started_at"],
    )

    op.create_table(
        "growth_sales_opportunities",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("run_id", GUID(), nullable=True),
        sa.Column("product_id", GUID(), nullable=True),
        sa.Column("listing_id", GUID(), nullable=True),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("product_name", sa.String(length=255), nullable=False),
        sa.Column("seller_sku", sa.String(length=128), nullable=True),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("opportunity_type", sa.String(length=64), nullable=False),
        sa.Column("all_detected_signals", JSON_COMPAT, nullable=False),
        sa.Column("classification", sa.String(length=32), nullable=False),
        sa.Column("detected_problem", sa.Text(), nullable=False),
        sa.Column("evidence", JSON_COMPAT, nullable=False),
        sa.Column("causality_note", sa.Text(), nullable=False),
        sa.Column("recommendation", sa.Text(), nullable=False),
        sa.Column("estimated_impact_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("estimated_impact_detail", sa.Text(), nullable=False),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column("risk_detail", sa.Text(), nullable=False),
        sa.Column("confidence_level", sa.String(length=16), nullable=False),
        sa.Column("confidence_score", sa.Integer(), nullable=False),
        sa.Column("proposed_action", sa.Text(), nullable=False),
        sa.Column("priority_score", sa.Integer(), nullable=False),
        sa.Column("action_status", sa.String(length=32), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["listing_id"], ["growth_meli_listings.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["growth_sales_opportunity_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_so_company_latest_rank",
        "growth_sales_opportunities",
        ["company_id", "is_latest", "priority_score"],
    )
    op.create_index(
        "ix_growth_so_acct_item_type",
        "growth_sales_opportunities",
        ["meli_account_id", "meli_item_id", "opportunity_type"],
    )


def downgrade() -> None:
    op.drop_table("growth_sales_opportunities")
    op.drop_table("growth_sales_opportunity_runs")
