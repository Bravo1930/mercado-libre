"""Pruebas del módulo ADVERTISING ANALYTICS (MELI GROWTH AI)."""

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
from src.growth.api.advertising_analytics import get_ads_analytics_service, get_ads_auth_service
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.models.competitive_intelligence import GrowthCompetitiveAnalysis
from src.growth.models.meli_integration import GrowthMeliAccountAuth, GrowthMeliOrderSnapshot
from src.growth.services.advertising_analytics_service import AdvertisingAnalyticsService
from src.growth.services.advertising_engine import (
    AdsGuardrailLimits,
    build_budget_reallocation_plan,
    compute_ad_performance_metrics,
)
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "ads_analytics_test.db"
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
    monkeypatch.setattr(settings, "MELI_APP_ID", "1122334455")
    monkeypatch.setattr(settings, "MELI_CLIENT_SECRET", "ads_test_secret_123")
    monkeypatch.setattr(settings, "MELI_API_BASE_URL", "https://api.mercadolibre.com")
    monkeypatch.setattr(settings, "MELI_SITE_ID", "MLM")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_ads_32chars_long")


async def _seed_company(db: AsyncSession, suffix: str) -> tuple[Company, User, UserSession]:
    tenant = Tenant(name=f"TA-{suffix}", slug=f"ta-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()
    company = Company(tenant_id=tenant.id, legal_name=f"Ads {suffix} SA", rfc=f"ADS{uuid4().hex[:9].upper()}"[:13])
    db.add(company)
    user = User(
        email=f"ads-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("AdsPass123!"),
        full_name=f"Ads {suffix}",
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
# 1. Métricas deterministas sin atribuir ventas sin evidencia y respetando topes
# ----------------------------------------------------------------------


def test_ad_metrics_never_attribute_without_evidence_and_respects_guardrails() -> None:
    limits = AdsGuardrailLimits(
        max_daily_budget_mxn=Decimal("1000.00"),
        max_campaign_budget_mxn=Decimal("600.00"),
        max_target_acos_pct=Decimal("20.00"),
        min_acceptable_roas=Decimal("5.00"),
    )

    no_attr = compute_ad_performance_metrics(
        ad_spend=Decimal("250.00"),
        direct_revenue=None,
        indirect_revenue=None,
        explicit_total_revenue=None,
        impressions=None,
        clicks=None,
        attributed_units=None,
        pre_ads_margin_pct=Decimal("30.00"),
        guardrails=limits,
    )
    assert no_attr["attributed_revenue"] is None
    assert no_attr["roas"] is None
    assert no_attr["acos_pct"] is None
    assert no_attr["performance_status"] == "insufficient_attribution"

    recs = build_budget_reallocation_plan(
        campaigns=[
            {
                "campaign_id": 101,
                "campaign_name": "Ganadora",
                "budget": Decimal("580.00"),
                "ad_spend": Decimal("500.00"),
                "attributed_revenue": Decimal("3500.00"),
                "roas": Decimal("7.00"),
                "acos_pct": Decimal("14.29"),
                "performance_status": "profitable",
            },
            {
                "campaign_id": 102,
                "campaign_name": "Deficitaria",
                "budget": Decimal("400.00"),
                "ad_spend": Decimal("400.00"),
                "attributed_revenue": Decimal("600.00"),
                "roas": Decimal("1.50"),
                "acos_pct": Decimal("66.67"),
                "performance_status": "underperforming",
            },
        ],
        guardrails=limits,
    )
    inc_rec = next(r for r in recs if r["campaign_id"] == 101)
    assert inc_rec["recommended_budget"] <= limits.max_campaign_budget_mxn


# ----------------------------------------------------------------------
# 2. Respeto estricto de permisos faltantes en Product Ads
# ----------------------------------------------------------------------


async def test_missing_advertising_permissions_returns_graceful_status_without_fake_data(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_id = 9007199254749501

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "insufficient_scope", "message": "advertising/product_ads required"})

    transport = httpx.MockTransport(handler)
    service = AdvertisingAnalyticsService(http_transport=transport)

    async with db_session_factory() as db:
        company, _, _ = await _seed_company(db, "ads403")
        acct = MeliAccount(
            company_id=company.id,
            meli_user_id=seller_id,
            nickname="NO_ADS_MLM",
            site_id="MLM",
            access_token_enc=encrypt_token("tok"),
            refresh_token_enc=encrypt_token("ref"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(acct)
        await db.flush()
        auth_rec = GrowthMeliAccountAuth(
            company_id=company.id,
            meli_account_id=acct.id,
            meli_user_id=seller_id,
            site_id="MLM",
            granted_scopes=["read", "offline_access"],
            auth_status="authorized",
            read_only_mode=True,
        )
        db.add(auth_rec)
        await db.flush()

        res = await service.analyze_account_ads(db, company_id=company.id, meli_account_id=acct.id)
        assert res["permission_available"] is False
        assert res["campaigns_analyzed"] == 0
        assert res["auto_changes_applied"] is False
        refreshed = (await db.execute(select(GrowthMeliAccountAuth).where(GrowthMeliAccountAuth.id == auth_rec.id))).scalar_one()
        assert refreshed.can_read_ads is False


# ----------------------------------------------------------------------
# 3. Flujo completo: campañas, periodos, atribución vs total, productos, simulador, centro aprobación e IDOR
# ----------------------------------------------------------------------


async def test_full_ads_analytics_period_comparison_products_simulator_recommendations_and_isolation(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_id = 9007199254749601
    advertiser_id = 9007199254749699
    write_requests: list[str] = []
    camp_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal camp_calls
        if request.method != "GET":
            write_requests.append(f"{request.method} {request.url.path}")
        path = request.url.path

        if path == "/advertising/advertisers":
            return httpx.Response(200, json={"advertisers": [{"advertiser_id": advertiser_id, "site_id": "MLM"}]})
        if path == f"/advertising/advertisers/{advertiser_id}/product_ads/campaigns/search":
            camp_calls += 1
            if camp_calls == 1:
                # Periodo actual
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 9007199254740001,
                                "name": "Campaña Ganadora",
                                "status": "active",
                                "budget": 500.0,
                                "currency_id": "MXN",
                                "metrics": {
                                    "cost": 1000.0,
                                    "prints": 25000,
                                    "clicks": 500,
                                    "direct_amount": 5000.0,
                                    "indirect_amount": 1000.0,
                                    "direct_units_quantity": 5,
                                    "indirect_units_quantity": 1,
                                },
                            },
                            {
                                "id": 9007199254740002,
                                "name": "Campaña Deficitaria",
                                "status": "active",
                                "budget": 400.0,
                                "currency_id": "MXN",
                                "metrics": {
                                    "cost": 800.0,
                                    "prints": 10000,
                                    "clicks": 400,
                                    "direct_amount": 1000.0,
                                    "indirect_amount": 0.0,
                                    "direct_units_quantity": 1,
                                    "indirect_units_quantity": 0,
                                },
                            },
                        ]
                    },
                )
            # Periodo anterior
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 9007199254740001,
                            "name": "Campaña Ganadora",
                            "status": "active",
                            "metrics": {"cost": 900.0, "direct_amount": 4500.0, "indirect_amount": 0.0},
                        }
                    ]
                },
            )
        if path == f"/advertising/advertisers/{advertiser_id}/product_ads/ads/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "item_id": "MLM_AD_WIN",
                            "campaign_id": 9007199254740001,
                            "title": "Producto Estrella Ads",
                            "status": "active",
                            "metrics": {
                                "cost": 600.0,
                                "prints": 15000,
                                "clicks": 300,
                                "direct_amount": 4800.0,
                                "direct_units_quantity": 4,
                            },
                        },
                        {
                            "item_id": "MLM_AD_LOSS",
                            "campaign_id": 9007199254740002,
                            "title": "Producto Deficitario Ads",
                            "status": "active",
                            "metrics": {
                                "cost": 800.0,
                                "prints": 9000,
                                "clicks": 350,
                                "direct_amount": 1000.0,
                                "direct_units_quantity": 1,
                            },
                        },
                    ]
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    auth_service = GrowthMeliAuthService(http_transport=transport)
    ads_service = AdvertisingAnalyticsService(auth_service=auth_service, http_transport=transport)

    async with db_session_factory() as db:
        company_a, user_a, sess_a = await _seed_company(db, "adsA")
        company_b, user_b, sess_b = await _seed_company(db, "adsB")

        acct = MeliAccount(
            company_id=company_a.id,
            meli_user_id=seller_id,
            nickname="ADS_PRO_MX",
            site_id="MLM",
            access_token_enc=encrypt_token("tok-ads"),
            refresh_token_enc=encrypt_token("ref-ads"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(acct)
        await db.flush()

        now = datetime.now(timezone.utc)
        # Ventas TOTALES de la cuenta = $20,000 MXN (diferenciadas de $6,000+$1,000 atribuidos)
        db.add(
            GrowthMeliOrderSnapshot(
                company_id=company_a.id,
                meli_account_id=acct.id,
                meli_order_id=9007199254749991,
                status="paid",
                currency_id="MXN",
                total_amount=Decimal("20000.00"),
                order_items=[],
                payments=[],
                meli_date_created=now - timedelta(days=5),
                last_synced_at=now,
            )
        )
        # Márgenes reales pre-Ads (35% en ganador, 20% en deficitario -> ACOS 80% supera 20%)
        for iid, margin in (("MLM_AD_WIN", Decimal("35.00")), ("MLM_AD_LOSS", Decimal("20.00"))):
            db.add(
                GrowthCompetitiveAnalysis(
                    company_id=company_a.id,
                    meli_account_id=acct.id,
                    meli_item_id=iid,
                    is_latest=True,
                    title=iid,
                    my_price=Decimal("1000.00"),
                    net_margin_pct=margin,
                    data_availability={},
                    confidence_score=85,
                    confidence_level="high",
                    opportunity_score=75,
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
    app.dependency_overrides[get_ads_auth_service] = lambda: auth_service
    app.dependency_overrides[get_ads_analytics_service] = lambda: ads_service

    headers_a = {"Authorization": f"Bearer {jwt_a}", "X-Company-Id": str(comp_a_id)}
    headers_b = {"Authorization": f"Bearer {jwt_b}", "X-Company-Id": str(comp_b_id)}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        # 1. Configurar límites de inversión
        g_resp = await http.put(
            f"/api/v1/growth/ads/accounts/{acct_id}/guardrails",
            json={
                "max_daily_budget_mxn": 2000.0,
                "max_monthly_budget_mxn": 60000.0,
                "max_campaign_budget_mxn": 800.0,
                "max_target_acos_pct": 25.0,
                "min_acceptable_roas": 4.0,
            },
            headers=headers_a,
        )
        assert g_resp.status_code == 200

        # 2. Analizar Product Ads (solo lectura)
        an_resp = await http.post(f"/api/v1/growth/ads/accounts/{acct_id}/analyze", json={"days": 30}, headers=headers_a)
        assert an_resp.status_code == 200
        an = an_resp.json()
        assert an["permission_available"] is True
        assert an["campaigns_analyzed"] == 2
        assert an["products_analyzed"] == 2
        assert an["recommendations_generated"] >= 2
        assert an["auto_changes_applied"] is False
        assert write_requests == []

        camps = (await http.get("/api/v1/growth/ads/campaigns", headers=headers_a)).json()
        win_c = next(c for c in camps if c["campaign_name"] == "Campaña Ganadora")
        loss_c = next(c for c in camps if c["campaign_name"] == "Campaña Deficitaria")
        assert win_c["performance_status"] == "profitable"
        assert loss_c["performance_status"] == "underperforming"
        assert Decimal(str(win_c["attributed_revenue"])) == Decimal("6000.00")
        assert Decimal(str(win_c["total_account_revenue_period"])) == Decimal("20000.00")
        assert Decimal(str(win_c["attributed_share_of_total_pct"])) == Decimal("30.00")
        assert win_c["period_comparison"]["available"] is True

        prods = (await http.get("/api/v1/growth/ads/products", headers=headers_a)).json()
        tags = {p["meli_item_id"]: p["efficiency_tag"] for p in prods}
        assert tags["MLM_AD_WIN"] == "star_winner"
        assert tags["MLM_AD_LOSS"] == "overspending_vs_margin"

        # 3. Simulador de inversión (dentro vs fuera de límite)
        sim_ok = await http.post(
            f"/api/v1/growth/ads/accounts/{acct_id}/simulate",
            json={"daily_budget_mxn": 600.0, "days": 30},
            headers=headers_a,
        )
        assert sim_ok.status_code == 200 and sim_ok.json()["within_limits"] is True

        sim_over = await http.post(
            f"/api/v1/growth/ads/accounts/{acct_id}/simulate",
            json={"daily_budget_mxn": 2500.0, "days": 30},
            headers=headers_a,
        )
        assert sim_over.status_code == 200 and sim_over.json()["within_limits"] is False

        # 4. Centro de Recomendaciones: bloquear exceder tope de campaña ($800) y aprobar dentro del límite
        recs = (await http.get("/api/v1/growth/ads/recommendations", headers=headers_a)).json()
        realloc_rec = next(r for r in recs if r["recommendation_type"] == "reallocate_budget")

        over_dec = await http.post(
            f"/api/v1/growth/ads/recommendations/{realloc_rec['id']}/decision",
            json={"action": "modify_and_approve", "approved_budget": 1200.0},
            headers=headers_a,
        )
        assert over_dec.status_code == 422

        ok_dec = await http.post(
            f"/api/v1/growth/ads/recommendations/{realloc_rec['id']}/decision",
            json={"action": "approve", "notes": "Aprobado por comité semanal"},
            headers=headers_a,
        )
        assert ok_dec.status_code == 200
        assert ok_dec.json()["approval_status"] == "approved"
        assert ok_dec.json()["applied_to_meli"] is False
        assert write_requests == []

        # 5. Aislamiento multiempresa (Company B -> 404)
        idor = await http.post(
            f"/api/v1/growth/ads/recommendations/{realloc_rec['id']}/decision",
            json={"action": "approve"},
            headers=headers_b,
        )
        assert idor.status_code == 404


# ----------------------------------------------------------------------
# 4. Integridad frontend SPA Advertising Analytics
# ----------------------------------------------------------------------


def test_advertising_analytics_ui_js_imports_and_route_registered() -> None:
    import posixpath
    import re

    js_root = Path(__file__).resolve().parent.parent.parent / "src" / "static" / "js"

    def exports_of(path: Path) -> set[str]:
        src = path.read_text(encoding="utf-8")
        names = set(re.findall(r"^export (?:async )?function (\w+)", src, re.M))
        names |= set(re.findall(r"^export (?:const|let|var|class) (\w+)", src, re.M))
        return names

    files = {p.relative_to(js_root).as_posix(): exports_of(p) for p in js_root.rglob("*.js")}
    view_src = (js_root / "views" / "advertising_analytics.js").read_text(encoding="utf-8")
    for match in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", view_src):
        names = [n.strip().split(" as ")[0].strip() for n in match.group(1).split(",") if n.strip()]
        # Fix 20: los imports llevan ?v=<BUILD_ID>; se ignora el query.
        resolved = posixpath.normpath(posixpath.join("views", match.group(2).split("?", 1)[0]))
        assert resolved in files
        for name in names:
            assert name in files[resolved]

    assert "ads_analytics: renderAdvertisingAnalytics" in (js_root / "app.js").read_text(encoding="utf-8")
    assert 'id: "ads_analytics"' in (js_root / "components" / "sidebar.js").read_text(encoding="utf-8")
