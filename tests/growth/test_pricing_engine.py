"""Pruebas deterministas y de integración del módulo PRICING ENGINE (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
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
from src.growth.api.pricing_engine import get_pricing_auth_service, get_pricing_orchestrator_service
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.models.competitive_intelligence import GrowthCompetitiveAnalysis
from src.growth.models.meli_integration import (
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliPriceSnapshot,
)
from src.growth.models.pricing_engine import GrowthPricingProposal
from src.growth.services.pricing_engine import (
    PricingControlsConfig,
    evaluate_price_point,
    solve_price_for_margin,
    validate_candidate_controls,
)
from src.growth.services.pricing_orchestrator_service import PricingOrchestratorService
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductSKU, ProductVariant
from src.models.profitability import ProfitabilityConfig
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "pricing_engine_test.db"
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
    monkeypatch.setattr(settings, "MELI_APP_ID", "7788990011")
    monkeypatch.setattr(settings, "MELI_CLIENT_SECRET", "pe_test_secret_123")
    monkeypatch.setattr(settings, "MELI_API_BASE_URL", "https://api.mercadolibre.com")
    monkeypatch.setattr(settings, "MELI_SITE_ID", "MLM")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_pricing_32chars")


async def _seed_company(db: AsyncSession, suffix: str) -> tuple[Company, User, UserSession]:
    tenant = Tenant(name=f"TP-{suffix}", slug=f"tp-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()
    company = Company(tenant_id=tenant.id, legal_name=f"Precios {suffix} SA", rfc=f"PRE{uuid4().hex[:9].upper()}"[:13])
    db.add(company)
    user = User(
        email=f"pe-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("Pricing123!"),
        full_name=f"Pricing {suffix}",
        role="admin",
        is_superuser=False,
    )
    db.add(user)
    await db.flush()
    db.add(CompanyUser(company_id=company.id, user_id=user.id, role="company_admin"))
    sess = UserSession(
        user_id=user.id,
        token_jti=f"jti-{uuid4().hex}",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
        last_activity_at=datetime.now(timezone.utc),
    )
    db.add(sess)
    await db.flush()
    return company, user, sess


# ----------------------------------------------------------------------
# 1. Cálculos deterministas y controles matemáticos
# ----------------------------------------------------------------------


def test_deterministic_pricing_formulas_and_controls() -> None:
    acq = Decimal("400.00")
    add = Decimal("20.00")
    comm_pct = Decimal("0.1500")
    fixed_fee = Decimal("0.00")
    ship = Decimal("80.00")
    tax = Decimal("0.0900")  # 9% SAT

    # Verificación exacta del precio mínimo rentable para 10% margen neto
    min_price = solve_price_for_margin(
        desired_margin_pct=Decimal("10.00"),
        discount_pct=Decimal("0.00"),
        acquisition_cost=acq,
        additional_costs=add,
        commission_pct=comm_pct,
        commission_fixed_amount=None,
        fixed_fee_amount=fixed_fee,
        logistic_cost=ship,
        tax_rate=tax,
    )
    # Denominador = 1 - 0.15 - 0.09 - 0.10 = 0.66; Numerador = 500 -> 757.58
    assert min_price == Decimal("757.58")

    econ_min = evaluate_price_point(
        list_price=min_price,
        discount_pct=Decimal("0.00"),
        acquisition_cost=acq,
        additional_costs=add,
        commission_pct=comm_pct,
        commission_fixed_amount=None,
        fixed_fee_amount=fixed_fee,
        logistic_cost=ship,
        tax_rate=tax,
    )
    assert econ_min.net_margin_pct >= Decimal("9.99")

    controls = PricingControlsConfig(
        min_margin_pct=Decimal("10.00"),
        target_margin_pct=Decimal("20.00"),
        max_price_variation_pct=Decimal("15.00"),
        max_discount_pct=Decimal("20.00"),
        min_change_threshold_pct=Decimal("1.50"),
        cooldown_hours=24,
    )

    # Pérdida debe bloquearse
    loss_econ = evaluate_price_point(
        list_price=Decimal("550.00"),
        discount_pct=Decimal("0.00"),
        acquisition_cost=acq,
        additional_costs=add,
        commission_pct=comm_pct,
        commission_fixed_amount=None,
        fixed_fee_amount=fixed_fee,
        logistic_cost=ship,
        tax_rate=tax,
    )
    loss_chk = validate_candidate_controls(
        candidate_price=Decimal("550.00"),
        current_price=Decimal("780.00"),
        candidate_discount_pct=Decimal("0.00"),
        economics=loss_econ,
        controls=controls,
        last_change_at=None,
    )
    assert loss_chk["passed"] is False
    assert loss_chk["loss_blocked"] is True
    assert loss_chk["variation_ok"] is False

    # Cooldown activo bloquea cambios repetitivos
    cool_chk = validate_candidate_controls(
        candidate_price=Decimal("820.00"),
        current_price=Decimal("780.00"),
        candidate_discount_pct=Decimal("0.00"),
        economics=evaluate_price_point(
            list_price=Decimal("820.00"),
            discount_pct=Decimal("0.00"),
            acquisition_cost=acq,
            additional_costs=add,
            commission_pct=comm_pct,
            commission_fixed_amount=None,
            fixed_fee_amount=fixed_fee,
            logistic_cost=ship,
            tax_rate=tax,
        ),
        controls=controls,
        last_change_at=datetime.now(timezone.utc) - timedelta(hours=3),
    )
    assert cool_chk["passed"] is False
    assert cool_chk["cooldown_active"] is True


# ----------------------------------------------------------------------
# 2. Nunca inventar comisiones ni costos faltantes
# ----------------------------------------------------------------------


async def test_missing_cost_or_commission_never_invented(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_id = 9007199254748111

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        if request.url.path == "/sites/MLM/listing_prices":
            return httpx.Response(404)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    service = PricingOrchestratorService(http_transport=transport)

    async with db_session_factory() as db:
        company, user, _ = await _seed_company(db, "nomargin")
        acct = MeliAccount(
            company_id=company.id,
            meli_user_id=seller_id,
            nickname="NO_COST_SELLER",
            site_id="MLM",
            access_token_enc=encrypt_token("tok"),
            refresh_token_enc=encrypt_token("ref"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(acct)
        await db.flush()
        db.add(
            GrowthMeliListing(
                company_id=company.id,
                meli_account_id=acct.id,
                meli_item_id="MLM9100",
                meli_user_id=seller_id,
                title="Producto Sin Costo Ni Comision",
                category_id="MLM1051",
                status="active",
                currency_id="MXN",
                price=Decimal("499.00"),
                free_shipping=True,
                available_quantity=5,
                last_synced_at=datetime.now(timezone.utc),
            )
        )
        await db.flush()

        res = await service.evaluate_account_pricing(
            db, company_id=company.id, meli_account_id=acct.id, actor_user_id=user.id
        )
        assert res["changes_sent_to_meli"] == 0
        prop = (
            await db.execute(select(GrowthPricingProposal).where(GrowthPricingProposal.meli_item_id == "MLM9100"))
        ).scalar_one()
        assert prop.total_unit_cost is None
        assert prop.min_profitable_price is None
        assert prop.controls_passed is False
        assert len(prop.missing_data_notices) == 3


# ----------------------------------------------------------------------
# 3. Flujo completo: variables reales, simulador, bloqueos y autorización -> MeLi
# ----------------------------------------------------------------------


async def test_full_pricing_workflow_controls_authorization_and_execution(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_id = 9007199254748222
    meli_put_calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT" and request.url.path == "/items/MLM9200":
            meli_put_calls.append({"path": request.url.path, "body": request.content.decode("utf-8")})
            return httpx.Response(200, json={"id": "MLM9200", "price": 910.0})
        if request.url.path == "/sites/MLM/listing_prices":
            price = float(request.url.params.get("price", "0"))
            return httpx.Response(
                200,
                json=[
                    {
                        "listing_type_id": "gold_special",
                        "sale_fee_amount": round(price * 0.15, 2),
                        "sale_fee_details": {"percentage_fee": 15.0, "fixed_fee": 0.0},
                    }
                ],
            )
        if request.url.path == "/items/MLM9200/shipping_options":
            return httpx.Response(200, json={"options": [{"list_cost": 95.0}]})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    auth_service = GrowthMeliAuthService(http_transport=transport)
    pe_service = PricingOrchestratorService(auth_service=auth_service, http_transport=transport)

    async with db_session_factory() as db:
        company_a, user_a, sess_a = await _seed_company(db, "peA")
        company_b, user_b, sess_b = await _seed_company(db, "peB")

        acct = MeliAccount(
            company_id=company_a.id,
            meli_user_id=seller_id,
            nickname="PRICING_PRO_MX",
            site_id="MLM",
            access_token_enc=encrypt_token("tok-pe"),
            refresh_token_enc=encrypt_token("ref-pe"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=4),
            is_active=True,
        )
        db.add(acct)
        db.add(
            ProfitabilityConfig(
                company_id=company_a.id,
                default_packaging_cost=10.0,
                default_handling_cost=5.0,
                include_operational_in_net=True,
                include_taxes_in_net=True,
                sat_iva_retention_rate=0.0800,
                sat_isr_retention_rate=0.0100,
                is_active=True,
            )
        )
        await db.flush()

        prod = Product(company_id=company_a.id, name="Cafetera Espresso", cost_price=480.0)
        db.add(prod)
        await db.flush()
        var = ProductVariant(company_id=company_a.id, product_id=prod.id, variant_name="Inox", sku="SKU-CAFE", cogs_cost=480.0)
        db.add(var)
        await db.flush()
        db.add(ProductSKU(company_id=company_a.id, meli_account_id=acct.id, variant_id=var.id, meli_item_id="MLM9200", seller_sku="SKU-CAFE", price=999.0))

        now = datetime.now(timezone.utc)
        listing = GrowthMeliListing(
            company_id=company_a.id,
            meli_account_id=acct.id,
            meli_item_id="MLM9200",
            meli_user_id=seller_id,
            seller_custom_field="SKU-CAFE",
            title="Cafetera Espresso Acero",
            category_id="MLM1574",
            listing_type_id="gold_special",
            status="active",
            currency_id="MXN",
            price=Decimal("999.00"),
            free_shipping=True,
            available_quantity=30,
            last_synced_at=now,
        )
        db.add(listing)
        db.add(
            GrowthMeliPriceSnapshot(
                company_id=company_a.id,
                meli_account_id=acct.id,
                meli_item_id="MLM9200",
                price_id="PR-5PCT",
                price_type="promotion",
                amount=Decimal("949.05"),
                regular_amount=Decimal("999.00"),
                currency_id="MXN",
                observed_at=now,
            )
        )
        db.add(
            GrowthMeliOrderSnapshot(
                company_id=company_a.id,
                meli_account_id=acct.id,
                meli_order_id=9007199254749801,
                status="paid",
                currency_id="MXN",
                total_amount=Decimal("2847.15"),
                order_items=[{"item_id": "MLM9200", "quantity": 3}],
                payments=[],
                meli_date_created=now - timedelta(days=2),
                last_synced_at=now,
            )
        )
        db.add(
            GrowthCompetitiveAnalysis(
                company_id=company_a.id,
                meli_account_id=acct.id,
                meli_item_id="MLM9200",
                is_latest=True,
                title="Cafetera Espresso Acero",
                my_price=Decimal("999.00"),
                comparable_count=4,
                comp_min_price=Decimal("870.00"),
                comp_median_price=Decimal("910.00"),
                data_availability={},
                confidence_score=90,
                confidence_level="high",
                opportunity_score=80,
                score_breakdown={},
                classification="high_opportunity",
                growth_potential=True,
                growth_reasons=[],
                recommendations=[],
                analyzed_at=now,
            )
        )
        await db.commit()

        acct_id = acct.id
        comp_a_id = company_a.id
        comp_b_id = company_b.id
        jwt_a = create_access_token({"sub": str(user_a.id), "jti": sess_a.token_jti})
        jwt_b = create_access_token({"sub": str(user_b.id), "jti": sess_b.token_jti})

    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_pricing_auth_service] = lambda: auth_service
    app.dependency_overrides[get_pricing_orchestrator_service] = lambda: pe_service

    headers_a = {"Authorization": f"Bearer {jwt_a}", "X-Company-Id": str(comp_a_id)}
    headers_b = {"Authorization": f"Bearer {jwt_b}", "X-Company-Id": str(comp_b_id)}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        # 1. Configurar regla SKU
        rule_resp = await http.put(
            f"/api/v1/growth/pricing/accounts/{acct_id}/rules/MLM9200",
            json={
                "seller_sku": "SKU-CAFE",
                "min_margin_pct": 10.0,
                "target_margin_pct": 18.0,
                "max_price_variation_pct": 15.0,
                "max_discount_pct": 15.0,
                "min_change_threshold_pct": 1.5,
                "cooldown_hours": 24,
            },
            headers=headers_a,
        )
        assert rule_resp.status_code == 200

        # 2. Evaluar precios (NO envía PUT a MeLi)
        eval_resp = await http.post(f"/api/v1/growth/pricing/accounts/{acct_id}/evaluate", json={}, headers=headers_a)
        assert eval_resp.status_code == 200
        assert eval_resp.json()["changes_sent_to_meli"] == 0
        assert meli_put_calls == []

        props = (await http.get("/api/v1/growth/pricing/proposals", headers=headers_a)).json()
        assert len(props) == 1
        prop = props[0]
        prop_id = prop["id"]
        assert Decimal(str(prop["active_discount_pct"])) == Decimal("5.00")
        assert prop["units_sold_30d"] == 3
        assert prop["total_unit_cost"] is not None
        assert prop["min_profitable_price"] is not None
        assert prop["target_price"] is not None
        assert len(prop["scenarios"]) >= 4

        # 3. Simulador interactivo (sin efectos secundarios)
        sim_resp = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/simulate",
            json={"candidate_price": 910.0, "discount_pct": 0.0},
            headers=headers_a,
        )
        assert sim_resp.status_code == 200
        assert sim_resp.json()["net_profit"] > 0

        # 4. Bloqueo ante precio con pérdida no autorizada
        bad_prep = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/prepare",
            json={"prepared_price": 550.0, "discount_pct": 0.0},
            headers=headers_a,
        )
        assert bad_prep.status_code == 422
        assert meli_put_calls == []

        # 5. Preparación válida (aún sin enviar a MeLi)
        ok_prep = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/prepare",
            json={"prepared_price": 910.0, "discount_pct": 0.0, "notes": "Igualar mediana rentable"},
            headers=headers_a,
        )
        assert ok_prep.status_code == 200
        assert ok_prep.json()["approval_status"] == "pending_authorization"
        assert meli_put_calls == []

        # 6. Ejecutar sin autorización previa -> 403
        unauth_exec = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/execute",
            json={"confirm_send_to_meli": True},
            headers=headers_a,
        )
        assert unauth_exec.status_code == 403
        assert meli_put_calls == []

        # 7. Autorizar usuario (aún sin enviar a MeLi)
        auth_resp = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/authorize",
            json={"action": "authorize", "notes": "Aprobado por gerencia"},
            headers=headers_a,
        )
        assert auth_resp.status_code == 200
        assert auth_resp.json()["approval_status"] == "authorized"
        assert meli_put_calls == []

        # 8. Envío sin confirmación explícita -> 400
        no_conf = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/execute",
            json={"confirm_send_to_meli": False},
            headers=headers_a,
        )
        assert no_conf.status_code == 400

        # 9. Envío autorizado y confirmado a Mercado Libre -> PUT /items/MLM9200
        exec_resp = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/execute",
            json={"confirm_send_to_meli": True, "notes": "Ejecutado ahora"},
            headers=headers_a,
        )
        assert exec_resp.status_code == 200
        assert exec_resp.json()["approval_status"] == "applied"
        assert len(meli_put_calls) == 1
        assert "910.0" in str(meli_put_calls[0]["body"])

        # 10. Verificar cooldown anti-repetitivo al re-evaluar enseguida
        eval2 = await http.post(f"/api/v1/growth/pricing/accounts/{acct_id}/evaluate", json={}, headers=headers_a)
        assert eval2.status_code == 200
        assert eval2.json()["proposals"][0]["approval_status"] == "skipped_cooldown"

        # 11. Historial de precios completo
        hist_resp = await http.get(
            f"/api/v1/growth/pricing/accounts/{acct_id}/listings/MLM9200/history",
            headers=headers_a,
        )
        assert hist_resp.status_code == 200
        events = [h["event_type"] for h in hist_resp.json()]
        assert "applied_to_meli" in events
        assert "authorized" in events
        assert "change_prepared" in events
        assert "recommendation_generated" in events

        # 12. Aislamiento multiempresa (Company B -> 404)
        idor = await http.post(
            f"/api/v1/growth/pricing/proposals/{prop_id}/simulate",
            json={"candidate_price": 910.0},
            headers=headers_b,
        )
        assert idor.status_code == 404


# ----------------------------------------------------------------------
# 4. Integridad frontend SPA Pricing Engine
# ----------------------------------------------------------------------


def test_pricing_engine_ui_js_imports_and_route_registered() -> None:
    import posixpath
    import re

    js_root = Path(__file__).resolve().parent.parent.parent / "src" / "static" / "js"

    def exports_of(path: Path) -> set[str]:
        src = path.read_text(encoding="utf-8")
        names = set(re.findall(r"^export (?:async )?function (\w+)", src, re.M))
        names |= set(re.findall(r"^export (?:const|let|var|class) (\w+)", src, re.M))
        return names

    files = {p.relative_to(js_root).as_posix(): exports_of(p) for p in js_root.rglob("*.js")}
    view_src = (js_root / "views" / "pricing_engine.js").read_text(encoding="utf-8")
    for match in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", view_src):
        names = [n.strip().split(" as ")[0].strip() for n in match.group(1).split(",") if n.strip()]
        # Fix 20: los imports llevan ?v=<BUILD_ID>; se ignora el query.
        resolved = posixpath.normpath(posixpath.join("views", match.group(2).split("?", 1)[0]))
        assert resolved in files
        for name in names:
            assert name in files[resolved]

    assert "pricing_engine: renderPricingEngine" in (js_root / "app.js").read_text(encoding="utf-8")
    assert 'id: "pricing_engine"' in (js_root / "components" / "sidebar.js").read_text(encoding="utf-8")
