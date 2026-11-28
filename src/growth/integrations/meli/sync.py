"""Sistema de sincronización incremental y control de duplicados para Mercado Libre México."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import (
    MeliAPIException,
    MeliPermissionDeniedError,
    MeliResourceNotFoundException,
)
from src.growth.models.meli_integration import (
    GrowthMeliAccountAuth,
    GrowthMeliAdsSnapshot,
    GrowthMeliErrorLog,
    GrowthMeliInventorySnapshot,
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliPriceSnapshot,
    GrowthMeliPromotionSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
)
from src.models.meli_account import MeliAccount

logger = logging.getLogger(__name__)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Garantiza tzinfo=UTC al leer timestamps desde motores sin TZ nativa como SQLite."""
    if dt is None:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def parse_meli_datetime(value: Any) -> datetime | None:
    """Convierte fechas ISO-8601 de Mercado Libre a datetime UTC con zona horaria."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(normalized)
            return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _to_int64(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class GrowthMeliSyncService:
    """Orquesta sincronizaciones incrementales de solo lectura por cuenta y recurso."""

    WATERMARK_OVERLAP_MINUTES = 5
    DEFAULT_ORDERS_LOOKBACK_DAYS = 30
    DEFAULT_ADS_LOOKBACK_DAYS = 30
    SUPPORTED_RESOURCES = (
        "seller",
        "listings",
        "prices",
        "orders",
        "inventory",
        "visits",
        "promotions",
        "advertising",
    )

    def __init__(
        self,
        *,
        auth_service: GrowthMeliAuthService | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http_transport = http_transport
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)

    async def _get_or_create_cursor(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        resource_type: str,
    ) -> GrowthMeliSyncCursor:
        stmt = select(GrowthMeliSyncCursor).where(
            GrowthMeliSyncCursor.meli_account_id == meli_account_id,
            GrowthMeliSyncCursor.resource_type == resource_type,
        )
        cursor = (await db.execute(stmt)).scalar_one_or_none()
        if cursor is None:
            cursor = GrowthMeliSyncCursor(
                company_id=company_id,
                meli_account_id=meli_account_id,
                resource_type=resource_type,
                status="idle",
            )
            db.add(cursor)
            await db.flush()
        return cursor

    async def _get_or_create_auth_record(
        self,
        db: AsyncSession,
        account: MeliAccount,
    ) -> GrowthMeliAccountAuth:
        stmt = select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.meli_account_id == account.id)
        record = (await db.execute(stmt)).scalar_one_or_none()
        if record is None:
            record = GrowthMeliAccountAuth(
                company_id=account.company_id,
                meli_account_id=account.id,
                meli_user_id=account.meli_user_id,
                site_id=account.site_id,
                granted_scopes=[],
                auth_status="authorized",
                read_only_mode=True,
            )
            db.add(record)
            await db.flush()
        return record

    async def _mark_cursor_failed(
        self,
        db: AsyncSession,
        cursor: GrowthMeliSyncCursor,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        operation: str,
        endpoint: str,
        exc: Exception,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        cursor.status = "failed"
        cursor.consecutive_failures += 1
        backoff_seconds = min(60 * (2 ** min(cursor.consecutive_failures, 6)), 3600)
        cursor.next_retry_at = now + timedelta(seconds=backoff_seconds)
        cursor.last_error = str(exc)[:1000]

        http_status = getattr(exc, "status_code", None)
        error_code = getattr(exc, "error_code", "sync_error")
        db.add(
            GrowthMeliErrorLog(
                company_id=company_id,
                meli_account_id=meli_account_id,
                operation=operation,
                endpoint=endpoint,
                http_status=http_status,
                error_code=error_code,
                message=str(exc)[:2000],
                retryable=True,
                attempt_number=cursor.consecutive_failures,
            )
        )
        await db.flush()
        return {
            "resource": cursor.resource_type,
            "status": "failed",
            "items_synced": 0,
            "error": str(exc),
            "next_retry_at": cursor.next_retry_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # Sincronización completa o selectiva por cuenta
    # ------------------------------------------------------------------

    async def sync_account(
        self,
        db: AsyncSession,
        *,
        company_id: UUID,
        meli_account_id: UUID,
        resources: list[str] | None = None,
        lookback_days: int | None = None,
    ) -> dict[str, Any]:
        """Ejecuta sincronización incremental de solo lectura para los recursos solicitados."""
        stmt = select(MeliAccount).where(
            MeliAccount.id == meli_account_id,
            MeliAccount.company_id == company_id,
            MeliAccount.is_active.is_(True),
        )
        account = (await db.execute(stmt)).scalar_one_or_none()
        if account is None:
            raise MeliAPIException("Cuenta de Mercado Libre no encontrada o sin acceso para esta empresa", status_code=404)

        selected = [r for r in (resources or list(self.SUPPORTED_RESOURCES)) if r in self.SUPPORTED_RESOURCES]
        auth_record = await self._get_or_create_auth_record(db, account)

        summary: dict[str, Any] = {
            "meli_account_id": str(account.id),
            "meli_user_id": account.meli_user_id,
            "site_id": account.site_id,
            "read_only_mode": True,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "results": {},
        }

        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=account.id,
            company_id=company_id,
            auth_service=self.auth_service,
            http_transport=self._http_transport,
        ) as client:
            if "seller" in selected:
                summary["results"]["seller"] = await self._sync_seller(db, client, account, auth_record)

            synced_item_ids: list[str] = []
            if any(r in selected for r in ("listings", "prices", "inventory", "visits")):
                if "listings" in selected:
                    listings_res, synced_item_ids = await self._sync_listings_and_prices(
                        db,
                        client,
                        account,
                        auth_record,
                        include_prices=("prices" in selected),
                        include_inventory=("inventory" in selected),
                    )
                    summary["results"]["listings"] = listings_res
                    if "prices" in selected:
                        summary["results"]["prices"] = {"status": listings_res["status"], "items_synced": listings_res.get("prices_synced", 0)}
                elif "prices" in selected:
                    summary["results"]["prices"] = await self._sync_prices_for_existing_listings(db, client, account, auth_record)

            if "inventory" in selected:
                summary["results"]["inventory"] = await self._sync_inventory(
                    db, client, account, auth_record, item_ids=synced_item_ids
                )

            if "orders" in selected:
                summary["results"]["orders"] = await self._sync_orders(
                    db, client, account, auth_record, lookback_days=lookback_days
                )

            if "visits" in selected:
                summary["results"]["visits"] = await self._sync_visits(
                    db, client, account, auth_record, item_ids=synced_item_ids
                )

            if "promotions" in selected:
                summary["results"]["promotions"] = await self._sync_promotions(db, client, account, auth_record)

            if "advertising" in selected:
                summary["results"]["advertising"] = await self._sync_advertising(db, client, account, auth_record)

        await db.flush()
        summary["completed_at"] = datetime.now(timezone.utc).isoformat()
        return summary

    # ------------------------------------------------------------------
    # 5. Vendedor (/users/me)
    # ------------------------------------------------------------------

    async def _sync_seller(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
    ) -> dict[str, Any]:
        cursor = await self._get_or_create_cursor(
            db, company_id=account.company_id, meli_account_id=account.id, resource_type="seller"
        )
        now = datetime.now(timezone.utc)
        cursor.status = "running"
        cursor.last_started_at = now

        try:
            me = await client.get_seller_info()
            reputation = me.get("seller_reputation") or {}
            account.nickname = str(me.get("nickname") or account.nickname)
            account.site_id = str(me.get("site_id") or account.site_id)

            auth_record.can_read_seller = True
            auth_record.seller_level_id = reputation.get("level_id")
            auth_record.power_seller_status = reputation.get("power_seller_status")
            auth_record.seller_profile = {
                "id": _to_int64(me.get("id")),
                "nickname": account.nickname,
                "site_id": account.site_id,
                "country_id": me.get("country_id"),
                "user_type": me.get("user_type"),
                "tags": me.get("tags") or [],
                "transactions": reputation.get("transactions") or {},
            }

            cursor.status = "completed"
            cursor.last_completed_at = datetime.now(timezone.utc)
            cursor.last_watermark_at = cursor.last_completed_at
            cursor.items_synced_last_run = 1
            cursor.consecutive_failures = 0
            cursor.last_error = None
            await db.flush()
            return {"resource": "seller", "status": "completed", "items_synced": 1}
        except MeliPermissionDeniedError as exc:
            auth_record.can_read_seller = False
            cursor.status = "skipped_no_permission"
            cursor.last_error = str(exc)
            return {"resource": "seller", "status": "skipped_no_permission", "items_synced": 0, "reason": str(exc)}
        except Exception as exc:
            return await self._mark_cursor_failed(
                db,
                cursor,
                company_id=account.company_id,
                meli_account_id=account.id,
                operation="sync_seller",
                endpoint="/users/me",
                exc=exc,
            )

    # ------------------------------------------------------------------
    # 6 & 7. Publicaciones y Precios
    # ------------------------------------------------------------------

    async def upsert_listing_payload(
        self,
        db: AsyncSession,
        *,
        account: MeliAccount,
        item: dict[str, Any],
    ) -> GrowthMeliListing:
        """Inserta o actualiza una publicación sin duplicados."""
        meli_item_id = str(item["id"])
        now = datetime.now(timezone.utc)
        stmt = select(GrowthMeliListing).where(
            GrowthMeliListing.meli_account_id == account.id,
            GrowthMeliListing.meli_item_id == meli_item_id,
        )
        row = (await db.execute(stmt)).scalar_one_or_none()

        shipping = item.get("shipping") or {}
        if row is None:
            row = GrowthMeliListing(
                company_id=account.company_id,
                meli_account_id=account.id,
                meli_item_id=meli_item_id,
                meli_user_id=_to_int64(item.get("seller_id")) or account.meli_user_id,
                title=str(item.get("title") or meli_item_id)[:255],
                status=str(item.get("status") or "unknown"),
                last_synced_at=now,
            )
            db.add(row)

        row.meli_user_id = _to_int64(item.get("seller_id")) or account.meli_user_id
        row.title = str(item.get("title") or row.title)[:255]
        row.category_id = item.get("category_id")
        row.domain_id = item.get("domain_id")
        row.catalog_product_id = item.get("catalog_product_id")
        row.user_product_id = item.get("user_product_id")
        row.seller_custom_field = item.get("seller_custom_field")
        row.listing_type_id = item.get("listing_type_id")
        row.status = str(item.get("status") or "unknown")
        row.sub_status = list(item.get("sub_status") or [])
        row.currency_id = str(item.get("currency_id") or "MXN")
        row.price = _to_decimal(item.get("price"))
        row.base_price = _to_decimal(item.get("base_price"))
        row.original_price = _to_decimal(item.get("original_price"))
        row.available_quantity = int(item.get("available_quantity") or 0)
        row.sold_quantity = int(item.get("sold_quantity") or 0)
        row.logistic_type = shipping.get("logistic_type")
        row.free_shipping = bool(shipping.get("free_shipping", False))
        row.health = _to_decimal(item.get("health"))
        row.permalink = item.get("permalink")
        row.meli_date_created = parse_meli_datetime(item.get("date_created"))
        row.meli_last_updated = parse_meli_datetime(item.get("last_updated"))
        row.last_synced_at = now
        row.raw_summary = {
            "condition": item.get("condition"),
            "catalog_listing": item.get("catalog_listing"),
            "variations_count": len(item.get("variations") or []),
            "channels": item.get("channels") or [],
        }
        return row

    async def _record_item_prices(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        meli_item_id: str,
    ) -> int:
        prices_payload = await client.get_item_prices(meli_item_id)
        entries = prices_payload.get("prices") or []
        now = datetime.now(timezone.utc)
        count = 0
        for p in entries:
            amount = _to_decimal(p.get("amount"))
            if amount is None:
                continue
            db.add(
                GrowthMeliPriceSnapshot(
                    company_id=account.company_id,
                    meli_account_id=account.id,
                    meli_item_id=meli_item_id,
                    price_id=str(p.get("id")) if p.get("id") else None,
                    price_type=str(p.get("type") or "standard"),
                    amount=amount,
                    regular_amount=_to_decimal(p.get("regular_amount")),
                    currency_id=str(p.get("currency_id") or "MXN"),
                    conditions=p.get("conditions"),
                    metadata_json=p.get("metadata"),
                    observed_at=now,
                )
            )
            count += 1
        return count

    async def _sync_listings_and_prices(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
        *,
        include_prices: bool,
        include_inventory: bool,
    ) -> tuple[dict[str, Any], list[str]]:
        cursor = await self._get_or_create_cursor(
            db, company_id=account.company_id, meli_account_id=account.id, resource_type="listings"
        )
        now = datetime.now(timezone.utc)
        cursor.status = "running"
        cursor.last_started_at = now

        synced_ids: list[str] = []
        prices_count = 0

        try:
            async for id_batch in client.iter_all_item_ids(account.meli_user_id):
                items = await client.get_items_batch(id_batch)
                for item in items:
                    item_id = str(item["id"])
                    synced_ids.append(item_id)
                    await self.upsert_listing_payload(db, account=account, item=item)

                    if include_inventory:
                        db.add(
                            GrowthMeliInventorySnapshot(
                                company_id=account.company_id,
                                meli_account_id=account.id,
                                meli_item_id=item_id,
                                user_product_id=item.get("user_product_id"),
                                inventory_id=item.get("inventory_id"),
                                stock_source="item_summary",
                                available_quantity=int(item.get("available_quantity") or 0),
                                observed_at=now,
                            )
                        )

                    if include_prices:
                        try:
                            prices_count += await self._record_item_prices(db, client, account, item_id)
                            auth_record.can_read_prices = True
                        except MeliPermissionDeniedError:
                            auth_record.can_read_prices = False

            auth_record.can_read_items = True
            cursor.status = "completed"
            cursor.last_completed_at = datetime.now(timezone.utc)
            cursor.last_watermark_at = cursor.last_completed_at
            cursor.items_synced_last_run = len(synced_ids)
            cursor.consecutive_failures = 0
            cursor.last_error = None
            await db.flush()
            return (
                {
                    "resource": "listings",
                    "status": "completed",
                    "items_synced": len(synced_ids),
                    "prices_synced": prices_count,
                },
                synced_ids,
            )
        except MeliPermissionDeniedError as exc:
            auth_record.can_read_items = False
            cursor.status = "skipped_no_permission"
            cursor.last_error = str(exc)
            return (
                {"resource": "listings", "status": "skipped_no_permission", "items_synced": 0, "reason": str(exc)},
                synced_ids,
            )
        except Exception as exc:
            res = await self._mark_cursor_failed(
                db,
                cursor,
                company_id=account.company_id,
                meli_account_id=account.id,
                operation="sync_listings",
                endpoint=f"/users/{account.meli_user_id}/items/search",
                exc=exc,
            )
            return res, synced_ids

    async def _sync_prices_for_existing_listings(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
    ) -> dict[str, Any]:
        stmt = select(GrowthMeliListing.meli_item_id).where(GrowthMeliListing.meli_account_id == account.id)
        item_ids = list((await db.execute(stmt)).scalars().all())
        count = 0
        for item_id in item_ids:
            try:
                count += await self._record_item_prices(db, client, account, item_id)
                auth_record.can_read_prices = True
            except MeliPermissionDeniedError as exc:
                auth_record.can_read_prices = False
                return {"resource": "prices", "status": "skipped_no_permission", "items_synced": count, "reason": str(exc)}
        return {"resource": "prices", "status": "completed", "items_synced": count}

    # ------------------------------------------------------------------
    # 8. Órdenes y ventas incrementales
    # ------------------------------------------------------------------

    async def upsert_order_payload(
        self,
        db: AsyncSession,
        *,
        account: MeliAccount,
        order: dict[str, Any],
    ) -> GrowthMeliOrderSnapshot:
        """Inserta o actualiza una orden usando identificador de 64 bits."""
        order_id = int(order["id"])
        now = datetime.now(timezone.utc)
        stmt = select(GrowthMeliOrderSnapshot).where(
            GrowthMeliOrderSnapshot.meli_account_id == account.id,
            GrowthMeliOrderSnapshot.meli_order_id == order_id,
        )
        row = (await db.execute(stmt)).scalar_one_or_none()

        buyer = order.get("buyer") or {}
        shipping = order.get("shipping") or {}
        payments = order.get("payments") or []
        order_items = order.get("order_items") or []

        total_fees = Decimal("0.00")
        has_fee = False
        for oi in order_items:
            fee = _to_decimal(oi.get("sale_fee"))
            if fee is not None:
                total_fees += fee * int(oi.get("quantity") or 1)
                has_fee = True

        date_created = parse_meli_datetime(order.get("date_created")) or now
        if row is None:
            row = GrowthMeliOrderSnapshot(
                company_id=account.company_id,
                meli_account_id=account.id,
                meli_order_id=order_id,
                status=str(order.get("status") or "unknown"),
                total_amount=_to_decimal(order.get("total_amount")) or Decimal("0.00"),
                meli_date_created=date_created,
                last_synced_at=now,
            )
            db.add(row)

        row.pack_id = _to_int64(order.get("pack_id"))
        row.buyer_id = _to_int64(buyer.get("id"))
        row.shipping_id = _to_int64(shipping.get("id"))
        row.status = str(order.get("status") or "unknown")
        row.status_detail = str(order.get("status_detail")) if order.get("status_detail") else None
        row.currency_id = str(order.get("currency_id") or "MXN")
        row.total_amount = _to_decimal(order.get("total_amount")) or Decimal("0.00")
        row.paid_amount = _to_decimal(order.get("paid_amount"))
        row.total_fees = total_fees if has_fee else None
        row.order_items = [
            {
                "item_id": (oi.get("item") or {}).get("id"),
                "title": (oi.get("item") or {}).get("title"),
                "variation_id": _to_int64((oi.get("item") or {}).get("variation_id")),
                "quantity": int(oi.get("quantity") or 0),
                "unit_price": str(oi.get("unit_price") or "0"),
                "sale_fee": str(oi.get("sale_fee")) if oi.get("sale_fee") is not None else None,
            }
            for oi in order_items
        ]
        row.payments = [
            {
                "id": _to_int64(p.get("id")),
                "status": p.get("status"),
                "total_paid_amount": str(p.get("total_paid_amount")) if p.get("total_paid_amount") is not None else None,
                "payment_method_id": p.get("payment_method_id"),
                "date_approved": p.get("date_approved"),
            }
            for p in payments
        ]
        row.meli_date_created = date_created
        row.meli_date_closed = parse_meli_datetime(order.get("date_closed"))
        row.meli_last_updated = parse_meli_datetime(order.get("last_updated"))
        row.last_synced_at = now
        return row

    async def _sync_orders(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
        *,
        lookback_days: int | None = None,
    ) -> dict[str, Any]:
        cursor = await self._get_or_create_cursor(
            db, company_id=account.company_id, meli_account_id=account.id, resource_type="orders"
        )
        now = datetime.now(timezone.utc)
        cursor.status = "running"
        cursor.last_started_at = now

        if cursor.last_watermark_at is not None and lookback_days is None:
            since = ensure_utc(cursor.last_watermark_at)
            assert since is not None
            date_from = since - timedelta(minutes=self.WATERMARK_OVERLAP_MINUTES)
        else:
            days = lookback_days if lookback_days is not None else self.DEFAULT_ORDERS_LOOKBACK_DAYS
            date_from = now - timedelta(days=days)

        synced_count = 0
        max_seen_updated: datetime | None = ensure_utc(cursor.last_watermark_at)

        try:
            async for batch in client.iter_orders(account.meli_user_id, date_updated_from=date_from):
                for order in batch:
                    row = await self.upsert_order_payload(db, account=account, order=order)
                    synced_count += 1
                    candidate_ts = ensure_utc(row.meli_last_updated or row.meli_date_created)
                    if candidate_ts is not None and (max_seen_updated is None or candidate_ts > max_seen_updated):
                        max_seen_updated = candidate_ts

            auth_record.can_read_orders = True
            cursor.status = "completed"
            cursor.last_completed_at = datetime.now(timezone.utc)
            cursor.last_watermark_at = max_seen_updated or cursor.last_completed_at
            cursor.items_synced_last_run = synced_count
            cursor.consecutive_failures = 0
            cursor.last_error = None
            await db.flush()
            return {
                "resource": "orders",
                "status": "completed",
                "items_synced": synced_count,
                "watermark_at": cursor.last_watermark_at.isoformat() if cursor.last_watermark_at else None,
            }
        except MeliPermissionDeniedError as exc:
            auth_record.can_read_orders = False
            cursor.status = "skipped_no_permission"
            cursor.last_error = str(exc)
            return {"resource": "orders", "status": "skipped_no_permission", "items_synced": 0, "reason": str(exc)}
        except Exception as exc:
            return await self._mark_cursor_failed(
                db,
                cursor,
                company_id=account.company_id,
                meli_account_id=account.id,
                operation="sync_orders",
                endpoint="/orders/search",
                exc=exc,
            )

    # ------------------------------------------------------------------
    # 9. Inventario (User Products & Fulfillment cuando estén disponibles)
    # ------------------------------------------------------------------

    async def _sync_inventory(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
        *,
        item_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        cursor = await self._get_or_create_cursor(
            db, company_id=account.company_id, meli_account_id=account.id, resource_type="inventory"
        )
        now = datetime.now(timezone.utc)
        cursor.status = "running"
        cursor.last_started_at = now
        snapshots_saved = 0

        try:
            stmt = select(GrowthMeliListing).where(GrowthMeliListing.meli_account_id == account.id)
            if item_ids:
                stmt = stmt.where(GrowthMeliListing.meli_item_id.in_(item_ids))
            listings = list((await db.execute(stmt)).scalars().all())

            for listing in listings:
                if listing.user_product_id:
                    try:
                        stock_data = await client.get_user_product_stock(listing.user_product_id)
                        locations = stock_data.get("locations") or []
                        total_avail = sum(int(loc.get("quantity") or 0) for loc in locations) if locations else listing.available_quantity
                        db.add(
                            GrowthMeliInventorySnapshot(
                                company_id=account.company_id,
                                meli_account_id=account.id,
                                meli_item_id=listing.meli_item_id,
                                user_product_id=listing.user_product_id,
                                inventory_id=listing.raw_summary.get("inventory_id") if isinstance(listing.raw_summary, dict) else None,
                                stock_source="user_products_stock",
                                available_quantity=total_avail,
                                warehouse_details={"locations": locations},
                                observed_at=now,
                            )
                        )
                        snapshots_saved += 1
                        auth_record.can_read_inventory = True
                    except (MeliPermissionDeniedError, MeliResourceNotFoundException):
                        pass

            # Verificación opcional de operaciones Full
            try:
                full_ops = await client.get_fulfillment_operations(account.meli_user_id, limit=50)
                auth_record.can_read_fulfillment = True
                for op in full_ops.get("results") or []:
                    inv_id = str(op.get("inventory_id") or "")
                    avail = int((op.get("result") or {}).get("available_quantity") or op.get("available_quantity") or 0)
                    not_avail = (op.get("result") or {}).get("not_available_quantity")
                    if inv_id:
                        db.add(
                            GrowthMeliInventorySnapshot(
                                company_id=account.company_id,
                                meli_account_id=account.id,
                                meli_item_id=str(op.get("item_id") or inv_id),
                                inventory_id=inv_id,
                                stock_source="fulfillment_operations",
                                available_quantity=avail,
                                not_available_quantity=int(not_avail) if not_avail is not None else None,
                                warehouse_details=op,
                                observed_at=now,
                            )
                        )
                        snapshots_saved += 1
            except (MeliPermissionDeniedError, MeliResourceNotFoundException):
                auth_record.can_read_fulfillment = False

            if auth_record.can_read_inventory is None:
                auth_record.can_read_inventory = bool(listings)

            cursor.status = "completed"
            cursor.last_completed_at = datetime.now(timezone.utc)
            cursor.last_watermark_at = cursor.last_completed_at
            cursor.items_synced_last_run = snapshots_saved
            cursor.consecutive_failures = 0
            cursor.last_error = None
            await db.flush()
            return {
                "resource": "inventory",
                "status": "completed",
                "items_synced": snapshots_saved,
                "fulfillment_available": bool(auth_record.can_read_fulfillment),
            }
        except Exception as exc:
            return await self._mark_cursor_failed(
                db,
                cursor,
                company_id=account.company_id,
                meli_account_id=account.id,
                operation="sync_inventory",
                endpoint="/user-products/*/stock",
                exc=exc,
            )

    # ------------------------------------------------------------------
    # 10. Visitas y métricas autorizadas
    # ------------------------------------------------------------------

    async def _sync_visits(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
        *,
        item_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        cursor = await self._get_or_create_cursor(
            db, company_id=account.company_id, meli_account_id=account.id, resource_type="visits"
        )
        now = datetime.now(timezone.utc)
        cursor.status = "running"
        cursor.last_started_at = now

        target_ids = item_ids
        if not target_ids:
            stmt = select(GrowthMeliListing.meli_item_id).where(GrowthMeliListing.meli_account_id == account.id)
            target_ids = list((await db.execute(stmt)).scalars().all())

        if not target_ids:
            cursor.status = "completed"
            cursor.last_completed_at = now
            cursor.items_synced_last_run = 0
            return {"resource": "visits", "status": "completed", "items_synced": 0}

        try:
            totals = await client.get_items_visits(target_ids)
            today = now.date()
            synced = 0
            for iid, visits_count in totals.items():
                stmt = select(GrowthMeliVisitMetric).where(
                    GrowthMeliVisitMetric.meli_account_id == account.id,
                    GrowthMeliVisitMetric.meli_item_id == iid,
                    GrowthMeliVisitMetric.metric_date == today,
                    GrowthMeliVisitMetric.source_endpoint == "/visits/items",
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is None:
                    row = GrowthMeliVisitMetric(
                        company_id=account.company_id,
                        meli_account_id=account.id,
                        meli_item_id=iid,
                        metric_date=today,
                        visits_count=visits_count,
                        source_endpoint="/visits/items",
                        observed_at=now,
                    )
                    db.add(row)
                else:
                    row.visits_count = visits_count
                    row.observed_at = now
                synced += 1

            auth_record.can_read_visits = True
            cursor.status = "completed"
            cursor.last_completed_at = datetime.now(timezone.utc)
            cursor.last_watermark_at = cursor.last_completed_at
            cursor.items_synced_last_run = synced
            cursor.consecutive_failures = 0
            cursor.last_error = None
            await db.flush()
            return {"resource": "visits", "status": "completed", "items_synced": synced}
        except MeliPermissionDeniedError as exc:
            auth_record.can_read_visits = False
            cursor.status = "skipped_no_permission"
            cursor.last_error = str(exc)
            return {"resource": "visits", "status": "skipped_no_permission", "items_synced": 0, "reason": str(exc)}
        except Exception as exc:
            return await self._mark_cursor_failed(
                db,
                cursor,
                company_id=account.company_id,
                meli_account_id=account.id,
                operation="sync_visits",
                endpoint="/visits/items",
                exc=exc,
            )

    # ------------------------------------------------------------------
    # 11. Promociones (solo lectura)
    # ------------------------------------------------------------------

    async def _sync_promotions(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
    ) -> dict[str, Any]:
        cursor = await self._get_or_create_cursor(
            db, company_id=account.company_id, meli_account_id=account.id, resource_type="promotions"
        )
        now = datetime.now(timezone.utc)
        cursor.status = "running"
        cursor.last_started_at = now

        try:
            promos_resp = await client.get_seller_promotions(account.meli_user_id)
            results = promos_resp.get("results") or []
            synced = 0
            for promo in results:
                promo_id = str(promo.get("id") or "")
                promo_type = str(promo.get("type") or "UNKNOWN")
                if not promo_id:
                    continue

                items_sample: list[dict[str, Any]] = []
                items_count: int | None = None
                try:
                    p_items = await client.get_promotion_items(promo_id, promo_type, limit=20)
                    items_sample = list(p_items.get("results") or [])
                    items_count = int((p_items.get("paging") or {}).get("total") or len(items_sample))
                except (MeliPermissionDeniedError, MeliResourceNotFoundException):
                    pass

                stmt = select(GrowthMeliPromotionSnapshot).where(
                    GrowthMeliPromotionSnapshot.meli_account_id == account.id,
                    GrowthMeliPromotionSnapshot.promotion_id == promo_id,
                    GrowthMeliPromotionSnapshot.promotion_type == promo_type,
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is None:
                    row = GrowthMeliPromotionSnapshot(
                        company_id=account.company_id,
                        meli_account_id=account.id,
                        promotion_id=promo_id,
                        promotion_type=promo_type,
                        status=str(promo.get("status") or "unknown"),
                        last_synced_at=now,
                    )
                    db.add(row)

                row.name = promo.get("name")
                row.status = str(promo.get("status") or "unknown")
                row.start_date = parse_meli_datetime(promo.get("start_date"))
                row.finish_date = parse_meli_datetime(promo.get("finish_date"))
                row.items_count = items_count
                row.items_sample = items_sample
                row.raw_payload = promo
                row.last_synced_at = now
                synced += 1

            auth_record.can_read_promotions = True
            cursor.status = "completed"
            cursor.last_completed_at = datetime.now(timezone.utc)
            cursor.last_watermark_at = cursor.last_completed_at
            cursor.items_synced_last_run = synced
            cursor.consecutive_failures = 0
            cursor.last_error = None
            await db.flush()
            return {"resource": "promotions", "status": "completed", "items_synced": synced}
        except MeliPermissionDeniedError as exc:
            auth_record.can_read_promotions = False
            cursor.status = "skipped_no_permission"
            cursor.last_error = str(exc)
            return {"resource": "promotions", "status": "skipped_no_permission", "items_synced": 0, "reason": str(exc)}
        except Exception as exc:
            return await self._mark_cursor_failed(
                db,
                cursor,
                company_id=account.company_id,
                meli_account_id=account.id,
                operation="sync_promotions",
                endpoint=f"/seller-promotions/users/{account.meli_user_id}",
                exc=exc,
            )

    # ------------------------------------------------------------------
    # 12. Publicidad (Product Ads cuando existen permisos)
    # ------------------------------------------------------------------

    async def _sync_advertising(
        self,
        db: AsyncSession,
        client: GrowthMeliAPIClient,
        account: MeliAccount,
        auth_record: GrowthMeliAccountAuth,
    ) -> dict[str, Any]:
        cursor = await self._get_or_create_cursor(
            db, company_id=account.company_id, meli_account_id=account.id, resource_type="advertising"
        )
        now = datetime.now(timezone.utc)
        cursor.status = "running"
        cursor.last_started_at = now

        try:
            advertisers = await client.get_product_ads_advertisers()
            if not advertisers:
                auth_record.can_read_ads = False
                auth_record.advertiser_id = None
                cursor.status = "skipped_no_permission"
                cursor.last_completed_at = now
                return {
                    "resource": "advertising",
                    "status": "skipped_no_permission",
                    "items_synced": 0,
                    "reason": "La cuenta no tiene anunciantes Product Ads habilitados",
                }

            advertiser_id = int(advertisers[0]["advertiser_id"])
            auth_record.can_read_ads = True
            auth_record.advertiser_id = advertiser_id

            date_to: date = now.date()
            date_from: date = date_to - timedelta(days=self.DEFAULT_ADS_LOOKBACK_DAYS)
            campaigns_resp = await client.get_product_ads_campaigns(
                advertiser_id,
                date_from=date_from,
                date_to=date_to,
            )
            results = campaigns_resp.get("results") or []
            synced = 0
            for camp in results:
                campaign_id = int(camp["id"])
                metrics = camp.get("metrics") or {}
                stmt = select(GrowthMeliAdsSnapshot).where(
                    GrowthMeliAdsSnapshot.meli_account_id == account.id,
                    GrowthMeliAdsSnapshot.advertiser_id == advertiser_id,
                    GrowthMeliAdsSnapshot.campaign_id == campaign_id,
                    GrowthMeliAdsSnapshot.metrics_from == date_from,
                    GrowthMeliAdsSnapshot.metrics_to == date_to,
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is None:
                    row = GrowthMeliAdsSnapshot(
                        company_id=account.company_id,
                        meli_account_id=account.id,
                        advertiser_id=advertiser_id,
                        campaign_id=campaign_id,
                        status=str(camp.get("status") or "unknown"),
                        metrics_from=date_from,
                        metrics_to=date_to,
                        last_synced_at=now,
                    )
                    db.add(row)

                row.campaign_name = camp.get("name")
                row.status = str(camp.get("status") or "unknown")
                row.budget = _to_decimal(camp.get("budget"))
                row.currency_id = camp.get("currency_id") or "MXN"
                row.acos_target = _to_decimal(camp.get("acos_target"))
                row.clicks = _to_int64(metrics.get("clicks"))
                row.prints = _to_int64(metrics.get("prints"))
                row.cost = _to_decimal(metrics.get("cost"))
                row.direct_amount = _to_decimal(metrics.get("direct_amount"))
                row.indirect_amount = _to_decimal(metrics.get("indirect_amount"))
                row.acos = _to_decimal(metrics.get("acos"))
                row.raw_payload = camp
                row.last_synced_at = now
                synced += 1

            cursor.status = "completed"
            cursor.last_completed_at = datetime.now(timezone.utc)
            cursor.last_watermark_at = cursor.last_completed_at
            cursor.items_synced_last_run = synced
            cursor.consecutive_failures = 0
            cursor.last_error = None
            await db.flush()
            return {"resource": "advertising", "status": "completed", "items_synced": synced}
        except MeliPermissionDeniedError as exc:
            auth_record.can_read_ads = False
            cursor.status = "skipped_no_permission"
            cursor.last_error = str(exc)
            return {"resource": "advertising", "status": "skipped_no_permission", "items_synced": 0, "reason": str(exc)}
        except Exception as exc:
            return await self._mark_cursor_failed(
                db,
                cursor,
                company_id=account.company_id,
                meli_account_id=account.id,
                operation="sync_advertising",
                endpoint="/advertising/advertisers",
                exc=exc,
            )
