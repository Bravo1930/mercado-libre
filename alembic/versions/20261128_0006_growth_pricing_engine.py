"""Tablas del módulo PRICING ENGINE (MELI GROWTH AI).

Revision ID: 20261128_0006
Revises: 20261128_0005
Create Date: 2026-11-28 01:18:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0006"
down_revision: str | Sequence[str] | None = "20261128_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_pricing_rules",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("seller_sku", sa.String(length=128), nullable=True),
        sa.Column("min_margin_pct", sa.Numeric(6, 2), nullable=False),
        sa.Column("target_margin_pct", sa.Numeric(6, 2), nullable=False),
        sa.Column("max_price_variation_pct", sa.Numeric(6, 2), nullable=False),
        sa.Column("max_discount_pct", sa.Numeric(6, 2), nullable=False),
        sa.Column("min_change_threshold_pct", sa.Numeric(6, 2), nullable=False),
        sa.Column("cooldown_hours", sa.Integer(), nullable=False),
        sa.Column("override_unit_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("additional_unit_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("applicable_tax_rate", sa.Numeric(6, 4), nullable=True),
        sa.Column("allow_loss_override", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meli_account_id", "meli_item_id", name="uq_growth_pricing_rule_acct_item"),
    )
    op.create_index("ix_growth_pricing_rules_company_sku", "growth_pricing_rules", ["company_id", "seller_sku"])

    op.create_table(
        "growth_pricing_proposals",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("listing_id", GUID(), nullable=True),
        sa.Column("rule_id", GUID(), nullable=True),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("seller_sku", sa.String(length=128), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("currency_id", sa.String(length=10), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("current_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("effective_price_after_discount", sa.Numeric(14, 2), nullable=False),
        sa.Column("active_discount_pct", sa.Numeric(6, 2), nullable=False),
        sa.Column("active_promotion_id", sa.String(length=128), nullable=True),
        sa.Column("acquisition_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("acquisition_cost_source", sa.String(length=64), nullable=False),
        sa.Column("additional_costs", sa.Numeric(14, 2), nullable=False),
        sa.Column("commission_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("commission_pct", sa.Numeric(7, 4), nullable=True),
        sa.Column("fixed_fee_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("commission_source", sa.String(length=64), nullable=False),
        sa.Column("logistic_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("logistic_source", sa.String(length=64), nullable=False),
        sa.Column("applicable_tax_rate", sa.Numeric(7, 4), nullable=False),
        sa.Column("applicable_tax_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("total_unit_cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("available_quantity", sa.Integer(), nullable=False),
        sa.Column("units_sold_30d", sa.Integer(), nullable=True),
        sa.Column("daily_rotation_units", sa.Numeric(10, 4), nullable=True),
        sa.Column("days_of_inventory", sa.Numeric(10, 2), nullable=True),
        sa.Column("comp_min_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("comp_median_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("comparable_count", sa.Integer(), nullable=False),
        sa.Column("current_net_profit", sa.Numeric(14, 2), nullable=True),
        sa.Column("current_margin_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("min_profitable_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("target_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("recommended_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("recommended_net_profit", sa.Numeric(14, 2), nullable=True),
        sa.Column("recommended_margin_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("price_variation_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("is_uncompetitive", sa.Boolean(), nullable=False),
        sa.Column("insufficient_margin", sa.Boolean(), nullable=False),
        sa.Column("controls_passed", sa.Boolean(), nullable=False),
        sa.Column("control_checks", JSON_COMPAT, nullable=False),
        sa.Column("scenarios", JSON_COMPAT, nullable=False),
        sa.Column("missing_data_notices", JSON_COMPAT, nullable=False),
        sa.Column("recommendation_reason", sa.Text(), nullable=False),
        sa.Column("approval_status", sa.String(length=40), nullable=False),
        sa.Column("prepared_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("authorized_by_user_id", GUID(), nullable=True),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("execution_result", JSON_COMPAT, nullable=True),
        sa.Column("decision_notes", sa.Text(), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["authorized_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["listing_id"], ["growth_meli_listings.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rule_id"], ["growth_pricing_rules.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_pricing_prop_company_latest",
        "growth_pricing_proposals",
        ["company_id", "is_latest", "approval_status"],
    )
    op.create_index(
        "ix_growth_pricing_prop_acct_item",
        "growth_pricing_proposals",
        ["meli_account_id", "meli_item_id", "evaluated_at"],
    )

    op.create_table(
        "growth_price_history",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("proposal_id", GUID(), nullable=True),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("previous_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("new_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("net_margin_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("actor_user_id", GUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("metadata_json", JSON_COMPAT, nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposal_id"], ["growth_pricing_proposals.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_price_hist_acct_item_rec",
        "growth_price_history",
        ["meli_account_id", "meli_item_id", "recorded_at"],
    )


def downgrade() -> None:
    op.drop_table("growth_price_history")
    op.drop_table("growth_pricing_proposals")
    op.drop_table("growth_pricing_rules")
