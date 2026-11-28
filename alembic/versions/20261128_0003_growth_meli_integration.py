"""Tablas de integración oficial MELI GROWTH AI con Mercado Libre México.

Revision ID: 20261128_0003
Revises: 20261118_0002
Create Date: 2026-11-28 00:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from src.models.base import GUID

revision: str = "20261128_0003"
down_revision: str | Sequence[str] | None = "20261118_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_COMPAT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "growth_meli_account_auth",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("meli_user_id", sa.BigInteger(), nullable=False),
        sa.Column("site_id", sa.String(length=10), nullable=False),
        sa.Column("granted_scopes", JSON_COMPAT, nullable=False),
        sa.Column("auth_status", sa.String(length=32), nullable=False),
        sa.Column("read_only_mode", sa.Boolean(), nullable=False),
        sa.Column("can_read_seller", sa.Boolean(), nullable=True),
        sa.Column("can_read_items", sa.Boolean(), nullable=True),
        sa.Column("can_read_prices", sa.Boolean(), nullable=True),
        sa.Column("can_read_orders", sa.Boolean(), nullable=True),
        sa.Column("can_read_inventory", sa.Boolean(), nullable=True),
        sa.Column("can_read_fulfillment", sa.Boolean(), nullable=True),
        sa.Column("can_read_visits", sa.Boolean(), nullable=True),
        sa.Column("can_read_promotions", sa.Boolean(), nullable=True),
        sa.Column("can_read_ads", sa.Boolean(), nullable=True),
        sa.Column("advertiser_id", sa.BigInteger(), nullable=True),
        sa.Column("seller_level_id", sa.String(length=64), nullable=True),
        sa.Column("power_seller_status", sa.String(length=64), nullable=True),
        sa.Column("seller_profile", JSON_COMPAT, nullable=True),
        sa.Column("last_token_refresh_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_capability_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meli_account_id"),
    )
    op.create_index("ix_growth_meli_account_auth_company_id", "growth_meli_account_auth", ["company_id"])
    op.create_index("ix_growth_meli_account_auth_meli_user_id", "growth_meli_account_auth", ["meli_user_id"])

    op.create_table(
        "growth_meli_listings",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("meli_user_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("category_id", sa.String(length=64), nullable=True),
        sa.Column("domain_id", sa.String(length=128), nullable=True),
        sa.Column("catalog_product_id", sa.String(length=64), nullable=True),
        sa.Column("user_product_id", sa.String(length=64), nullable=True),
        sa.Column("seller_custom_field", sa.String(length=128), nullable=True),
        sa.Column("listing_type_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("sub_status", JSON_COMPAT, nullable=False),
        sa.Column("currency_id", sa.String(length=10), nullable=False),
        sa.Column("price", sa.Numeric(14, 2), nullable=True),
        sa.Column("base_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("original_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("available_quantity", sa.Integer(), nullable=False),
        sa.Column("sold_quantity", sa.Integer(), nullable=False),
        sa.Column("logistic_type", sa.String(length=64), nullable=True),
        sa.Column("free_shipping", sa.Boolean(), nullable=False),
        sa.Column("health", sa.Numeric(5, 4), nullable=True),
        sa.Column("permalink", sa.String(length=512), nullable=True),
        sa.Column("meli_date_created", sa.DateTime(timezone=True), nullable=True),
        sa.Column("meli_last_updated", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_summary", JSON_COMPAT, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meli_account_id", "meli_item_id", name="uq_growth_meli_listing_acct_item"),
    )
    op.create_index("ix_growth_meli_listings_company_status", "growth_meli_listings", ["company_id", "status"])
    op.create_index("ix_growth_meli_listings_meli_item_id", "growth_meli_listings", ["meli_item_id"])

    op.create_table(
        "growth_meli_price_snapshots",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("price_id", sa.String(length=128), nullable=True),
        sa.Column("price_type", sa.String(length=64), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("regular_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("currency_id", sa.String(length=10), nullable=False),
        sa.Column("conditions", JSON_COMPAT, nullable=True),
        sa.Column("metadata_json", JSON_COMPAT, nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_meli_prices_acct_item_obs",
        "growth_meli_price_snapshots",
        ["meli_account_id", "meli_item_id", "observed_at"],
    )

    op.create_table(
        "growth_meli_order_snapshots",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("meli_order_id", sa.BigInteger(), nullable=False),
        sa.Column("pack_id", sa.BigInteger(), nullable=True),
        sa.Column("buyer_id", sa.BigInteger(), nullable=True),
        sa.Column("shipping_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("status_detail", sa.String(length=128), nullable=True),
        sa.Column("currency_id", sa.String(length=10), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("paid_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("total_fees", sa.Numeric(14, 2), nullable=True),
        sa.Column("order_items", JSON_COMPAT, nullable=False),
        sa.Column("payments", JSON_COMPAT, nullable=False),
        sa.Column("meli_date_created", sa.DateTime(timezone=True), nullable=False),
        sa.Column("meli_date_closed", sa.DateTime(timezone=True), nullable=True),
        sa.Column("meli_last_updated", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meli_account_id", "meli_order_id", name="uq_growth_meli_order_acct_id"),
    )
    op.create_index("ix_growth_meli_orders_company_created", "growth_meli_order_snapshots", ["company_id", "meli_date_created"])

    op.create_table(
        "growth_meli_inventory_snapshots",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("variation_id", sa.BigInteger(), nullable=True),
        sa.Column("user_product_id", sa.String(length=64), nullable=True),
        sa.Column("inventory_id", sa.String(length=64), nullable=True),
        sa.Column("stock_source", sa.String(length=64), nullable=False),
        sa.Column("available_quantity", sa.Integer(), nullable=False),
        sa.Column("not_available_quantity", sa.Integer(), nullable=True),
        sa.Column("warehouse_details", JSON_COMPAT, nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_growth_meli_inv_acct_item_obs",
        "growth_meli_inventory_snapshots",
        ["meli_account_id", "meli_item_id", "observed_at"],
    )

    op.create_table(
        "growth_meli_visit_metrics",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("meli_item_id", sa.String(length=64), nullable=False),
        sa.Column("metric_date", sa.Date(), nullable=False),
        sa.Column("visits_count", sa.Integer(), nullable=False),
        sa.Column("source_endpoint", sa.String(length=128), nullable=False),
        sa.Column("raw_payload", JSON_COMPAT, nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "meli_account_id",
            "meli_item_id",
            "metric_date",
            "source_endpoint",
            name="uq_growth_meli_visit_acct_item_date_src",
        ),
    )

    op.create_table(
        "growth_meli_promotion_snapshots",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("promotion_id", sa.String(length=128), nullable=False),
        sa.Column("promotion_type", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finish_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("items_count", sa.Integer(), nullable=True),
        sa.Column("items_sample", JSON_COMPAT, nullable=True),
        sa.Column("raw_payload", JSON_COMPAT, nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meli_account_id", "promotion_id", "promotion_type", name="uq_growth_meli_promo_acct_id_type"),
    )

    op.create_table(
        "growth_meli_ads_snapshots",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("advertiser_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_id", sa.BigInteger(), nullable=False),
        sa.Column("campaign_name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("budget", sa.Numeric(14, 2), nullable=True),
        sa.Column("currency_id", sa.String(length=10), nullable=True),
        sa.Column("acos_target", sa.Numeric(8, 4), nullable=True),
        sa.Column("metrics_from", sa.Date(), nullable=True),
        sa.Column("metrics_to", sa.Date(), nullable=True),
        sa.Column("clicks", sa.Integer(), nullable=True),
        sa.Column("prints", sa.Integer(), nullable=True),
        sa.Column("cost", sa.Numeric(14, 2), nullable=True),
        sa.Column("direct_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("indirect_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("acos", sa.Numeric(8, 4), nullable=True),
        sa.Column("raw_payload", JSON_COMPAT, nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "meli_account_id",
            "advertiser_id",
            "campaign_id",
            "metrics_from",
            "metrics_to",
            name="uq_growth_meli_ads_acct_adv_camp_win",
        ),
    )

    op.create_table(
        "growth_meli_webhook_events",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=True),
        sa.Column("meli_account_id", GUID(), nullable=True),
        sa.Column("notification_id", sa.String(length=128), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("meli_user_id", sa.BigInteger(), nullable=True),
        sa.Column("application_id", sa.BigInteger(), nullable=True),
        sa.Column("topic", sa.String(length=64), nullable=False),
        sa.Column("resource", sa.String(length=512), nullable=False),
        sa.Column("attempts_by_meli", sa.Integer(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signature_verified", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("payload", JSON_COMPAT, nullable=False),
        sa.Column("headers_meta", JSON_COMPAT, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_growth_meli_webhooks_status_retry", "growth_meli_webhook_events", ["status", "next_retry_at"])

    op.create_table(
        "growth_meli_sync_cursors",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=False),
        sa.Column("meli_account_id", GUID(), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_cursor", sa.String(length=512), nullable=True),
        sa.Column("last_watermark_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("items_synced_last_run", sa.Integer(), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("metadata_json", JSON_COMPAT, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meli_account_id", "resource_type", name="uq_growth_meli_cursor_acct_res"),
    )

    op.create_table(
        "growth_meli_error_logs",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("company_id", GUID(), nullable=True),
        sa.Column("meli_account_id", GUID(), nullable=True),
        sa.Column("operation", sa.String(length=128), nullable=False),
        sa.Column("endpoint", sa.String(length=256), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("context_json", JSON_COMPAT, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meli_account_id"], ["meli_accounts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_growth_meli_errors_acct_created", "growth_meli_error_logs", ["meli_account_id", "created_at"])


def downgrade() -> None:
    op.drop_table("growth_meli_error_logs")
    op.drop_table("growth_meli_sync_cursors")
    op.drop_table("growth_meli_webhook_events")
    op.drop_table("growth_meli_ads_snapshots")
    op.drop_table("growth_meli_promotion_snapshots")
    op.drop_table("growth_meli_visit_metrics")
    op.drop_table("growth_meli_inventory_snapshots")
    op.drop_table("growth_meli_order_snapshots")
    op.drop_table("growth_meli_price_snapshots")
    op.drop_table("growth_meli_listings")
    op.drop_table("growth_meli_account_auth")
