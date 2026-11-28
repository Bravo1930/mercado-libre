"""Esquemas Pydantic para la integración oficial MELI GROWTH AI (modo solo lectura)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AuthorizeUrlResponse(BaseModel):
    authorization_url: str
    state: str
    site_id: str
    redirect_uri: str
    read_only_mode: bool = True


class OAuthCallbackResponse(BaseModel):
    meli_account_id: UUID
    company_id: UUID
    meli_user_id: int
    nickname: str
    site_id: str
    auth_status: str
    granted_scopes: list[str]
    token_expires_at: datetime
    read_only_mode: bool = True


class AccountCapabilitiesResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    meli_account_id: UUID
    company_id: UUID
    meli_user_id: int
    site_id: str
    auth_status: str
    read_only_mode: bool
    granted_scopes: list[str]
    can_read_seller: bool | None = None
    can_read_items: bool | None = None
    can_read_prices: bool | None = None
    can_read_orders: bool | None = None
    can_read_inventory: bool | None = None
    can_read_fulfillment: bool | None = None
    can_read_visits: bool | None = None
    can_read_promotions: bool | None = None
    can_read_ads: bool | None = None
    advertiser_id: int | None = None
    seller_level_id: str | None = None
    power_seller_status: str | None = None
    last_token_refresh_at: datetime | None = None
    last_capability_check_at: datetime | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None


class TokenRefreshResponse(BaseModel):
    meli_account_id: UUID
    auth_status: str
    refreshed: bool
    token_expires_at: datetime | None = None


class SyncTriggerRequest(BaseModel):
    resources: list[str] | None = Field(
        default=None,
        description="Lista opcional: seller, listings, prices, orders, inventory, visits, promotions, advertising",
    )
    lookback_days: int | None = Field(default=None, ge=1, le=365)


class SyncCursorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    resource_type: str
    status: str
    last_watermark_at: datetime | None = None
    last_started_at: datetime | None = None
    last_completed_at: datetime | None = None
    items_synced_last_run: int
    consecutive_failures: int
    next_retry_at: datetime | None = None
    last_error: str | None = None


class ErrorLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    operation: str
    endpoint: str
    http_status: int | None = None
    error_code: str | None = None
    message: str
    retryable: bool
    attempt_number: int
    created_at: datetime


class ListingSnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meli_item_id: str
    title: str
    category_id: str | None = None
    listing_type_id: str | None = None
    status: str
    currency_id: str
    price: Decimal | None = None
    original_price: Decimal | None = None
    available_quantity: int
    sold_quantity: int
    logistic_type: str | None = None
    free_shipping: bool
    meli_last_updated: datetime | None = None
    last_synced_at: datetime


class OrderSnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    meli_order_id: int
    pack_id: int | None = None
    buyer_id: int | None = None
    shipping_id: int | None = None
    status: str
    currency_id: str
    total_amount: Decimal
    paid_amount: Decimal | None = None
    total_fees: Decimal | None = None
    meli_date_created: datetime
    meli_last_updated: datetime | None = None
    last_synced_at: datetime


class PromotionSnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    promotion_id: str
    promotion_type: str
    name: str | None = None
    status: str
    start_date: datetime | None = None
    finish_date: datetime | None = None
    items_count: int | None = None
    last_synced_at: datetime


class AdsSnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    advertiser_id: int
    campaign_id: int
    campaign_name: str | None = None
    status: str
    budget: Decimal | None = None
    currency_id: str | None = None
    metrics_from: date | None = None
    metrics_to: date | None = None
    clicks: int | None = None
    prints: int | None = None
    cost: Decimal | None = None
    direct_amount: Decimal | None = None
    indirect_amount: Decimal | None = None
    acos: Decimal | None = None
    last_synced_at: datetime


class WebhookIngestResponse(BaseModel):
    ok: bool = True
    event_id: UUID
    status: str
    duplicate: bool
    signature_verified: bool
    topic: str


class WebhookRecoveryResponse(BaseModel):
    events_reprocessed: int
    events_succeeded: int
    events_failed: int
    accounts_reconciled: int
    reconciliation_summary: list[dict[str, Any]]
