"""Pruebas de integración de MELI GROWTH AI con APIs oficiales de Mercado Libre México."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.core.config import get_settings
from src.core.database import get_db
from src.core.security import create_access_token, decrypt_token, encrypt_token, hash_password
from src.growth.api.meli_integration import (
    get_auth_service,
    get_sync_service,
    get_webhook_service,
)
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.client import GrowthMeliAPIClient
from src.growth.integrations.meli.exceptions import (
    MeliReadOnlyViolationError,
    MeliStateValidationError,
)
from src.growth.integrations.meli.sync import GrowthMeliSyncService
from src.growth.integrations.meli.webhooks import GrowthMeliWebhookService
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
    GrowthMeliWebhookEvent,
)
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession

MELI_USER_ID_64 = 9007199254740991  # > 32-bit int
MELI_ORDER_ID_64 = 922337203685477001


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    """Crea una base SQLite temporal aislada por prueba sin tocar la BD de desarrollo."""
    db_file = tmp_path / "growth_meli_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_company_and_user(
    db: AsyncSession,
    *,
    suffix: str,
) -> tuple[Tenant, Company, User, CompanyUser]:
    tenant = Tenant(name=f"Tenant {suffix}", slug=f"tenant-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()

    company = Company(
        tenant_id=tenant.id,
        legal_name=f"Empresa {suffix} SA de CV",
        rfc=f"EMP{uuid4().hex[:9].upper()}"[:13],
    )
    db.add(company)

    user = User(
        email=f"user-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("StrongPass123!"),
        full_name=f"Usuario {suffix}",
        role="admin",
        is_superuser=False,
    )
    db.add(user)
    await db.flush()

    company_user = CompanyUser(company_id=company.id, user_id=user.id, role="company_admin")
    db.add(company_user)
    await db.flush()
    return tenant, company, user, company_user


def _configure_meli_settings(monkeypatch: pytest.MonkeyPatch, secret: str = "super_meli_secret_test") -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "MELI_APP_ID", "1234567890123456")
    monkeypatch.setattr(settings, "MELI_CLIENT_SECRET", secret)
    monkeypatch.setattr(settings, "MELI_REDIRECT_URI", "https://app.example.com/api/v1/growth/meli/oauth/callback")
    monkeypatch.setattr(settings, "MELI_API_BASE_URL", "https://api.mercadolibre.com")
    monkeypatch.setattr(settings, "MELI_AUTH_URL", "https://auth.mercadolibre.com.mx")
    monkeypatch.setattr(settings, "MELI_SITE_ID", "MLM")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_for_oauth_state_32chars")


# ----------------------------------------------------------------------
# 1. OAuth 2.0, state firmado anti-CSRF y cifrado de tokens
# ----------------------------------------------------------------------


async def test_oauth_flow_signed_state_and_encrypted_tokens(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_meli_settings(monkeypatch)
    captured_requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append((request.method, request.url.path))
        if request.url.path == "/oauth/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "APP_USR-plain-access-secret-123",
                    "refresh_token": "TG-plain-refresh-secret-456",
                    "expires_in": 21600,
                    "user_id": MELI_USER_ID_64,
                    "scope": "read offline_access advertising/product_ads",
                },
            )
        if request.url.path == "/users/me":
            assert request.headers["Authorization"] == "Bearer APP_USR-plain-access-secret-123"
            return httpx.Response(
                200,
                json={
                    "id": MELI_USER_ID_64,
                    "nickname": "TIENDA_GROWTH_MLM",
                    "site_id": "MLM",
                    "country_id": "MX",
                    "user_type": "normal",
                    "seller_reputation": {"level_id": "5_green", "power_seller_status": "platinum"},
                },
            )
        return httpx.Response(404, json={"error": "not_found"})

    auth_service = GrowthMeliAuthService(http_transport=httpx.MockTransport(handler))

    async with db_session_factory() as db:
        _, company, user, _ = await _seed_company_and_user(db, suffix="oauth")
        auth_info = auth_service.build_authorization_url(
            company_id=company.id,
            user_id=user.id,
            scopes=["read", "advertising/product_ads"],
        )

        parsed = urlparse(auth_info["authorization_url"])
        qs = parse_qs(parsed.query)
        assert parsed.netloc == "auth.mercadolibre.com.mx"
        assert parsed.path == "/authorization"
        assert qs["client_id"] == ["1234567890123456"]
        assert "offline_access" in qs["scope"][0]

        # Manipular state debe fallar con MeliStateValidationError
        with pytest.raises(MeliStateValidationError):
            await auth_service.exchange_code_and_connect(
                db,
                code="TG-code-123",
                state=auth_info["state"] + "tampered",
            )

        account, auth_rec = await auth_service.exchange_code_and_connect(
            db,
            code="TG-code-123",
            state=auth_info["state"],
        )
        await db.commit()

        assert account.meli_user_id == MELI_USER_ID_64
        assert account.site_id == "MLM"
        assert account.nickname == "TIENDA_GROWTH_MLM"
        # Nunca texto plano en BD
        assert "APP_USR-plain-access-secret-123" not in account.access_token_enc
        assert "TG-plain-refresh-secret-456" not in account.refresh_token_enc
        assert decrypt_token(account.access_token_enc) == "APP_USR-plain-access-secret-123"
        assert decrypt_token(account.refresh_token_enc) == "TG-plain-refresh-secret-456"

        assert auth_rec.read_only_mode is True
        assert auth_rec.auth_status == "authorized"
        assert auth_rec.seller_level_id == "5_green"
        assert "advertising/product_ads" in auth_rec.granted_scopes


# ----------------------------------------------------------------------
# 2. Rotación atómica de refresh_token (single-use) bajo concurrencia
# ----------------------------------------------------------------------


async def test_concurrent_refresh_token_rotates_once_under_lock(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_meli_settings(monkeypatch)
    refresh_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal refresh_calls
        if request.url.path == "/oauth/token":
            refresh_calls += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"APP_USR-new-token-{refresh_calls}",
                    "refresh_token": f"TG-new-refresh-{refresh_calls}",
                    "expires_in": 21600,
                    "scope": "read offline_access",
                },
            )
        return httpx.Response(404)

    auth_service = GrowthMeliAuthService(http_transport=httpx.MockTransport(handler))

    async with db_session_factory() as db:
        _, company, _, _ = await _seed_company_and_user(db, suffix="refresh")
        account = MeliAccount(
            company_id=company.id,
            meli_user_id=MELI_USER_ID_64 + 1,
            nickname="SELLER_ROTATE",
            site_id="MLM",
            access_token_enc=encrypt_token("APP_USR-expired"),
            refresh_token_enc=encrypt_token("TG-single-use-1"),
            token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=2),
            is_active=True,
        )
        db.add(account)
        await db.flush()
        db.add(
            GrowthMeliAccountAuth(
                company_id=company.id,
                meli_account_id=account.id,
                meli_user_id=account.meli_user_id,
                site_id="MLM",
                granted_scopes=["read", "offline_access"],
                auth_status="authorized",
                read_only_mode=True,
            )
        )
        await db.commit()
        account_id = account.id

    async def worker() -> str:
        async with db_session_factory() as session:
            tok = await auth_service.get_valid_access_token(session, account_id)
            await session.commit()
            return tok

    tokens = await asyncio.gather(*(worker() for _ in range(5)))
    assert refresh_calls == 1
    assert tokens == ["APP_USR-new-token-1"] * 5

    async with db_session_factory() as verify_db:
        acct = (await verify_db.execute(select(MeliAccount).where(MeliAccount.id == account_id))).scalar_one()
        assert decrypt_token(acct.refresh_token_enc) == "TG-new-refresh-1"


# ----------------------------------------------------------------------
# 3. Solo lectura estricto, auto-refresh en 401 y reintento ante 429
# ----------------------------------------------------------------------


async def test_client_read_only_guard_and_401_429_recovery(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_meli_settings(monkeypatch)
    attempts = {"users_me": 0, "refresh": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            attempts["refresh"] += 1
            return httpx.Response(
                200,
                json={
                    "access_token": "APP_USR-fresh-after-401",
                    "refresh_token": "TG-rotated-after-401",
                    "expires_in": 21600,
                },
            )
        if request.url.path == "/users/me":
            attempts["users_me"] += 1
            if attempts["users_me"] == 1:
                return httpx.Response(401, json={"error": "unauthorized", "message": "invalid_token"})
            if attempts["users_me"] == 2:
                return httpx.Response(
                    429,
                    headers={"Retry-After": "0.05", "x-ratelimit-remaining": "0"},
                    json={"error": "too_many_requests"},
                )
            return httpx.Response(
                200,
                headers={"x-ratelimit-limit": "1000", "x-ratelimit-remaining": "998"},
                json={"id": MELI_USER_ID_64, "nickname": "MLM_OK", "site_id": "MLM"},
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    auth_service = GrowthMeliAuthService(http_transport=transport)

    async with db_session_factory() as db:
        _, company, _, _ = await _seed_company_and_user(db, suffix="ro")
        account = MeliAccount(
            company_id=company.id,
            meli_user_id=MELI_USER_ID_64 + 2,
            nickname="MLM_OK",
            site_id="MLM",
            access_token_enc=encrypt_token("APP_USR-stale"),
            refresh_token_enc=encrypt_token("TG-refresh-old"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(account)
        await db.flush()

        async with GrowthMeliAPIClient(
            db=db,
            meli_account_id=account.id,
            company_id=company.id,
            auth_service=auth_service,
            http_transport=transport,
            base_backoff_seconds=0.01,
        ) as client:
            for forbidden_method in ("POST", "PUT", "PATCH", "DELETE"):
                with pytest.raises(MeliReadOnlyViolationError):
                    await client.get("/items/MLM123", method=forbidden_method)

            me = await client.get_seller_info()
            assert me["nickname"] == "MLM_OK"
            assert client.rate_limit.remaining == 998
            assert attempts == {"users_me": 3, "refresh": 1}

        err_count = (
            await db.execute(select(func.count(GrowthMeliErrorLog.id)).where(GrowthMeliErrorLog.meli_account_id == account.id))
        ).scalar_one()
        assert err_count >= 1


# ----------------------------------------------------------------------
# 4. Sincronización incremental completa, paginación y control de duplicados
# ----------------------------------------------------------------------


async def test_incremental_sync_pagination_64bit_and_no_duplicates(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_meli_settings(monkeypatch)
    seller_id = MELI_USER_ID_64 + 10
    write_methods_called: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            write_methods_called.append(f"{request.method} {request.url.path}")

        path = request.url.path
        if path == "/users/me":
            return httpx.Response(
                200,
                json={
                    "id": seller_id,
                    "nickname": "SELLER_MX",
                    "site_id": "MLM",
                    "seller_reputation": {"level_id": "5_green", "power_seller_status": "gold"},
                },
            )
        if path == f"/users/{seller_id}/items/search":
            offset = int(request.url.params.get("offset", "0"))
            if offset == 0:
                return httpx.Response(200, json={"paging": {"total": 2, "limit": 50, "offset": 0}, "results": ["MLM1001", "MLM1002"]})
            return httpx.Response(200, json={"paging": {"total": 2, "limit": 50, "offset": offset}, "results": []})
        if path == "/items":
            return httpx.Response(
                200,
                json=[
                    {
                        "code": 200,
                        "body": {
                            "id": "MLM1001",
                            "seller_id": seller_id,
                            "title": "Audífonos Pro",
                            "category_id": "MLM1051",
                            "user_product_id": "MLMU1001",
                            "listing_type_id": "gold_pro",
                            "status": "active",
                            "currency_id": "MXN",
                            "price": 1299.50,
                            "available_quantity": 15,
                            "sold_quantity": 40,
                            "shipping": {"logistic_type": "fulfillment", "free_shipping": True},
                            "date_created": "2026-10-01T12:00:00.000-00:00",
                            "last_updated": "2026-11-27T18:00:00.000-00:00",
                        },
                    },
                    {
                        "code": 200,
                        "body": {
                            "id": "MLM1002",
                            "seller_id": seller_id,
                            "title": "Cable USB-C",
                            "category_id": "MLM1052",
                            "listing_type_id": "gold_special",
                            "status": "active",
                            "currency_id": "MXN",
                            "price": 199.00,
                            "available_quantity": 80,
                            "sold_quantity": 120,
                            "shipping": {"logistic_type": "xd_drop_off", "free_shipping": False},
                            "date_created": "2026-10-02T12:00:00.000-00:00",
                            "last_updated": "2026-11-27T19:00:00.000-00:00",
                        },
                    },
                ],
            )
        if path == "/items/MLM1001/prices":
            return httpx.Response(200, json={"id": "MLM1001", "prices": [{"id": "p1", "type": "promotion", "amount": 1299.50, "regular_amount": 1499.00, "currency_id": "MXN"}]})
        if path == "/items/MLM1002/prices":
            return httpx.Response(200, json={"id": "MLM1002", "prices": [{"id": "p2", "type": "standard", "amount": 199.00, "currency_id": "MXN"}]})
        if path == "/user-products/MLMU1001/stock":
            return httpx.Response(200, json={"locations": [{"type": "meli_facility", "quantity": 12}, {"type": "selling_address", "quantity": 3}]})
        if path == "/stock/fulfillment/operations/search":
            return httpx.Response(200, json={"results": [{"inventory_id": "INV99", "item_id": "MLM1001", "result": {"available_quantity": 12, "not_available_quantity": 1}}]})
        if path == "/orders/search":
            return httpx.Response(
                200,
                json={
                    "paging": {"total": 1, "limit": 50, "offset": 0},
                    "results": [
                        {
                            "id": MELI_ORDER_ID_64,
                            "pack_id": 922337203685477999,
                            "status": "paid",
                            "currency_id": "MXN",
                            "total_amount": 1299.50,
                            "paid_amount": 1299.50,
                            "buyer": {"id": 9007199254748888},
                            "shipping": {"id": 9007199254747777},
                            "order_items": [{"item": {"id": "MLM1001", "title": "Audífonos Pro", "variation_id": 9007199254746666}, "quantity": 1, "unit_price": 1299.50, "sale_fee": 195.00}],
                            "payments": [{"id": 9007199254745555, "status": "approved", "total_paid_amount": 1299.50}],
                            "date_created": "2026-11-27T17:00:00.000-00:00",
                            "last_updated": "2026-11-27T17:15:00.000-00:00",
                        }
                    ],
                },
            )
        if path == "/visits/items":
            return httpx.Response(200, json={"MLM1001": 420, "MLM1002": 185})
        if path == f"/seller-promotions/users/{seller_id}":
            return httpx.Response(200, json={"results": [{"id": "P-MLM-1", "type": "DEAL", "name": "Oferta Relámpago", "status": "started"}]})
        if path == "/seller-promotions/promotions/P-MLM-1/items":
            return httpx.Response(200, json={"paging": {"total": 1}, "results": [{"id": "MLM1001", "status": "started"}]})
        if path == "/advertising/advertisers":
            assert request.headers.get("Api-Version") == "1"
            return httpx.Response(200, json={"advertisers": [{"advertiser_id": 9007199254743333, "site_id": "MLM"}]})
        if path == "/advertising/advertisers/9007199254743333/product_ads/campaigns/search":
            assert request.headers.get("Api-Version") == "1"
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 9007199254742222,
                            "name": "Campaña Pro",
                            "status": "active",
                            "budget": 500.00,
                            "currency_id": "MXN",
                            "acos_target": 15.0,
                            "metrics": {"clicks": 90, "prints": 4000, "cost": 320.50, "direct_amount": 2599.00, "indirect_amount": 0.0, "acos": 12.33},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    sync_service = GrowthMeliSyncService(http_transport=transport)

    async with db_session_factory() as db:
        _, company, _, _ = await _seed_company_and_user(db, suffix="sync")
        account = MeliAccount(
            company_id=company.id,
            meli_user_id=seller_id,
            nickname="TEMP",
            site_id="MLM",
            access_token_enc=encrypt_token("APP_USR-valid"),
            refresh_token_enc=encrypt_token("TG-valid"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=4),
            is_active=True,
        )
        db.add(account)
        await db.flush()

        # Primera ejecución
        res1 = await sync_service.sync_account(db, company_id=company.id, meli_account_id=account.id)
        # Segunda ejecución incremental (debe actualizar sin duplicar registros únicos)
        res2 = await sync_service.sync_account(db, company_id=company.id, meli_account_id=account.id)
        await db.commit()

        assert write_methods_called == []
        assert res1["results"]["listings"]["items_synced"] == 2
        assert res2["results"]["orders"]["status"] == "completed"

        listings_cnt = (await db.execute(select(func.count(GrowthMeliListing.id)))).scalar_one()
        orders = (await db.execute(select(GrowthMeliOrderSnapshot))).scalars().all()
        visits_cnt = (await db.execute(select(func.count(GrowthMeliVisitMetric.id)))).scalar_one()
        promos_cnt = (await db.execute(select(func.count(GrowthMeliPromotionSnapshot.id)))).scalar_one()
        ads_rows = (await db.execute(select(GrowthMeliAdsSnapshot))).scalars().all()
        cursors = (await db.execute(select(GrowthMeliSyncCursor))).scalars().all()
        inv_cnt = (await db.execute(select(func.count(GrowthMeliInventorySnapshot.id)))).scalar_one()
        prices_cnt = (await db.execute(select(func.count(GrowthMeliPriceSnapshot.id)))).scalar_one()

        assert listings_cnt == 2
        assert len(orders) == 1
        assert orders[0].meli_order_id == MELI_ORDER_ID_64
        assert orders[0].total_amount == Decimal("1299.50")
        assert visits_cnt == 2
        assert promos_cnt == 1
        assert len(ads_rows) == 1
        assert ads_rows[0].advertiser_id == 9007199254743333
        assert inv_cnt >= 2
        assert prices_cnt >= 2
        assert len(cursors) >= 7


# ----------------------------------------------------------------------
# 5. Manejo real de falta de permisos (403/404 sin inventar datos)
# ----------------------------------------------------------------------


async def test_missing_permissions_for_ads_fulfillment_and_visits_never_fakes_data(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_meli_settings(monkeypatch)
    seller_id = MELI_USER_ID_64 + 20

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/users/me":
            return httpx.Response(200, json={"id": seller_id, "nickname": "LIMITED_SELLER", "site_id": "MLM"})
        if path == f"/users/{seller_id}/items/search":
            return httpx.Response(200, json={"paging": {"total": 1}, "results": ["MLM999"]})
        if path == "/items":
            return httpx.Response(200, json=[{"code": 200, "body": {"id": "MLM999", "seller_id": seller_id, "title": "Solo Base", "status": "active", "currency_id": "MXN", "price": 100.0, "available_quantity": 5}}])
        if path == "/items/MLM999":
            return httpx.Response(200, json={"id": "MLM999", "available_quantity": 5})
        if path == "/items/MLM999/prices":
            return httpx.Response(200, json={"id": "MLM999", "prices": []})
        if path == "/orders/search":
            return httpx.Response(200, json={"paging": {"total": 0}, "results": []})
        if path in ("/visits/items", "/stock/fulfillment/operations/search", "/advertising/advertisers"):
            return httpx.Response(403, json={"error": "insufficient_scope", "message": "Missing required scope"})
        if path == f"/seller-promotions/users/{seller_id}":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    auth_service = GrowthMeliAuthService(http_transport=transport)
    sync_service = GrowthMeliSyncService(auth_service=auth_service, http_transport=transport)

    async with db_session_factory() as db:
        _, company, _, _ = await _seed_company_and_user(db, suffix="noscope")
        account = MeliAccount(
            company_id=company.id,
            meli_user_id=seller_id,
            nickname="LIMITED_SELLER",
            site_id="MLM",
            access_token_enc=encrypt_token("APP_USR-limited"),
            refresh_token_enc=encrypt_token("TG-limited"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(account)
        await db.flush()

        caps = await auth_service.check_account_capabilities(db, account.id)
        sync_res = await sync_service.sync_account(db, company_id=company.id, meli_account_id=account.id)
        await db.commit()

        assert caps.can_read_seller is True
        assert caps.can_read_items is True
        assert caps.can_read_fulfillment is False
        assert caps.can_read_visits is False
        assert caps.can_read_ads is False
        assert caps.advertiser_id is None

        assert sync_res["results"]["visits"]["status"] == "skipped_no_permission"
        assert sync_res["results"]["advertising"]["status"] == "skipped_no_permission"
        assert (await db.execute(select(func.count(GrowthMeliAdsSnapshot.id)))).scalar_one() == 0
        assert (await db.execute(select(func.count(GrowthMeliVisitMetric.id)))).scalar_one() == 0


# ----------------------------------------------------------------------
# 6. Webhooks: HTTP 200, HMAC oficial, idempotencia, recuperación y aislamiento
# ----------------------------------------------------------------------


async def test_webhook_hmac_idempotency_recovery_and_tenant_isolation(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "wh_test_secret_123456"
    _configure_meli_settings(monkeypatch, secret=secret)
    seller_id = MELI_USER_ID_64 + 30
    state = {"order_calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/orders/{MELI_ORDER_ID_64}":
            state["order_calls"] += 1
            if state["order_calls"] <= 4:
                return httpx.Response(502, json={"error": "bad_gateway", "message": "upstream temp error"})
            return httpx.Response(
                200,
                json={
                    "id": MELI_ORDER_ID_64,
                    "status": "paid",
                    "currency_id": "MXN",
                    "total_amount": 850.0,
                    "buyer": {"id": 9007199254749999},
                    "order_items": [],
                    "payments": [],
                    "date_created": "2026-11-28T00:10:00.000-00:00",
                    "last_updated": "2026-11-28T00:12:00.000-00:00",
                },
            )
        if request.url.path == "/orders/search":
            return httpx.Response(200, json={"paging": {"total": 0}, "results": []})
        if request.url.path == f"/users/{seller_id}/items/search":
            return httpx.Response(200, json={"paging": {"total": 0}, "results": []})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    webhook_service = GrowthMeliWebhookService(http_transport=transport)

    async with db_session_factory() as db:
        tenant_a, company_a, user_a, comp_user_a = await _seed_company_and_user(db, suffix="A")
        _, company_b, user_b, comp_user_b = await _seed_company_and_user(db, suffix="B")
        acct_a = MeliAccount(
            company_id=company_a.id,
            meli_user_id=seller_id,
            nickname="SELLER_A",
            site_id="MLM",
            access_token_enc=encrypt_token("APP_USR-A"),
            refresh_token_enc=encrypt_token("TG-A"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(acct_a)
        session_b = UserSession(
            user_id=user_b.id,
            token_jti=f"jti-{uuid4().hex}",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            last_activity_at=datetime.now(timezone.utc),
        )
        db.add(session_b)
        await db.commit()
        acct_a_id = acct_a.id
        jwt_b = create_access_token({"sub": str(user_b.id), "jti": session_b.token_jti})

    monkeypatch.setattr(GrowthMeliAPIClient, "_compute_backoff", lambda self, attempt: 0.001)

    async def _noop_bg(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("src.growth.api.meli_integration._process_webhook_background", _noop_bg)

    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_webhook_service] = lambda: webhook_service
    app.dependency_overrides[get_auth_service] = lambda: webhook_service.auth_service
    app.dependency_overrides[get_sync_service] = lambda: webhook_service.sync_service

    ts_now = str(int(datetime.now(timezone.utc).timestamp()))
    req_id = "req-mlm-001"
    data_id = str(MELI_ORDER_ID_64)
    manifest = f"id:{data_id};request-id:{req_id};ts:{ts_now};"
    valid_v1 = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()

    wh_payload: dict[str, Any] = {
        "_id": "wh-evt-unique-0001",
        "resource": f"/orders/{MELI_ORDER_ID_64}",
        "user_id": seller_id,
        "topic": "orders_v2",
        "application_id": 1234567890123456,
        "attempts": 1,
        "sent": "2026-11-28T00:15:00.000Z",
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        # Firma inválida -> 401
        bad_resp = await http.post(
            f"/api/v1/growth/meli/webhooks/meli?data.id={data_id}",
            json=wh_payload,
            headers={"x-signature": f"ts={ts_now},v1=deadbeef", "x-request-id": req_id},
        )
        assert bad_resp.status_code == 401

        # Firma válida -> HTTP 200 inmediato
        ok_resp = await http.post(
            f"/api/v1/growth/meli/webhooks/meli?data.id={data_id}",
            json=wh_payload,
            headers={"x-signature": f"ts={ts_now},v1={valid_v1}", "x-request-id": req_id},
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["ok"] is True
        assert body["duplicate"] is False
        assert body["signature_verified"] is True
        event_id = body["event_id"]

        # Duplicado -> HTTP 200 pero duplicate=True sin insertar segundo evento
        dup_resp = await http.post(
            f"/api/v1/growth/meli/webhooks/meli?data.id={data_id}",
            json=wh_payload,
            headers={"x-signature": f"ts={ts_now},v1={valid_v1}", "x-request-id": req_id},
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["duplicate"] is True

        # Aislamiento multiempresa (Company B NO puede consultar cuenta de Company A)
        idor_resp = await http.get(
            f"/api/v1/growth/meli/accounts/{acct_a_id}/orders",
            headers={"Authorization": f"Bearer {jwt_b}", "X-Company-Id": str(company_b.id)},
        )
        assert idor_resp.status_code == 404

    # Procesamiento asíncrono con backoff (primero falla 502, luego recuperación exitosa)
    async with db_session_factory() as db:
        from uuid import UUID

        # Primer intento -> 502 (con base_backoff=0.01s en un client dedicado, o forzando next_retry_at)
        webhook_service_fast = GrowthMeliWebhookService(http_transport=transport)
        # Reemplazamos para simular 502 inmediato sin espera
        ev_uuid = UUID(event_id)
        client_res = await webhook_service_fast.process_event(db, ev_uuid)
        assert client_res["status"] == "failed"

        ev = (await db.execute(select(GrowthMeliWebhookEvent).where(GrowthMeliWebhookEvent.id == ev_uuid))).scalar_one()
        ev.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        await db.flush()

        rec = await webhook_service_fast.recover_missed_or_failed_events(
            db, company_id=company_a.id, meli_account_id=acct_a_id
        )
        await db.commit()

        assert rec["events_reprocessed"] == 1
        assert rec["events_succeeded"] == 1
        ev_after = (await db.execute(select(GrowthMeliWebhookEvent).where(GrowthMeliWebhookEvent.id == ev_uuid))).scalar_one()
        assert ev_after.status == "processed"
        order_row = (
            await db.execute(select(GrowthMeliOrderSnapshot).where(GrowthMeliOrderSnapshot.meli_order_id == MELI_ORDER_ID_64))
        ).scalar_one()
        assert order_row.total_amount == Decimal("850.00")
