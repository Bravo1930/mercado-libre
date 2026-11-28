"""Pruebas del módulo APPROVAL CENTER (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.core.config import get_settings
from src.core.database import get_db
from src.core.security import create_access_token, encrypt_token, hash_password
from src.growth.api.approval_center import get_approval_auth_service, get_approval_center_service
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.models.approval_center import GrowthApprovalProposal
from src.growth.services.approval_center_service import ApprovalCenterService, VALID_ACTION_TYPES
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductVariant
from src.models.supplier import PurchaseOrder, Supplier
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession
from src.models.warehouse import Warehouse


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "approval_center_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        yield factory
    finally:
        await engine.dispose()


def _configure_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "MELI_APP_ID", "44556677")
    monkeypatch.setattr(settings, "MELI_CLIENT_SECRET", "ac_secret_987")
    monkeypatch.setattr(settings, "MELI_API_BASE_URL", "https://api.mercadolibre.com")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_approval_32chars_ok")


async def _add_user_to_company(
    db: AsyncSession, company: Company, *, suffix: str, role: str
) -> tuple[User, UserSession]:
    user = User(
        email=f"ac-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("ApprPass123!"),
        full_name=f"AC {suffix}",
        role="admin" if role == "company_admin" else role,
        is_superuser=False,
    )
    db.add(user)
    await db.flush()
    db.add(CompanyUser(company_id=company.id, user_id=user.id, role=role))
    sess = UserSession(
        user_id=user.id,
        token_jti=f"jti-{uuid4().hex}",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
        last_activity_at=datetime.now(timezone.utc),
    )
    db.add(sess)
    await db.flush()
    return user, sess


async def _seed_company_and_account(
    db: AsyncSession, suffix: str
) -> tuple[Company, MeliAccount, User, UserSession]:
    tenant = Tenant(name=f"TAC-{suffix}", slug=f"tac-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()
    company = Company(
        tenant_id=tenant.id,
        legal_name=f"Approval {suffix} SA",
        rfc=f"APP{uuid4().hex[:9].upper()}"[:13],
    )
    db.add(company)
    await db.flush()
    user, sess = await _add_user_to_company(db, company, suffix=suffix, role="company_admin")
    acct = MeliAccount(
        company_id=company.id,
        meli_user_id=880000 + abs(hash(suffix)) % 99999,
        nickname=f"TIENDA_{suffix}",
        access_token_enc=encrypt_token(f"APP_USR-ac-{suffix}"),
        refresh_token_enc=encrypt_token(f"TG-ac-{suffix}"),
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=4),
    )
    db.add(acct)
    await db.flush()
    return company, acct, user, sess


# ----------------------------------------------------------------------
# 1. Ciclo completo: Propuesta, modificación, aprobación backend, ejecución, idempotencia y recuperación
# ----------------------------------------------------------------------


async def test_approval_center_full_lifecycle_verify_idempotency_and_recovery(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    async with db_session_factory() as db:
        comp_a, acct_a, admin_a, sess_a = await _seed_company_and_account(db, "LIFE")
        await db.commit()

    tok_a = create_access_token({"sub": str(admin_a.id), "jti": sess_a.token_jti})
    live_item_state = {"id": "MLM123456", "price": 1000.0, "available_quantity": 10}
    put_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/items/MLM123456":
            return httpx.Response(200, json=dict(live_item_state))
        if request.method == "PUT" and request.url.path == "/items/MLM123456":
            payload = json.loads(request.content.decode("utf-8"))
            put_calls.append(payload)
            if "price" in payload:
                live_item_state["price"] = payload["price"]
            return httpx.Response(200, json={"id": "MLM123456", "price": live_item_state["price"]})
        return httpx.Response(404, json={"error": "not_found"})

    transport = httpx.MockTransport(handler)
    auth_svc = GrowthMeliAuthService(http_transport=transport)
    ac_svc = ApprovalCenterService(auth_service=auth_svc, http_transport=transport)
    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_approval_auth_service] = lambda: auth_svc
    app.dependency_overrides[get_approval_center_service] = lambda: ac_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Crear propuesta de precio
        cr = await client.post(
            "/api/v1/growth/approvals/proposals",
            json={
                "meli_account_id": str(acct_a.id),
                "source_module": "pricing_engine",
                "action_type": "price_update",
                "target_resource_id": "MLM123456",
                "title": "Ajuste competitivo MLM123456",
                "before_state": {"price": 1000.0, "min_profitable_price": 850.0},
                "after_state": {"price": 950.0},
                "estimated_financial_impact_mxn": 1250.00,
                "risk_level": "medium",
            },
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert cr.status_code == 201
        prop_id = cr.json()["id"]
        assert {"field": "price", "before": 1000.0, "after": 950.0} in cr.json()["before_after_diff"]

        # Modificar antes de aprobar (cambia hash y sigue pending)
        mod = await client.post(
            f"/api/v1/growth/approvals/proposals/{prop_id}/decide",
            json={"decision": "modify", "modified_after_state": {"price": 940.0}, "reason": "Ajuste fino"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert mod.status_code == 200
        assert mod.json()["status"] == "pending"
        mod_hash = mod.json()["data_version_hash"]

        # Aprobar en backend
        app_res = await client.post(
            f"/api/v1/growth/approvals/proposals/{prop_id}/decide",
            json={"decision": "approve", "reason": "Autorizado comercialmente"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "approved"
        assert app_res.json()["backend_authorization_id"] is not None

        # Ejecutar: pre-revalida -> PUT 940 -> post-verifica 940
        ex = await client.post(
            f"/api/v1/growth/approvals/proposals/{prop_id}/execute",
            json={"confirm_execution": True, "expected_data_version_hash": mod_hash},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert ex.status_code == 200
        ex_body = ex.json()
        assert ex_body["proposal"]["status"] == "executed"
        assert ex_body["proposal"]["verification_status"] == "verified"
        assert ex_body["execution_log"]["meli_http_status"] == 200
        assert live_item_state["price"] == 940.0

        # Idempotencia: re-ejecutar bloqueado con 409 y sin segundo PUT
        dup = await client.post(
            f"/api/v1/growth/approvals/proposals/{prop_id}/execute",
            json={"confirm_execution": True},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert dup.status_code == 409
        assert "DUPLICATE_EXECUTION_BLOCKED" in dup.json()["detail"]
        assert len(put_calls) == 1

        # Recuperación / rollback manual vuelve a 1000.0
        rec = await client.post(
            f"/api/v1/growth/approvals/proposals/{prop_id}/recover",
            json={"reason": "Revertir temporalmente por campaña"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert rec.status_code == 200
        assert rec.json()["proposal"]["status"] == "recovered"
        assert live_item_state["price"] == 1000.0

        # Detalle incluye historial de decisiones (create, modify, approve, recover) y logs
        det = await client.get(
            f"/api/v1/growth/approvals/proposals/{prop_id}",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert det.status_code == 200
        decs = [d["decision"] for d in det.json()["decisions"]]
        assert {"create", "modify", "approve", "recover"}.issubset(set(decs))


# ----------------------------------------------------------------------
# 2. Seguridad: sin aprobación backend real, datos obsoletos, expiración y auto-recuperación
# ----------------------------------------------------------------------


async def test_security_blocks_fake_visual_approval_stale_data_expired_and_auto_recovers_on_mismatch(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    async with db_session_factory() as db:
        comp_a, acct_a, admin_a, sess_a = await _seed_company_and_account(db, "SECAC")
        await db.commit()

    tok_a = create_access_token({"sub": str(admin_a.id), "jti": sess_a.token_jti})
    live_prices = {"MLM901": 1000.0, "MLM902": 1000.0, "MLM903": 500.0}
    put_log: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith("/items/"):
            iid = request.url.path.split("/")[-1]
            return httpx.Response(200, json={"id": iid, "price": live_prices.get(iid, 100.0)})
        if request.method == "PUT" and request.url.path.startswith("/items/"):
            iid = request.url.path.split("/")[-1]
            put_log.append(iid)
            # Simula que MLM903 ignora el cambio en servidor y devuelve mismatch para disparar auto-recovery
            if iid != "MLM903":
                payload = json.loads(request.content.decode("utf-8"))
                live_prices[iid] = payload.get("price", live_prices[iid])
            return httpx.Response(200, json={"id": iid, "price": live_prices[iid]})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    auth_svc = GrowthMeliAuthService(http_transport=transport)
    ac_svc = ApprovalCenterService(auth_service=auth_svc, http_transport=transport)
    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_approval_auth_service] = lambda: auth_svc
    app.dependency_overrides[get_approval_center_service] = lambda: ac_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Manipulación visual sin GrowthApprovalDecision en backend debe bloquear con 403
        p1 = await client.post(
            "/api/v1/growth/approvals/proposals",
            json={
                "meli_account_id": str(acct_a.id),
                "action_type": "price_update",
                "target_resource_id": "MLM901",
                "title": "Sin firma backend",
                "before_state": {"price": 1000.0},
                "after_state": {"price": 920.0},
            },
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        p1_id = p1.json()["id"]
        async with db_session_factory() as db:
            row = (
                await db.execute(
                    select(GrowthApprovalProposal).where(GrowthApprovalProposal.id == p1_id)
                )
            ).scalar_one()
            row.status = "approved"  # Simula estado alterado visualmente/sin decisión backend
            await db.commit()

        blk1 = await client.post(
            f"/api/v1/growth/approvals/proposals/{p1_id}/execute",
            json={"confirm_execution": True},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert blk1.status_code == 403
        assert "BACKEND_AUTHORIZATION_REQUIRED" in blk1.json()["detail"]

        # 2. Propuesta expirada no puede aprobarse ni ejecutarse
        exp_prop = await client.post(
            "/api/v1/growth/approvals/proposals",
            json={
                "meli_account_id": str(acct_a.id),
                "action_type": "price_update",
                "target_resource_id": "MLM901",
                "title": "Expirada",
                "before_state": {"price": 1000.0},
                "after_state": {"price": 920.0},
                "expires_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
            },
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        exp_id = exp_prop.json()["id"]
        exp_try = await client.post(
            f"/api/v1/growth/approvals/proposals/{exp_id}/decide",
            json={"decision": "approve"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert exp_try.status_code == 409

        # 3. Datos obsoletos en vivo (live_prices cambia a 1250 después de aprobar 1000 -> 920)
        p2 = await client.post(
            "/api/v1/growth/approvals/proposals",
            json={
                "meli_account_id": str(acct_a.id),
                "action_type": "price_update",
                "target_resource_id": "MLM902",
                "title": "Con datos que cambiarán",
                "before_state": {"price": 1000.0},
                "after_state": {"price": 920.0},
            },
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        p2_id = p2.json()["id"]
        assert (
            await client.post(
                f"/api/v1/growth/approvals/proposals/{p2_id}/decide",
                json={"decision": "approve"},
                headers={"Authorization": f"Bearer {tok_a}"},
            )
        ).status_code == 200
        live_prices["MLM902"] = 1250.0  # Cambió en Mercado Libre antes de ejecutar
        stale_res = await client.post(
            f"/api/v1/growth/approvals/proposals/{p2_id}/execute",
            json={"confirm_execution": True},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert stale_res.status_code == 409
        assert "STALE_DATA_VERSION" in stale_res.json()["detail"]

        # 4. Mismatch post-ejecución dispara auto-recuperación automática
        p3 = await client.post(
            "/api/v1/growth/approvals/proposals",
            json={
                "meli_account_id": str(acct_a.id),
                "action_type": "price_update",
                "target_resource_id": "MLM903",
                "title": "Prueba auto-recuperación mismatch",
                "before_state": {"price": 500.0},
                "after_state": {"price": 470.0},
            },
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        p3_id = p3.json()["id"]
        await client.post(
            f"/api/v1/growth/approvals/proposals/{p3_id}/decide",
            json={"decision": "approve"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        mism = await client.post(
            f"/api/v1/growth/approvals/proposals/{p3_id}/execute",
            json={"confirm_execution": True},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert mism.status_code == 200
        assert mism.json()["proposal"]["verification_status"] == "mismatch"
        assert mism.json()["proposal"]["status"] == "recovered"
        assert put_log.count("MLM903") == 2  # Ejecución + auto-rollback


# ----------------------------------------------------------------------
# 3. Políticas multiusuario, control dual, compra ERP, 10 acciones y aislamiento
# ----------------------------------------------------------------------


async def test_multiuser_action_policies_dual_control_erp_purchase_and_all_10_actions(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    async with db_session_factory() as db:
        comp_a, acct_a, admin_a, sess_admin = await _seed_company_and_account(db, "MU_A")
        operator_u, sess_op = await _add_user_to_company(db, comp_a, suffix="OP", role="operator")
        director_u, sess_dir = await _add_user_to_company(db, comp_a, suffix="DIR", role="director")
        comp_b, _, admin_b, sess_b = await _seed_company_and_account(db, "MU_B")

        # ERP Supplier, Product, Warehouse para purchase_recommendation
        supp = Supplier(company_id=comp_a.id, code="SUP-AC-1", name="Proveedor Prueba SA")
        prod = Product(company_id=comp_a.id, name="Cable USB-C", cost_price=Decimal("40.00"), sale_price=Decimal("120.00"))
        wh = Warehouse(company_id=comp_a.id, name="Bodega AC", code="WH-AC-1", warehouse_type="own")
        db.add_all([supp, prod, wh])
        await db.flush()
        db.add(
            ProductVariant(
                company_id=comp_a.id,
                product_id=prod.id,
                variant_name="1m",
                sku="USB-C-1M",
                cogs_cost=Decimal("40.00"),
                sale_price=Decimal("120.00"),
            )
        )
        await db.commit()

    tok_admin = create_access_token({"sub": str(admin_a.id), "jti": sess_admin.token_jti})
    tok_op = create_access_token({"sub": str(operator_u.id), "jti": sess_op.token_jti})
    tok_dir = create_access_token({"sub": str(director_u.id), "jti": sess_dir.token_jti})
    tok_b = create_access_token({"sub": str(admin_b.id), "jti": sess_b.token_jti})

    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Las 10 acciones oficiales tienen política multiusuario listada
        pols = await client.get(
            "/api/v1/growth/approvals/permissions",
            headers={"Authorization": f"Bearer {tok_admin}"},
        )
        assert pols.status_code == 200
        assert {p["action_type"] for p in pols.json()} == VALID_ACTION_TYPES

        # Admin activa control dual sobre purchase_recommendation
        pol_put = await client.put(
            "/api/v1/growth/approvals/permissions/purchase_recommendation",
            json={
                "allowed_approve_roles": ["company_admin", "director"],
                "allowed_execute_roles": ["company_admin", "director"],
                "requires_dual_control": True,
                "default_ttl_hours": 72,
            },
            headers={"Authorization": f"Bearer {tok_admin}"},
        )
        assert pol_put.status_code == 200

        # Operator propone recomendación de compra (permitido proponer, NO aprobar)
        prop_res = await client.post(
            "/api/v1/growth/approvals/proposals",
            json={
                "meli_account_id": str(acct_a.id),
                "action_type": "purchase_recommendation",
                "target_resource_type": "erp_purchase_order",
                "target_resource_id": "USB-C-1M",
                "title": "Reposición 50 unidades Cable USB-C",
                "before_state": {"stock": 3},
                "after_state": {"sku": "USB-C-1M", "quantity": 50, "unit_cost": 40.0},
                "estimated_financial_impact_mxn": 2000.0,
            },
            headers={"Authorization": f"Bearer {tok_op}"},
        )
        assert prop_res.status_code == 201
        po_prop_id = prop_res.json()["id"]

        # Operator intenta aprobar -> 403
        op_approve = await client.post(
            f"/api/v1/growth/approvals/proposals/{po_prop_id}/decide",
            json={"decision": "approve"},
            headers={"Authorization": f"Bearer {tok_op}"},
        )
        assert op_approve.status_code == 403

        # Director (usuario distinto al proposer) aprueba y ejecuta orden de compra borrador en ERP
        dir_approve = await client.post(
            f"/api/v1/growth/approvals/proposals/{po_prop_id}/decide",
            json={"decision": "approve", "reason": "Aprobado por control dual"},
            headers={"Authorization": f"Bearer {tok_dir}"},
        )
        assert dir_approve.status_code == 200

        dir_exec = await client.post(
            f"/api/v1/growth/approvals/proposals/{po_prop_id}/execute",
            json={"confirm_execution": True},
            headers={"Authorization": f"Bearer {tok_dir}"},
        )
        assert dir_exec.status_code == 200
        assert dir_exec.json()["proposal"]["status"] == "executed"
        po_id = dir_exec.json()["proposal"]["verified_state_after"]["purchase_order_id"]

        # Verificar que existe en ERP como draft
        async with db_session_factory() as db:
            po_row = (
                await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id))
            ).scalar_one_or_none()
            assert po_row is not None and po_row.status == "draft"

        # Recuperación cancela el borrador de orden de compra
        rec_po = await client.post(
            f"/api/v1/growth/approvals/proposals/{po_prop_id}/recover",
            json={"reason": "Cancelar borrador por ajuste de proveedor"},
            headers={"Authorization": f"Bearer {tok_dir}"},
        )
        assert rec_po.status_code == 200
        assert rec_po.json()["proposal"]["status"] == "recovered"

        # Aislamiento multi-tenant estricto
        iso = await client.get(
            f"/api/v1/growth/approvals/proposals/{po_prop_id}",
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert iso.status_code == 404


# ----------------------------------------------------------------------
# 4. Integridad Frontend JS
# ----------------------------------------------------------------------


def test_approval_center_ui_js_imports_and_route_registered() -> None:
    root = Path(__file__).resolve().parents[2]
    view_js = (root / "src/static/js/views/approval_center.js").read_text(encoding="utf-8")
    app_js = (root / "src/static/js/app.js").read_text(encoding="utf-8")
    sidebar_js = (root / "src/static/js/components/sidebar.js").read_text(encoding="utf-8")
    icons_js = (root / "src/static/js/icons.js").read_text(encoding="utf-8")

    assert "export async function renderApprovalCenter" in view_js
    assert "/growth/approvals/proposals" in view_js
    assert "approval_center: renderApprovalCenter" in app_js
    assert 'id: "approval_center"' in sidebar_js
    assert "approval_center:" in icons_js
