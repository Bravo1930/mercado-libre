"""Servicio oficial de autenticación OAuth 2.0, cifrado y permisos para MELI GROWTH AI."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator
from urllib.parse import urlencode
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.redis import acquire_distributed_lock
from src.core.security import decrypt_token, encrypt_token
from src.core.ssrf_protection import validate_safe_url
from src.growth.integrations.meli.exceptions import (
    MeliAuthException,
    MeliPermissionDeniedError,
    MeliStateValidationError,
    MeliTokenExpiredException,
)
from src.growth.models.meli_integration import GrowthMeliAccountAuth, GrowthMeliErrorLog
from src.models.meli_account import MeliAccount

logger = logging.getLogger(__name__)

# Locks locales por proceso como respaldo cuando Redis no está activo (ej. modo local/pruebas).
_LOCAL_REFRESH_LOCKS: dict[str, asyncio.Lock] = {}


def _get_local_lock(key: str) -> asyncio.Lock:
    lock = _LOCAL_REFRESH_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _LOCAL_REFRESH_LOCKS[key] = lock
    return lock


@dataclass(frozen=True)
class OAuthStatePayload:
    """Carga útil verificada del parámetro state en OAuth 2.0."""

    company_id: UUID
    user_id: UUID
    nonce: str
    issued_at: datetime
    expires_at: datetime


class GrowthMeliAuthService:
    """Gestiona autorización OAuth 2.0, refresh token single-use y verificación de capacidades."""

    REFRESH_PROACTIVE_LEEWAY_SECONDS = 300
    STATE_DEFAULT_TTL_SECONDS = 600

    def __init__(self, http_transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = get_settings()
        self._http_transport = http_transport

    # ------------------------------------------------------------------
    # Construcción y validación de state (protección CSRF)
    # ------------------------------------------------------------------

    def _state_signing_key(self) -> bytes:
        secret = self.settings.JWT_SECRET_KEY or "growth-meli-dev-state-key"
        return hashlib.sha256(f"growth_meli_oauth_state:{secret}".encode("utf-8")).digest()

    def create_signed_state(
        self,
        company_id: UUID,
        user_id: UUID,
        ttl_seconds: int = STATE_DEFAULT_TTL_SECONDS,
    ) -> str:
        """Genera un parámetro state firmado con HMAC-SHA256 y expiración corta."""
        now = datetime.now(timezone.utc)
        exp = now + timedelta(seconds=ttl_seconds)
        payload = {
            "cid": str(company_id),
            "uid": str(user_id),
            "nonce": secrets.token_urlsafe(16),
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
        }
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        sig = hmac.new(self._state_signing_key(), encoded.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{encoded}.{sig}"

    def verify_signed_state(self, state: str) -> OAuthStatePayload:
        """Valida firma HMAC y expiración del parámetro state."""
        if not state or "." not in state:
            raise MeliStateValidationError("Parámetro state OAuth inválido o mal formado", status_code=400)

        encoded, provided_sig = state.rsplit(".", 1)
        expected_sig = hmac.new(self._state_signing_key(), encoded.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(provided_sig, expected_sig):
            raise MeliStateValidationError("Firma del parámetro state OAuth inválida", status_code=400)

        padding = "=" * (-len(encoded) % 4)
        try:
            raw = base64.urlsafe_b64decode((encoded + padding).encode("ascii"))
            data = json.loads(raw.decode("utf-8"))
            company_id = UUID(data["cid"])
            user_id = UUID(data["uid"])
            nonce = str(data["nonce"])
            iat = datetime.fromtimestamp(int(data["iat"]), tz=timezone.utc)
            exp = datetime.fromtimestamp(int(data["exp"]), tz=timezone.utc)
        except Exception as exc:
            raise MeliStateValidationError("Contenido del state OAuth corrupto", status_code=400) from exc

        if datetime.now(timezone.utc) >= exp:
            raise MeliStateValidationError("El parámetro state OAuth expiró; inicia el flujo nuevamente", status_code=400)

        return OAuthStatePayload(
            company_id=company_id,
            user_id=user_id,
            nonce=nonce,
            issued_at=iat,
            expires_at=exp,
        )

    # ------------------------------------------------------------------
    # URL de autorización OAuth 2.0 (Mercado Libre México - MLM)
    # ------------------------------------------------------------------

    def build_authorization_url(
        self,
        company_id: UUID,
        user_id: UUID,
        *,
        scopes: list[str] | None = None,
        redirect_uri: str | None = None,
        code_challenge: str | None = None,
    ) -> dict[str, Any]:
        """Construye la URL oficial de autorización OAuth 2.0 para Mercado Libre México."""
        if not self.settings.MELI_APP_ID:
            raise MeliAuthException("MELI_APP_ID no está configurado en el entorno", status_code=500)

        target_redirect = redirect_uri or self.settings.MELI_REDIRECT_URI
        if not target_redirect:
            raise MeliAuthException("MELI_REDIRECT_URI no está configurado", status_code=500)

        base_auth = (self.settings.MELI_AUTH_URL or "https://auth.mercadolibre.com.mx").rstrip("/")
        auth_endpoint = base_auth if base_auth.endswith("/authorization") else f"{base_auth}/authorization"

        state = self.create_signed_state(company_id=company_id, user_id=user_id)
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": self.settings.MELI_APP_ID,
            "redirect_uri": target_redirect,
            "state": state,
        }
        if scopes:
            # Aseguramos offline_access si el solicitante envía scopes explícitos.
            normalized_scopes = list(dict.fromkeys([s.strip() for s in scopes if s.strip()]))
            if "offline_access" not in normalized_scopes:
                normalized_scopes.append("offline_access")
            params["scope"] = " ".join(normalized_scopes)

        if code_challenge:
            params["code_challenge"] = code_challenge
            params["code_challenge_method"] = "S256"

        url = f"{auth_endpoint}?{urlencode(params)}"
        return {
            "authorization_url": url,
            "state": state,
            "site_id": self.settings.MELI_SITE_ID or "MLM",
            "redirect_uri": target_redirect,
            "read_only_mode": True,
        }

    # ------------------------------------------------------------------
    # Cliente HTTP interno para endpoints de autenticación (/oauth/token, /users/me)
    # ------------------------------------------------------------------

    def _build_client(self) -> httpx.AsyncClient:
        api_base = (self.settings.MELI_API_BASE_URL or "https://api.mercadolibre.com").rstrip("/")
        validate_safe_url(api_base, resolve_dns=False)
        return httpx.AsyncClient(
            base_url=api_base,
            timeout=httpx.Timeout(20.0),
            trust_env=False,
            transport=self._http_transport,
        )

    @staticmethod
    def _parse_scopes(scope_str: Any) -> list[str]:
        if isinstance(scope_str, list):
            return [str(s).strip() for s in scope_str if str(s).strip()]
        if isinstance(scope_str, str):
            return [s.strip() for s in scope_str.split() if s.strip()]
        return []

    async def _log_auth_error(
        self,
        db: AsyncSession,
        *,
        company_id: UUID | None,
        meli_account_id: UUID | None,
        operation: str,
        endpoint: str,
        http_status: int | None,
        error_code: str | None,
        message: str,
        retryable: bool = False,
    ) -> None:
        db.add(
            GrowthMeliErrorLog(
                company_id=company_id,
                meli_account_id=meli_account_id,
                operation=operation,
                endpoint=endpoint,
                http_status=http_status,
                error_code=error_code,
                message=message[:2000],
                retryable=retryable,
                attempt_number=1,
            )
        )

    # ------------------------------------------------------------------
    # Intercambio de código y conexión segura de cuenta
    # ------------------------------------------------------------------

    async def exchange_code_and_connect(
        self,
        db: AsyncSession,
        *,
        code: str,
        state: str,
        redirect_uri: str | None = None,
        code_verifier: str | None = None,
    ) -> tuple[MeliAccount, GrowthMeliAccountAuth]:
        """Intercambia el code OAuth por tokens, consulta /users/me y guarda credenciales cifradas."""
        state_payload = self.verify_signed_state(state)

        if not self.settings.MELI_APP_ID or not self.settings.MELI_CLIENT_SECRET:
            raise MeliAuthException("Credenciales MELI_APP_ID / MELI_CLIENT_SECRET no configuradas", status_code=500)

        target_redirect = redirect_uri or self.settings.MELI_REDIRECT_URI
        form_data = {
            "grant_type": "authorization_code",
            "client_id": self.settings.MELI_APP_ID,
            "client_secret": self.settings.MELI_CLIENT_SECRET,
            "code": code,
            "redirect_uri": target_redirect,
        }
        if code_verifier:
            form_data["code_verifier"] = code_verifier

        async with self._build_client() as client:
            token_resp = await client.post(
                "/oauth/token",
                data=form_data,
                headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            )
            if token_resp.status_code >= 400:
                body = self._safe_json(token_resp)
                err_code = str(body.get("error") or "oauth_exchange_failed")
                err_msg = str(body.get("message") or body.get("error_description") or "Error al intercambiar código OAuth")
                await self._log_auth_error(
                    db,
                    company_id=state_payload.company_id,
                    meli_account_id=None,
                    operation="oauth_exchange",
                    endpoint="/oauth/token",
                    http_status=token_resp.status_code,
                    error_code=err_code,
                    message=err_msg,
                )
                await db.flush()
                raise MeliAuthException(err_msg, status_code=token_resp.status_code, error_code=err_code)

            token_data = token_resp.json()
            access_token = str(token_data.get("access_token") or "")
            refresh_token = str(token_data.get("refresh_token") or "")
            if not access_token:
                raise MeliAuthException("Mercado Libre no devolvió access_token", status_code=502)
            if not refresh_token:
                raise MeliAuthException(
                    "Mercado Libre no devolvió refresh_token; verifica el scope 'offline_access' en DevCenter",
                    status_code=400,
                    error_code="missing_refresh_token",
                )

            expires_in = int(token_data.get("expires_in") or 21600)
            granted_scopes = self._parse_scopes(token_data.get("scope"))

            me_resp = await client.get(
                "/users/me",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            if me_resp.status_code >= 400:
                body = self._safe_json(me_resp)
                raise MeliAuthException(
                    str(body.get("message") or "No se pudo verificar el usuario vendedor con /users/me"),
                    status_code=me_resp.status_code,
                    error_code=str(body.get("error") or "users_me_failed"),
                )
            me_data = me_resp.json()

        meli_user_id = int(me_data["id"])
        nickname = str(me_data.get("nickname") or f"seller_{meli_user_id}")
        site_id = str(me_data.get("site_id") or self.settings.MELI_SITE_ID or "MLM")
        now = datetime.now(timezone.utc)
        token_expires_at = now + timedelta(seconds=expires_in)

        existing_stmt = select(MeliAccount).where(MeliAccount.meli_user_id == meli_user_id)
        account = (await db.execute(existing_stmt)).scalar_one_or_none()

        if account is not None and account.company_id != state_payload.company_id:
            raise MeliPermissionDeniedError(
                "Esta cuenta de Mercado Libre ya está vinculada a otra empresa en el sistema",
                status_code=409,
                error_code="meli_account_belongs_to_another_company",
            )

        access_enc = encrypt_token(access_token)
        refresh_enc = encrypt_token(refresh_token)

        if account is None:
            account = MeliAccount(
                company_id=state_payload.company_id,
                meli_user_id=meli_user_id,
                nickname=nickname,
                site_id=site_id,
                access_token_enc=access_enc,
                refresh_token_enc=refresh_enc,
                token_expires_at=token_expires_at,
                is_active=True,
                sync_orders=True,
                sync_stock=True,
                sync_prices=True,
            )
            db.add(account)
            await db.flush()
        else:
            account.nickname = nickname
            account.site_id = site_id
            account.access_token_enc = access_enc
            account.refresh_token_enc = refresh_enc
            account.token_expires_at = token_expires_at
            account.is_active = True

        auth_stmt = select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.meli_account_id == account.id)
        auth_record = (await db.execute(auth_stmt)).scalar_one_or_none()

        reputation = me_data.get("seller_reputation") or {}
        safe_profile = {
            "id": meli_user_id,
            "nickname": nickname,
            "site_id": site_id,
            "country_id": me_data.get("country_id"),
            "user_type": me_data.get("user_type"),
            "tags": me_data.get("tags") or [],
            "seller_experience": me_data.get("seller_experience"),
        }

        if auth_record is None:
            auth_record = GrowthMeliAccountAuth(
                company_id=state_payload.company_id,
                meli_account_id=account.id,
                meli_user_id=meli_user_id,
                site_id=site_id,
                granted_scopes=granted_scopes,
                auth_status="authorized",
                read_only_mode=True,
                can_read_seller=True,
                seller_level_id=reputation.get("level_id"),
                power_seller_status=reputation.get("power_seller_status"),
                seller_profile=safe_profile,
                last_token_refresh_at=now,
            )
            db.add(auth_record)
        else:
            auth_record.meli_user_id = meli_user_id
            auth_record.site_id = site_id
            auth_record.granted_scopes = granted_scopes
            auth_record.auth_status = "authorized"
            auth_record.read_only_mode = True
            auth_record.can_read_seller = True
            auth_record.seller_level_id = reputation.get("level_id")
            auth_record.power_seller_status = reputation.get("power_seller_status")
            auth_record.seller_profile = safe_profile
            auth_record.last_token_refresh_at = now
            auth_record.last_error_code = None
            auth_record.last_error_message = None

        await db.flush()
        logger.info(
            "Cuenta Mercado Libre conectada en modo solo lectura",
            extra={"meli_user_id": meli_user_id, "site_id": site_id, "company_id": str(state_payload.company_id)},
        )
        return account, auth_record

    # ------------------------------------------------------------------
    # Lock distribuido + renovación single-use de refresh_token
    # ------------------------------------------------------------------

    @asynccontextmanager
    async def _refresh_lock(self, meli_account_id: UUID) -> AsyncIterator[None]:
        key = f"growth_meli_refresh:{meli_account_id}"
        local_lock = _get_local_lock(key)
        async with local_lock:
            distributed_cm = None
            entered = False
            try:
                distributed_cm = acquire_distributed_lock(key, timeout_seconds=15, blocking_timeout=8)
                await distributed_cm.__aenter__()
                entered = True
            except Exception as exc:
                # Si Redis no está disponible localmente, continuamos con el lock local sin ocultar errores de negocio.
                logger.debug("Lock distribuido Redis no disponible para %s, usando lock local: %s", key, exc)
            try:
                yield
            finally:
                if entered and distributed_cm is not None:
                    try:
                        await distributed_cm.__aexit__(None, None, None)
                    except Exception:
                        pass

    @staticmethod
    def _is_token_expiring(expires_at: datetime | None, leeway_seconds: int) -> bool:
        if expires_at is None:
            return True
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) + timedelta(seconds=leeway_seconds) >= expires_at

    async def get_valid_access_token(
        self,
        db: AsyncSession,
        meli_account_id: UUID,
        *,
        force_refresh: bool = False,
        failed_access_token: str | None = None,
    ) -> str:
        """Devuelve un access_token vigente, renovándolo automáticamente bajo lock si está próximo a expirar."""
        stmt = select(MeliAccount).where(MeliAccount.id == meli_account_id, MeliAccount.is_active.is_(True))
        account = (await db.execute(stmt)).scalar_one_or_none()
        if account is None:
            raise MeliAuthException("Cuenta de Mercado Libre no encontrada o inactiva", status_code=404)

        if (
            not force_refresh
            and failed_access_token is None
            and not self._is_token_expiring(account.token_expires_at, self.REFRESH_PROACTIVE_LEEWAY_SECONDS)
        ):
            return decrypt_token(account.access_token_enc)

        return await self.refresh_account_token(
            db,
            meli_account_id=meli_account_id,
            force_refresh=force_refresh,
            failed_access_token=failed_access_token,
        )

    async def refresh_account_token(
        self,
        db: AsyncSession,
        meli_account_id: UUID,
        *,
        force_refresh: bool = True,
        failed_access_token: str | None = None,
    ) -> str:
        """Renueva el access_token rotando el refresh_token de un solo uso de forma atómica."""
        async with self._refresh_lock(meli_account_id):
            stmt = (
                select(MeliAccount)
                .where(MeliAccount.id == meli_account_id)
                .execution_options(populate_existing=True)
            )
            account = (await db.execute(stmt)).scalar_one_or_none()
            if account is None or not account.is_active:
                raise MeliAuthException("Cuenta de Mercado Libre no encontrada o inactiva", status_code=404)

            current_access_token = decrypt_token(account.access_token_enc)
            # Doble verificación tras adquirir el lock: otro worker pudo haber renovado recién.
            if failed_access_token is not None and current_access_token and current_access_token != failed_access_token:
                return current_access_token
            if (
                not force_refresh
                and failed_access_token is None
                and not self._is_token_expiring(account.token_expires_at, self.REFRESH_PROACTIVE_LEEWAY_SECONDS)
            ):
                return current_access_token

            current_refresh_token = decrypt_token(account.refresh_token_enc)
            if not current_refresh_token:
                raise MeliTokenExpiredException(
                    "No existe refresh_token registrado para renovar la sesión",
                )

            if not self.settings.MELI_APP_ID or not self.settings.MELI_CLIENT_SECRET:
                raise MeliAuthException("Credenciales MELI_APP_ID / MELI_CLIENT_SECRET no configuradas", status_code=500)

            async with self._build_client() as client:
                resp = await client.post(
                    "/oauth/token",
                    data={
                        "grant_type": "refresh_token",
                        "client_id": self.settings.MELI_APP_ID,
                        "client_secret": self.settings.MELI_CLIENT_SECRET,
                        "refresh_token": current_refresh_token,
                    },
                    headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
                )

            auth_stmt = select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.meli_account_id == account.id)
            auth_record = (await db.execute(auth_stmt)).scalar_one_or_none()

            if resp.status_code >= 400:
                body = self._safe_json(resp)
                err_code = str(body.get("error") or "token_refresh_failed")
                err_msg = str(body.get("message") or body.get("error_description") or "Fallo al renovar token OAuth")
                if auth_record is not None:
                    auth_record.auth_status = "refresh_failed"
                    auth_record.last_error_code = err_code
                    auth_record.last_error_message = err_msg[:1000]
                await self._log_auth_error(
                    db,
                    company_id=account.company_id,
                    meli_account_id=account.id,
                    operation="oauth_refresh",
                    endpoint="/oauth/token",
                    http_status=resp.status_code,
                    error_code=err_code,
                    message=err_msg,
                    retryable=resp.status_code >= 500,
                )
                await db.flush()
                raise MeliTokenExpiredException(err_msg)

            payload = resp.json()
            new_access_token = str(payload.get("access_token") or "")
            new_refresh_token = str(payload.get("refresh_token") or current_refresh_token)
            if not new_access_token:
                raise MeliTokenExpiredException("Mercado Libre no devolvió access_token al renovar")

            expires_in = int(payload.get("expires_in") or 21600)
            now = datetime.now(timezone.utc)
            account.access_token_enc = encrypt_token(new_access_token)
            account.refresh_token_enc = encrypt_token(new_refresh_token)
            account.token_expires_at = now + timedelta(seconds=expires_in)

            if auth_record is not None:
                scopes = self._parse_scopes(payload.get("scope"))
                if scopes:
                    auth_record.granted_scopes = scopes
                auth_record.auth_status = "authorized"
                auth_record.last_token_refresh_at = now
                auth_record.last_error_code = None
                auth_record.last_error_message = None

            # Confirmamos el nuevo refresh_token single-use antes de liberar el lock distribuido.
            await db.commit()
            logger.info("Access token renovado correctamente para cuenta %s", account.id)
            return new_access_token

    # ------------------------------------------------------------------
    # Diagnóstico real de permisos y endpoints disponibles
    # ------------------------------------------------------------------

    async def check_account_capabilities(
        self,
        db: AsyncSession,
        meli_account_id: UUID,
    ) -> GrowthMeliAccountAuth:
        """Verifica en modo solo lectura qué recursos oficiales están autorizados para la cuenta."""
        stmt = select(MeliAccount).where(MeliAccount.id == meli_account_id)
        account = (await db.execute(stmt)).scalar_one_or_none()
        if account is None:
            raise MeliAuthException("Cuenta de Mercado Libre no encontrada", status_code=404)

        auth_stmt = select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.meli_account_id == account.id)
        auth_record = (await db.execute(auth_stmt)).scalar_one_or_none()
        if auth_record is None:
            auth_record = GrowthMeliAccountAuth(
                company_id=account.company_id,
                meli_account_id=account.id,
                meli_user_id=account.meli_user_id,
                site_id=account.site_id,
                granted_scopes=[],
                auth_status="authorized",
                read_only_mode=True,
            )
            db.add(auth_record)
            await db.flush()

        token = await self.get_valid_access_token(db, account.id)
        now = datetime.now(timezone.utc)

        async with self._build_client() as client:
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

            # 1. Seller /users/me
            me_resp = await client.get("/users/me", headers=headers)
            auth_record.can_read_seller = me_resp.status_code == 200
            if me_resp.status_code == 200:
                me_data = me_resp.json()
                reputation = me_data.get("seller_reputation") or {}
                auth_record.seller_level_id = reputation.get("level_id")
                auth_record.power_seller_status = reputation.get("power_seller_status")

            # 2. Listings
            items_resp = await client.get(
                f"/users/{account.meli_user_id}/items/search",
                params={"limit": 1, "offset": 0},
                headers=headers,
            )
            auth_record.can_read_items = items_resp.status_code == 200
            first_item_id: str | None = None
            if items_resp.status_code == 200:
                results = items_resp.json().get("results") or []
                if results:
                    first_item_id = str(results[0])

            # 3. Prices & Visits & Inventory (si existe al menos 1 publicación)
            if first_item_id:
                prices_resp = await client.get(f"/items/{first_item_id}/prices", headers=headers)
                auth_record.can_read_prices = prices_resp.status_code in (200, 404)

                visits_resp = await client.get("/visits/items", params={"ids": first_item_id}, headers=headers)
                auth_record.can_read_visits = visits_resp.status_code == 200

                item_detail_resp = await client.get(f"/items/{first_item_id}", headers=headers)
                if item_detail_resp.status_code == 200:
                    up_id = item_detail_resp.json().get("user_product_id")
                    if up_id:
                        up_stock = await client.get(f"/user-products/{up_id}/stock", headers=headers)
                        auth_record.can_read_inventory = up_stock.status_code in (200, 404)
                    else:
                        auth_record.can_read_inventory = True
            else:
                auth_record.can_read_inventory = auth_record.can_read_items

            # 4. Orders
            orders_resp = await client.get(
                "/orders/search",
                params={"seller": account.meli_user_id, "limit": 1},
                headers=headers,
            )
            auth_record.can_read_orders = orders_resp.status_code == 200

            # 5. Fulfillment Stock (Full)
            full_resp = await client.get(
                "/stock/fulfillment/operations/search",
                params={"seller_id": account.meli_user_id, "limit": 1},
                headers=headers,
            )
            auth_record.can_read_fulfillment = full_resp.status_code == 200

            # 6. Promotions
            promo_resp = await client.get(
                f"/seller-promotions/users/{account.meli_user_id}",
                params={"app_version": "v2", "limit": 1},
                headers=headers,
            )
            auth_record.can_read_promotions = promo_resp.status_code in (200, 404)

            # 7. Advertising (Product Ads) con Api-Version: 1
            ads_resp = await client.get(
                "/advertising/advertisers",
                params={"product_id": "PADS"},
                headers={**headers, "Api-Version": "1"},
            )
            if ads_resp.status_code == 200:
                advertisers = ads_resp.json().get("advertisers") or []
                if advertisers:
                    auth_record.can_read_ads = True
                    auth_record.advertiser_id = int(advertisers[0]["advertiser_id"])
                else:
                    auth_record.can_read_ads = False
                    auth_record.advertiser_id = None
            else:
                auth_record.can_read_ads = False
                auth_record.advertiser_id = None

        auth_record.last_capability_check_at = now
        await db.flush()
        return auth_record

    @staticmethod
    def _safe_json(resp: httpx.Response) -> dict[str, Any]:
        try:
            data = resp.json()
            return data if isinstance(data, dict) else {"raw": data}
        except Exception:
            return {"message": resp.text[:500]}
