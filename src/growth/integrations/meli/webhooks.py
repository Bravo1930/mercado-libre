"""Recepción rápida, validación de firma, idempotencia y recuperación de webhooks Mercado Libre."""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.redis import get_redis_client
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import MeliAuthException
from src.growth.integrations.meli.sync import GrowthMeliSyncService, parse_meli_datetime
from src.growth.models.meli_integration import (
    GrowthMeliErrorLog,
    GrowthMeliInventorySnapshot,
    GrowthMeliWebhookEvent,
)
from src.models.meli_account import MeliAccount

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WebhookIngestResult:
    """Resultado inmediato de la recepción de un webhook (<500 ms)."""

    event_id: UUID
    status: str
    duplicate: bool
    signature_verified: bool
    topic: str


class GrowthMeliWebhookService:
    """Gestiona recepción HTTP 200 rápida, idempotencia y recuperación de webhooks perdidos."""

    QUEUE_KEY = "growth_meli_webhooks_queue"
    SIGNATURE_MAX_AGE_SECONDS = 300
    MAX_RETRIES = 5

    def __init__(
        self,
        *,
        auth_service: GrowthMeliAuthService | None = None,
        sync_service: GrowthMeliSyncService | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = get_settings()
        self._http_transport = http_transport
        self.auth_service = auth_service or GrowthMeliAuthService(http_transport=http_transport)
        self.sync_service = sync_service or GrowthMeliSyncService(
            auth_service=self.auth_service,
            http_transport=http_transport,
        )

    # ------------------------------------------------------------------
    # Validación HMAC oficial x-signature
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_x_signature(x_signature: str) -> tuple[str | None, str | None]:
        ts_val: str | None = None
        v1_val: str | None = None
        for part in x_signature.split(","):
            if "=" not in part:
                continue
            k, v = part.strip().split("=", 1)
            k = k.strip().lower()
            v = v.strip()
            if k == "ts":
                ts_val = v
            elif k == "v1":
                v1_val = v
        return ts_val, v1_val

    @staticmethod
    def _extract_data_id(payload: dict[str, Any], query_data_id: str | None) -> str:
        if query_data_id:
            return query_data_id.strip()
        if payload.get("_id"):
            return str(payload["_id"]).strip()
        resource = str(payload.get("resource") or "").strip().rstrip("/")
        if "/" in resource:
            return resource.rsplit("/", 1)[-1]
        return ""

    def verify_signature(
        self,
        *,
        x_signature: str | None,
        x_request_id: str | None,
        payload: dict[str, Any],
        query_data_id: str | None = None,
    ) -> bool:
        """Verifica el HMAC-SHA256 oficial de Mercado Libre usando el manifest id/request-id/ts."""
        secret = (self.settings.MELI_CLIENT_SECRET or "").strip()
        is_non_prod = self.settings.ENVIRONMENT in ("development", "testing")
        is_placeholder_secret = secret in ("", "change-me", "mock", "dev-secret")

        if not x_signature:
            if is_non_prod and is_placeholder_secret:
                return False
            if self.settings.ENVIRONMENT == "production":
                raise MeliAuthException("Encabezado x-signature requerido", status_code=401)
            return False

        ts_str, provided_v1 = self._parse_x_signature(x_signature)
        if not ts_str or not provided_v1:
            raise MeliAuthException("Formato de encabezado x-signature inválido", status_code=401)

        # Protección básica anti-replay cuando ts es numérico (segundos o milisegundos).
        try:
            ts_num = int(ts_str)
            if ts_num > 10_000_000_000:
                ts_num = ts_num // 1000
            now_ts = int(datetime.now(timezone.utc).timestamp())
            if abs(now_ts - ts_num) > self.SIGNATURE_MAX_AGE_SECONDS and self.settings.ENVIRONMENT == "production":
                raise MeliAuthException("Notificación webhook fuera de ventana temporal permitida", status_code=401)
        except ValueError as exc:
            raise MeliAuthException("Timestamp ts de x-signature inválido", status_code=401) from exc

        if not secret:
            raise MeliAuthException("MELI_CLIENT_SECRET no configurado para verificar firma", status_code=500)

        data_id = self._extract_data_id(payload, query_data_id)
        req_id = (x_request_id or "").strip()
        manifest = f"id:{data_id};request-id:{req_id};ts:{ts_str};"
        expected_v1 = hmac.new(
            secret.encode("utf-8"),
            manifest.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(expected_v1, provided_v1):
            raise MeliAuthException("Firma HMAC x-signature inválida", status_code=401)

        return True

    # ------------------------------------------------------------------
    # Ingestión rápida HTTP 200 + control de duplicados
    # ------------------------------------------------------------------

    @staticmethod
    def build_idempotency_key(payload: dict[str, Any]) -> str:
        notification_id = payload.get("_id")
        if notification_id:
            return f"meli_id:{str(notification_id).strip()}"
        raw = "|".join(
            [
                str(payload.get("user_id") or ""),
                str(payload.get("topic") or ""),
                str(payload.get("resource") or ""),
                str(payload.get("sent") or ""),
            ]
        )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return f"sha256:{digest}"

    async def _enqueue_redis_event(self, event_id: UUID) -> None:
        try:
            redis_client = get_redis_client()
            await redis_client.rpush(self.QUEUE_KEY, str(event_id))
        except Exception as exc:
            logger.debug("Cola Redis no disponible al encolar webhook %s: %s", event_id, exc)

    async def ingest_webhook(
        self,
        db: AsyncSession,
        *,
        payload: dict[str, Any],
        x_signature: str | None = None,
        x_request_id: str | None = None,
        query_data_id: str | None = None,
        raw_body: bytes | None = None,
    ) -> WebhookIngestResult:
        """Valida firma, asegura idempotencia y almacena el evento listo para procesado asíncrono.

        Fix 17 (2026-11-28): se acepta ``raw_body`` (cuerpo crudo tal como
        llegó de MeLi). La verificación HMAC oficial usa el manifiesto
        id/request-id/ts y no el cuerpo, pero el cuerpo crudo se guarda
        como hash SHA-256 en ``headers_meta`` para auditoría y para
        re-verificación futura. Sin este parámetro la llamada con
        ``raw_body=...`` fallaba con TypeError.
        """
        sig_ok = self.verify_signature(
            x_signature=x_signature,
            x_request_id=x_request_id,
            payload=payload,
            query_data_id=query_data_id,
        )

        topic = str(payload.get("topic") or "").strip()
        resource = str(payload.get("resource") or "").strip()
        if not topic or not resource:
            raise MeliAuthException("Payload webhook inválido: se requieren topic y resource", status_code=400)

        idempotency_key = self.build_idempotency_key(payload)
        existing_stmt = select(GrowthMeliWebhookEvent).where(
            GrowthMeliWebhookEvent.idempotency_key == idempotency_key
        )
        existing = (await db.execute(existing_stmt)).scalar_one_or_none()
        if existing is not None:
            return WebhookIngestResult(
                event_id=existing.id,
                status="duplicate",
                duplicate=True,
                signature_verified=existing.signature_verified,
                topic=existing.topic,
            )

        meli_user_id = int(payload["user_id"]) if payload.get("user_id") is not None else None
        application_id = int(payload["application_id"]) if payload.get("application_id") is not None else None
        account: MeliAccount | None = None
        if meli_user_id is not None:
            acct_stmt = select(MeliAccount).where(MeliAccount.meli_user_id == meli_user_id)
            account = (await db.execute(acct_stmt)).scalar_one_or_none()

        now = datetime.now(timezone.utc)
        event = GrowthMeliWebhookEvent(
            company_id=account.company_id if account else None,
            meli_account_id=account.id if account else None,
            notification_id=str(payload["_id"]) if payload.get("_id") else None,
            idempotency_key=idempotency_key,
            meli_user_id=meli_user_id,
            application_id=application_id,
            topic=topic[:64],
            resource=resource[:512],
            attempts_by_meli=int(payload.get("attempts") or 1),
            sent_at=parse_meli_datetime(payload.get("sent")),
            received_at=now,
            signature_verified=sig_ok,
            status="pending",
            payload=payload,
            headers_meta={
                "x_request_id": x_request_id,
                "x_signature_present": bool(x_signature),
                **(
                    {"raw_body_sha256": hashlib.sha256(raw_body).hexdigest()}
                    if raw_body
                    else {}
                ),
            },
        )
        db.add(event)
        await db.flush()

        await self._enqueue_redis_event(event.id)
        return WebhookIngestResult(
            event_id=event.id,
            status="pending",
            duplicate=False,
            signature_verified=sig_ok,
            topic=topic,
        )

    # ------------------------------------------------------------------
    # Procesamiento asíncrono y recuperación de fallos
    # ------------------------------------------------------------------

    async def process_event(self, db: AsyncSession, event_id: UUID) -> dict[str, Any]:
        """Procesa un evento almacenado consultando exclusivamente endpoints GET oficiales."""
        stmt = select(GrowthMeliWebhookEvent).where(GrowthMeliWebhookEvent.id == event_id)
        event = (await db.execute(stmt)).scalar_one_or_none()
        if event is None:
            return {"event_id": str(event_id), "status": "not_found"}

        if event.status == "processed":
            return {"event_id": str(event.id), "status": "already_processed"}

        account: MeliAccount | None = None
        if event.meli_account_id is not None:
            account = (
                await db.execute(select(MeliAccount).where(MeliAccount.id == event.meli_account_id))
            ).scalar_one_or_none()
        elif event.meli_user_id is not None:
            account = (
                await db.execute(select(MeliAccount).where(MeliAccount.meli_user_id == event.meli_user_id))
            ).scalar_one_or_none()
            if account is not None:
                event.meli_account_id = account.id
                event.company_id = account.company_id

        if account is None or not account.is_active:
            event.status = "ignored"
            event.processed_at = datetime.now(timezone.utc)
            event.error_message = "Cuenta de Mercado Libre no vinculada o inactiva"
            await db.flush()
            return {"event_id": str(event.id), "status": "ignored"}

        event.status = "processing"
        await db.flush()

        try:
            async with GrowthMeliAPIClient(
                db=db,
                meli_account_id=account.id,
                company_id=account.company_id,
                auth_service=self.auth_service,
                http_transport=self._http_transport,
            ) as client:
                topic = event.topic.lower()
                resource_id = event.resource.rstrip("/").rsplit("/", 1)[-1]

                if topic in ("orders", "orders_v2"):
                    order_data = await client.get(event.resource, operation="webhook_fetch_order")
                    if isinstance(order_data, dict) and order_data.get("id"):
                        await self.sync_service.upsert_order_payload(db, account=account, order=order_data)
                elif topic in ("items", "prices", "price_suggestion"):
                    item_path = event.resource if event.resource.startswith("/items/") else f"/items/{resource_id}"
                    item_data = await client.get(item_path, operation="webhook_fetch_item")
                    if isinstance(item_data, dict) and item_data.get("id"):
                        await self.sync_service.upsert_listing_payload(db, account=account, item=item_data)
                        await self.sync_service._record_item_prices(db, client, account, str(item_data["id"]))
                elif topic in ("stock-locations", "user-products", "fulfillment"):
                    stock_data = await client.get(event.resource, operation="webhook_fetch_stock")
                    if isinstance(stock_data, dict):
                        db.add(
                            GrowthMeliInventorySnapshot(
                                company_id=account.company_id,
                                meli_account_id=account.id,
                                meli_item_id=resource_id,
                                stock_source=f"webhook_{topic}",
                                available_quantity=int(stock_data.get("available_quantity") or 0),
                                warehouse_details=stock_data,
                                observed_at=datetime.now(timezone.utc),
                            )
                        )
                # Otros topics (questions, payments, shipments, messages) quedan registrados listos para analítica futura.

            event.status = "processed"
            event.processed_at = datetime.now(timezone.utc)
            event.error_message = None
            await db.flush()
            return {"event_id": str(event.id), "status": "processed", "topic": event.topic}
        except Exception as exc:
            now = datetime.now(timezone.utc)
            event.retry_count += 1
            event.error_message = str(exc)[:1000]
            if event.retry_count >= self.MAX_RETRIES:
                event.status = "dead_letter"
                event.next_retry_at = None
            else:
                backoff_s = min(60 * (2 ** event.retry_count), 3600)
                event.status = "failed"
                event.next_retry_at = now + timedelta(seconds=backoff_s)

            db.add(
                GrowthMeliErrorLog(
                    company_id=account.company_id,
                    meli_account_id=account.id,
                    operation="webhook_process",
                    endpoint=event.resource[:256],
                    http_status=getattr(exc, "status_code", None),
                    error_code=getattr(exc, "error_code", "webhook_processing_error"),
                    message=str(exc)[:2000],
                    retryable=event.retry_count < self.MAX_RETRIES,
                    attempt_number=event.retry_count,
                )
            )
            await db.flush()
            return {"event_id": str(event.id), "status": event.status, "error": str(exc)}

    async def recover_missed_or_failed_events(
        self,
        db: AsyncSession,
        *,
        company_id: UUID | None = None,
        meli_account_id: UUID | None = None,
        stale_pending_seconds: int = 120,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Reintenta eventos fallidos/pendientes estancados y ejecuta recuperación incremental de huecos."""
        now = datetime.now(timezone.utc)
        stale_cutoff = now - timedelta(seconds=stale_pending_seconds)

        stmt = select(GrowthMeliWebhookEvent).where(
            or_(
                (GrowthMeliWebhookEvent.status == "failed")
                & (GrowthMeliWebhookEvent.retry_count < self.MAX_RETRIES)
                & (
                    (GrowthMeliWebhookEvent.next_retry_at.is_(None))
                    | (GrowthMeliWebhookEvent.next_retry_at <= now)
                ),
                (GrowthMeliWebhookEvent.status == "pending")
                & (GrowthMeliWebhookEvent.received_at <= stale_cutoff),
            )
        )
        if company_id is not None:
            stmt = stmt.where(GrowthMeliWebhookEvent.company_id == company_id)
        if meli_account_id is not None:
            stmt = stmt.where(GrowthMeliWebhookEvent.meli_account_id == meli_account_id)

        events = list((await db.execute(stmt.order_by(GrowthMeliWebhookEvent.received_at.asc()).limit(limit))).scalars().all())
        reprocessed = 0
        succeeded = 0
        failed = 0

        for ev in events:
            res = await self.process_event(db, ev.id)
            reprocessed += 1
            if res.get("status") == "processed":
                succeeded += 1
            elif res.get("status") in ("failed", "dead_letter"):
                failed += 1

        # Reconciliación incremental de seguridad para cuentas activas (recupera notificaciones perdidas en red)
        gap_syncs: list[dict[str, Any]] = []
        acct_stmt = select(MeliAccount).where(MeliAccount.is_active.is_(True))
        if company_id is not None:
            acct_stmt = acct_stmt.where(MeliAccount.company_id == company_id)
        if meli_account_id is not None:
            acct_stmt = acct_stmt.where(MeliAccount.id == meli_account_id)

        accounts = list((await db.execute(acct_stmt)).scalars().all())
        for acct in accounts:
            sync_res = await self.sync_service.sync_account(
                db,
                company_id=acct.company_id,
                meli_account_id=acct.id,
                resources=["orders", "listings", "prices"],
            )
            gap_syncs.append(
                {
                    "meli_account_id": str(acct.id),
                    "orders_status": sync_res["results"].get("orders", {}).get("status"),
                    "listings_status": sync_res["results"].get("listings", {}).get("status"),
                }
            )

        return {
            "events_reprocessed": reprocessed,
            "events_succeeded": succeeded,
            "events_failed": failed,
            "accounts_reconciled": len(gap_syncs),
            "reconciliation_summary": gap_syncs,
        }
