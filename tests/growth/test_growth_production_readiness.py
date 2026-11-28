"""Suite de QA, DevSecOps y Validación de Preparación para Producción (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import time
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from cryptography.fernet import Fernet
import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import BigInteger
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateTable

from src.core.config import Settings, get_settings
from src.core.database import get_db
from src.core.security import create_access_token, encrypt_token, hash_password
from src.growth.api.ai_agent import get_ai_agent_coordinator, get_ollama_inference_service
from src.growth.api.approval_center import get_approval_auth_service, get_approval_center_service
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.integrations.meli.webhooks import GrowthMeliWebhookService
from src.growth.models import GrowthMeliOrderSnapshot
from src.growth.services.ai_agent_coordinator import AiAgentCoordinatorService
from src.growth.services.approval_center_service import ApprovalCenterService
from src.growth.services.ollama_inference_service import OllamaInferenceService
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.order import Order
from src.models.product import Product, ProductVariant
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession
from src.models.warehouse import Inventory, Warehouse
from src.services.backup_service import BackupService


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "growth_prod_readiness.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        yield factory
    finally:
        await engine.dispose()


# ----------------------------------------------------------------------
# 1. PostgreSQL DDL, tipos 64-bit, JSONB y cadena única de Alembic
# ----------------------------------------------------------------------


def test_postgresql_ddl_compatibility_64bit_and_single_alembic_head() -> None:
    root = Path(__file__).resolve().parents[2]
    alembic_cfg = Config(str(root / "alembic.ini"))
    script = ScriptDirectory.from_config(alembic_cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    assert heads[0] == "20261128_0010"

    pg_dialect = postgresql.dialect()
    growth_tables = [t for name, t in Base.metadata.tables.items() if name.startswith("growth_")]
    assert len(growth_tables) >= 20

    for tbl in growth_tables:
        ddl_sql = str(CreateTable(tbl).compile(dialect=pg_dialect))
        assert "CREATE TABLE" in ddl_sql

    # Verificar soporte explícito 64-bit para IDs de Mercado Libre en PostgreSQL
    order_snap_tbl = GrowthMeliOrderSnapshot.__table__
    assert isinstance(order_snap_tbl.c.meli_order_id.type, BigInteger)


# ----------------------------------------------------------------------
# 2. Validaciones estrictas de seguridad en ENVIRONMENT=production
# ----------------------------------------------------------------------


def test_production_settings_reject_dev_defaults_and_insecure_http_urls() -> None:
    valid_fernet = Fernet.generate_key().decode()
    with pytest.raises(ValueError, match="MELI_APP_ID"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="a" * 40,
            TOKEN_ENCRYPTION_KEY=valid_fernet,
            INTERNAL_API_KEY="prod_internal_secret_key_xyz",
            MELI_APP_ID="dev_mock_app_id",
            MELI_CLIENT_SECRET="real_client_secret_value_abc",
            POSTGRES_PASSWORD="StrongProdPassword!2026",
            MELI_REDIRECT_URI="https://erp.ejemplo.mx/api/v1/auth/meli/callback",
        )

    with pytest.raises(ValueError, match="HTTPS"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY="a" * 40,
            TOKEN_ENCRYPTION_KEY=valid_fernet,
            INTERNAL_API_KEY="prod_internal_secret_key_xyz",
            MELI_APP_ID="1234567890",
            MELI_CLIENT_SECRET="real_client_secret_value_abc",
            POSTGRES_PASSWORD="StrongProdPassword!2026",
            MELI_REDIRECT_URI="http://erp.ejemplo.mx/api/v1/auth/meli/callback",
        )

    prod_ok = Settings(
        ENVIRONMENT="production",
        JWT_SECRET_KEY="a" * 40,
        TOKEN_ENCRYPTION_KEY=valid_fernet,
        INTERNAL_API_KEY="prod_internal_secret_key_xyz",
        MELI_APP_ID="1234567890",
        MELI_CLIENT_SECRET="real_client_secret_value_abc",
        POSTGRES_PASSWORD="StrongProdPassword!2026",
        MELI_REDIRECT_URI="https://erp.ejemplo.mx/api/v1/auth/meli/callback",
    )
    assert prod_ok.ENVIRONMENT == "production"


# ----------------------------------------------------------------------
# 3. E2E Integrado: Webhook recovery -> Ollama AI -> Approval -> Execute -> Verify -> Backup -> Perf
# ----------------------------------------------------------------------


async def test_e2e_growth_readiness_pipeline_backup_and_latency_sla(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "MELI_APP_ID", "77889900")
    monkeypatch.setattr(settings, "MELI_CLIENT_SECRET", "prod_ready_secret_123")
    monkeypatch.setattr(settings, "MELI_API_BASE_URL", "https://api.mercadolibre.com")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_readiness_32chars_ok")

    now = datetime.now(timezone.utc)
    async with db_session_factory() as db:
        tenant = Tenant(name="QA-PROD", slug=f"qap-{uuid4().hex[:6]}", plan_tier="enterprise")
        db.add(tenant)
        await db.flush()
        comp = Company(tenant_id=tenant.id, legal_name="QA Produccion SA", rfc="QAP260101AB1")
        db.add(comp)
        user = User(
            email=f"qa-{uuid4().hex[:6]}@example.com",
            password_hash=hash_password("QaPass123!"),
            full_name="QA Lead",
            role="admin",
            is_superuser=False,
        )
        db.add(user)
        await db.flush()
        db.add(CompanyUser(company_id=comp.id, user_id=user.id, role="company_admin"))
        sess = UserSession(
            user_id=user.id,
            token_jti=f"jti-{uuid4().hex}",
            expires_at=now + timedelta(hours=2),
            last_activity_at=now,
        )
        acct = MeliAccount(
            company_id=comp.id,
            meli_user_id=66554433,
            nickname="TIENDA_QA_PROD",
            access_token_enc=encrypt_token("APP_USR-qa-prod-token"),
            refresh_token_enc=encrypt_token("TG-qa-prod-refresh"),
            token_expires_at=now + timedelta(hours=4),
        )
        prod = Product(company_id=comp.id, name="Monitor Gamer", cost_price=Decimal("2000.00"), sale_price=Decimal("3500.00"))
        db.add_all([sess, acct, prod])
        await db.flush()

        var = ProductVariant(
            company_id=comp.id,
            product_id=prod.id,
            variant_name="27p",
            sku="MON-27-1",
            cogs_cost=Decimal("2000.00"),
            sale_price=Decimal("3500.00"),
        )
        wh = Warehouse(company_id=comp.id, name="CDMX", code="CDMX-QA", warehouse_type="own")
        db.add_all([var, wh])
        await db.flush()
        db.add(
            Inventory(
                warehouse_id=wh.id,
                variant_id=var.id,
                quantity_on_hand=4,
                quantity_reserved=0,
                quantity_blocked=0,
                quantity_available=4,
                safety_stock=8,
            )
        )
        db.add(
            Order(
                meli_account_id=acct.id,
                meli_order_id=99001122,
                status="paid",
                total_amount=Decimal("3500.00"),
                paid_amount=Decimal("3500.00"),
                cogs_total=Decimal("2000.00"),
                estimated_profit=Decimal("950.00"),
                net_margin_pct=Decimal("27.14"),
                date_created_meli=now - timedelta(days=1),
            )
        )
        await db.commit()

    tok = create_access_token({"sub": str(user.id), "jti": sess.token_jti})
    live_item = {
        "id": "MLM555001",
        "title": "Monitor Gamer 27 Pulgadas",
        "seller_id": 66554433,
        "category_id": "MLM1648",
        "seller_custom_field": "MON-27-1",
        "status": "active",
        "price": 3500.0,
        "available_quantity": 4,
        "sold_quantity": 12,
        "pictures": [{"id": "p1"}],
        "attributes": [],
    }

    def combined_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "127.0.0.1":
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "llama3.2:latest"}]})
            if request.url.path == "/api/embed":
                return httpx.Response(200, json={"embeddings": [[0.5, 0.5, 0.5, 0.5]]})
            if request.url.path == "/api/chat":
                body = json.loads(request.content.decode("utf-8"))
                payload = json.loads(body["messages"][-1]["content"])
                if "prioritized_actions" in payload:
                    content = {
                        "overall_priority_summary": "Priorizar reposición de MON-27-1.",
                        "executive_decision_explanation": "Stock crítico detectado en Python.",
                    }
                else:
                    content = {
                        "interpretation": "Análisis consistente con métricas verificadas.",
                        "decision_explanation": "Pendiente autorización en Approval Center.",
                    }
                return httpx.Response(
                    200,
                    json={"model": "llama3.2", "message": {"content": json.dumps(content)}, "prompt_eval_count": 40, "eval_count": 20},
                )
        if request.method == "GET" and request.url.path == "/items/MLM555001":
            return httpx.Response(200, json=dict(live_item))
        if request.method == "GET" and request.url.path == "/items/MLM555001/prices":
            return httpx.Response(200, json={"prices": [{"id": "p1", "type": "standard", "amount": 3500.0}]})
        if request.method == "PUT" and request.url.path == "/items/MLM555001":
            upd = json.loads(request.content.decode("utf-8"))
            if "price" in upd:
                live_item["price"] = upd["price"]
            return httpx.Response(200, json={"id": "MLM555001", "price": live_item["price"]})
        return httpx.Response(404)

    transport = httpx.MockTransport(combined_handler)
    auth_svc = GrowthMeliAuthService(http_transport=transport)
    inf_svc = OllamaInferenceService(http_transport=transport)
    coord_svc = AiAgentCoordinatorService(inference_service=inf_svc)
    ac_svc = ApprovalCenterService(auth_service=auth_svc, http_transport=transport)
    wh_svc = GrowthMeliWebhookService(auth_service=auth_svc, http_transport=transport)

    # 1. Webhook ingestion + async processing syncs item MLM555001
    async with db_session_factory() as db:
        ing = await wh_svc.ingest_webhook(
            db,
            payload={"_id": "wh-qa-1", "topic": "items", "resource": "/items/MLM555001", "user_id": 66554433},
            raw_body=b'{"_id":"wh-qa-1"}',
            x_signature=None,
            query_data_id=None,
        )
        proc = await wh_svc.process_event(db, ing.event_id)
        await db.commit()
        assert proc["status"] == "processed"

    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_ollama_inference_service] = lambda: inf_svc
    app.dependency_overrides[get_ai_agent_coordinator] = lambda: coord_svc
    app.dependency_overrides[get_approval_auth_service] = lambda: auth_svc
    app.dependency_overrides[get_approval_center_service] = lambda: ac_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 2. Ollama coordinator ejecuta sin alterar cálculos financieros
        ai_res = await client.post(
            "/api/v1/growth/ai-agent/analyze",
            json={"meli_account_id": str(acct.id), "focus_area": "all"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert ai_res.status_code == 200

        # 3. Propuesta en Approval Center -> Aprobar -> Ejecutar -> Verificar
        cr = await client.post(
            "/api/v1/growth/approvals/proposals",
            json={
                "meli_account_id": str(acct.id),
                "action_type": "price_update",
                "target_resource_id": "MLM555001",
                "title": "Ajuste QA Monitor",
                "before_state": {"price": 3500.0, "min_profitable_price": 2900.0},
                "after_state": {"price": 3450.0},
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        pid = cr.json()["id"]
        assert (
            await client.post(
                f"/api/v1/growth/approvals/proposals/{pid}/decide",
                json={"decision": "approve"},
                headers={"Authorization": f"Bearer {tok}"},
            )
        ).status_code == 200
        ex = await client.post(
            f"/api/v1/growth/approvals/proposals/{pid}/execute",
            json={"confirm_execution": True},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert ex.status_code == 200
        assert ex.json()["proposal"]["verification_status"] == "verified"

        # 4. SLA de latencia para Dashboard Ejecutivo (< 1.5s)
        t0 = time.perf_counter()
        dash = await client.get(
            "/api/v1/growth/dashboard/executive",
            headers={"Authorization": f"Bearer {tok}"},
        )
        elapsed = time.perf_counter() - t0
        assert dash.status_code == 200
        assert elapsed < 1.5

    # 5. Respaldo cifrado y verificación criptográfica incluyendo tablas Growth
    async with db_session_factory() as db:
        backup_svc = BackupService(backups_dir=tmp_path / "backups")
        b_res = await backup_svc.create_encrypted_backup(db, backup_type="qa_readiness")
        # Fix 17 (2026-11-28): verify_backup_integrity es async; la prueba
        # la llamaba sin await y fallaba con "coroutine object is not
        # subscriptable" (bug preexistente de la prueba, no del servicio).
        # Además el servicio devuelve is_valid/tables_verified, no
        # verified/tables_included (contrato real del servicio).
        verify_res = await backup_svc.verify_backup_integrity(b_res["backup_id"])
        assert verify_res["is_valid"] is True
        assert verify_res["tables_verified"] >= 5
