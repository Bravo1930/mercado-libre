"""Modelos ORM para la integración oficial de MELI GROWTH AI con Mercado Libre México."""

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
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, GUID, TimestampMixin

JSON_COMPAT = JSON().with_variant(JSONB, "postgresql")


class _GrowthUUIDPKMixin:
    """Clave primaria UUIDv4 portátil entre PostgreSQL y SQLite."""

    id: Mapped[UUID] = mapped_column(GUID(), primary_key=True, default=uuid4)


class GrowthMeliAccountAuth(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Estado de autorización OAuth 2.0, scopes y capacidades verificadas por cuenta."""

    __tablename__ = "growth_meli_account_auth"

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    meli_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MLM")

    granted_scopes: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    auth_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    read_only_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Capacidades detectadas realmente contra la API oficial (None = no verificado aún)
    can_read_seller: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_items: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_prices: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_orders: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_inventory: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_fulfillment: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_visits: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_promotions: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    can_read_ads: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    advertiser_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    seller_level_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    power_seller_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    seller_profile: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)

    last_token_refresh_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_capability_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class GrowthMeliListing(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Snapshot normalizado de publicaciones obtenidas en modo solo lectura."""

    __tablename__ = "growth_meli_listings"
    __table_args__ = (
        UniqueConstraint("meli_account_id", "meli_item_id", name="uq_growth_meli_listing_acct_item"),
        Index("ix_growth_meli_listings_company_status", "company_id", "status"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    meli_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    domain_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    catalog_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    seller_custom_field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    listing_type_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    sub_status: Mapped[list[str]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    currency_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MXN")
    price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    base_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    original_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    available_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sold_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    logistic_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    free_shipping: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    health: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    permalink: Mapped[str | None] = mapped_column(String(512), nullable=True)
    meli_date_created: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    meli_last_updated: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)


class GrowthMeliPriceSnapshot(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Histórico de precios consultados vía /items/{id}/prices."""

    __tablename__ = "growth_meli_price_snapshots"
    __table_args__ = (
        Index("ix_growth_meli_prices_acct_item_obs", "meli_account_id", "meli_item_id", "observed_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    price_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    price_type: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    regular_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MXN")
    conditions: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthMeliOrderSnapshot(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Órdenes sincronizadas incrementalmente con soporte de IDs de 64 bits."""

    __tablename__ = "growth_meli_order_snapshots"
    __table_args__ = (
        UniqueConstraint("meli_account_id", "meli_order_id", name="uq_growth_meli_order_acct_id"),
        Index("ix_growth_meli_orders_company_created", "company_id", "meli_date_created"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    pack_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    buyer_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    shipping_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    status_detail: Mapped[str | None] = mapped_column(String(128), nullable=True)
    currency_id: Mapped[str] = mapped_column(String(10), nullable=False, default="MXN")
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    paid_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    total_fees: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    order_items: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    payments: Mapped[list[dict[str, Any]]] = mapped_column(JSON_COMPAT, nullable=False, default=list)
    meli_date_created: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    meli_date_closed: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    meli_last_updated: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthMeliInventorySnapshot(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Lecturas de inventario (publicación, user_product o Full cuando está disponible)."""

    __tablename__ = "growth_meli_inventory_snapshots"
    __table_args__ = (
        Index("ix_growth_meli_inv_acct_item_obs", "meli_account_id", "meli_item_id", "observed_at"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    variation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    user_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    inventory_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stock_source: Mapped[str] = mapped_column(String(64), nullable=False)
    available_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    not_available_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    warehouse_details: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthMeliVisitMetric(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Métricas diarias o agregadas de visitas autorizadas por publicación."""

    __tablename__ = "growth_meli_visit_metrics"
    __table_args__ = (
        UniqueConstraint(
            "meli_account_id",
            "meli_item_id",
            "metric_date",
            "source_endpoint",
            name="uq_growth_meli_visit_acct_item_date_src",
        ),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_item_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    metric_date: Mapped[date] = mapped_column(Date, nullable=False)
    visits_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source_endpoint: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthMeliPromotionSnapshot(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Promociones de vendedor consultadas en modo solo lectura."""

    __tablename__ = "growth_meli_promotion_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "meli_account_id",
            "promotion_id",
            "promotion_type",
            name="uq_growth_meli_promo_acct_id_type",
        ),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    promotion_id: Mapped[str] = mapped_column(String(128), nullable=False)
    promotion_type: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    start_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finish_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    items_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    items_sample: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON_COMPAT, nullable=True)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthMeliAdsSnapshot(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Campañas y métricas de Product Ads cuando la cuenta tiene permisos."""

    __tablename__ = "growth_meli_ads_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "meli_account_id",
            "advertiser_id",
            "campaign_id",
            "metrics_from",
            "metrics_to",
            name="uq_growth_meli_ads_acct_adv_camp_win",
        ),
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
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    budget: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency_id: Mapped[str | None] = mapped_column(String(10), nullable=True)
    acos_target: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    metrics_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    metrics_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prints: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    direct_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    indirect_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    acos: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GrowthMeliWebhookEvent(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Notificaciones entrantes de Mercado Libre con idempotencia y cola de reintentos."""

    __tablename__ = "growth_meli_webhook_events"
    __table_args__ = (
        Index("ix_growth_meli_webhooks_status_retry", "status", "next_retry_at"),
    )

    company_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    meli_account_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    notification_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    meli_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    topic: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource: Mapped[str] = mapped_column(String(512), nullable=False)
    attempts_by_meli: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    signature_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON_COMPAT, nullable=False)
    headers_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)


class GrowthMeliSyncCursor(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Cursor incremental y checkpoint de recuperación por cuenta y tipo de recurso."""

    __tablename__ = "growth_meli_sync_cursors"
    __table_args__ = (
        UniqueConstraint("meli_account_id", "resource_type", name="uq_growth_meli_cursor_acct_res"),
    )

    company_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meli_account_id: Mapped[UUID] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="idle")
    last_cursor: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_watermark_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    items_synced_last_run: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)


class GrowthMeliErrorLog(_GrowthUUIDPKMixin, Base, TimestampMixin):
    """Registro estructurado de errores de API, permisos y reintentos sin secretos."""

    __tablename__ = "growth_meli_error_logs"
    __table_args__ = (
        Index("ix_growth_meli_errors_acct_created", "meli_account_id", "created_at"),
    )

    company_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    meli_account_id: Mapped[UUID | None] = mapped_column(
        GUID(), ForeignKey("meli_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    operation: Mapped[str] = mapped_column(String(128), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(256), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    context_json: Mapped[dict[str, Any] | None] = mapped_column(JSON_COMPAT, nullable=True)
