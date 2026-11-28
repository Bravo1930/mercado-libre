"""Tablas del módulo ADVERTISING ANALYTICS (MELI GROWTH AI).

Revision ID: 20261128_0008
Revises: 20261128_0007
Create Date: 2026-11-28 01:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0008"
down_revision: str | Sequence[str] | None = "20261128_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_ads_budget_guardrails",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("max_daily_budget_mxn", sa.Numeric(14, 2), nullable=False),
        sa.Column("max_monthly_budget_mxn", sa.Numeric(14, 2), nullable=False),
        sa.Column("max_campaign_budget_mxn", sa.Numeric(14, 2), nullable=False),
        sa.Column("max_target_acos_pct", sa.Numeric(6, 2), nullable=False),
        sa.Column("min_acceptable_roas", sa.Numeric(8, 2), nullable=False),
        sa.Column("auto_apply_blocked", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meli_account_id"),
    )

    op.create_table(
        "growth_ads_campaign_analyses",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("advertiser_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("budget", sa.Numeric(14, 2), nullable=True),
        sa.Column("currency_id", sa.String(length=10), nullable=False),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("ad_spend", sa.Numeric(14, 2), nullable=False),
        sa.Column("attributed_units", sa.Integer(), nullable=True),
        sa.Column("direct_revenue", sa.Numeric(14, 2), nullable=True),
        sa.Column("indirect_revenue", sa.Numeric(14, 2), nullable=True),
        sa.Column("attributed_revenue", sa.Numeric(14, 2), nullable=True),
        sa.Column("total_account_revenue_period", sa.Numeric(14, 2), nullable=True),
        sa.Column("attributed_share_of_total_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("roas", sa.Numeric(10, 4), nullable=True),
        sa.Column("acos_pct", sa.Numeric(8, 2), nullable=True),
        sa.Column("cpc", sa.Numeric(10, 4), nullable=True),
        sa.Column("impressions", sa.Integer(), nullable=True),
        sa.Column("clicks", sa.Integer(), nullable=True),
        sa.Column("ctr_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("avg_product_margin_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("estimated_net_profit_after_ads_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("performance_status", sa.String(length=32), nullable=False),
        sa.Column("period_comparison", JSON_COMPAT, nullable=True),
        sa.Column("missing_data_notices", JSON_COMPAT, nullable=False),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_ads_camp_company_latest",
        "growth_ads_campaign_analyses",
        ["company_id", "is_latest", "performance_status"],
    )
    op.create_index(
        "ix_growth_ads_camp_acct_cid",
        "growth_ads_campaign_analyses",
        ["meli_account_id", "campaign_id", "date_from"],
    )

    op.create_table(
        "growth_ads_product_performance",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("campaign_analysis_id", GUID(), nullable=True),
        sa.Column("advertiser_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=True),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("ad_status", sa.String(length=32), nullable=True),
        sa.Column("date_from", sa.Date(), nullable=False),
        sa.Column("date_to", sa.Date(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("ad_spend", sa.Numeric(14, 2), nullable=False),
        sa.Column("attributed_units", sa.Integer(), nullable=True),
        sa.Column("attributed_revenue", sa.Numeric(14, 2), nullable=True),
        sa.Column("roas", sa.Numeric(10, 4), nullable=True),
        sa.Column("acos_pct", sa.Numeric(8, 2), nullable=True),
        sa.Column("cpc", sa.Numeric(10, 4), nullable=True),
        sa.Column("impressions", sa.Integer(), nullable=True),
        sa.Column("clicks", sa.Integer(), nullable=True),
        sa.Column("pre_ads_margin_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("break_even_acos_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("estimated_net_profit_after_ads", sa.Numeric(14, 2), nullable=True),
        sa.Column("efficiency_tag", sa.String(length=32), nullable=False),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["campaign_analysis_id"], ["growth_ads_campaign_analyses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_ads_prod_acct_item",
        "growth_ads_product_performance",
        ["meli_account_id", "meli_item_id", "is_latest"],
    )

    op.create_table(
        "growth_ads_recommendations",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("advertiser_id", sa.BigInteger(), nullable=True),
        sa.Column("campaign_id", sa.BigInteger(), nullable=True),
        sa.Column("meli_item_id", sa.String(length=64), nullable=True),
        sa.Column("recommendation_type", sa.String(length=48), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("evidence", JSON_COMPAT, nullable=False),
        sa.Column("current_budget", sa.Numeric(14, 2), nullable=True),
        sa.Column("recommended_budget", sa.Numeric(14, 2), nullable=True),
        sa.Column("budget_delta_mxn", sa.Numeric(14, 2), nullable=True),
        sa.Column("within_investment_limits", sa.Boolean(), nullable=False),
        sa.Column("limit_check_detail", sa.Text(), nullable=False),
        sa.Column("expected_impact_detail", sa.Text(), nullable=False),
        sa.Column("approval_status", sa.String(length=32), nullable=False),
        sa.Column("human_approved_budget", sa.Numeric(14, 2), nullable=True),
        sa.Column("decision_notes", sa.Text(), nullable=True),
        sa.Column("decided_by_user_id", GUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_to_meli", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decided_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_ads_rec_company_status",
        "growth_ads_recommendations",
        ["company_id", "approval_status", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("growth_ads_recommendations")
    op.drop_table("growth_ads_product_performance")
    op.drop_table("growth_ads_campaign_analyses")
    op.drop_table("growth_ads_budget_guardrails")
