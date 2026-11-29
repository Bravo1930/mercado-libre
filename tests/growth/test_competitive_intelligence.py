"""Pruebas del módulo de Inteligencia Competitiva (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.core.config import get_settings
from src.core.database import get_db
from src.core.security import create_access_token, encrypt_token, hash_password
from src.growth.api.competitive_intelligence import get_competitive_auth_service, get_competitive_service
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.models.competitive_intelligence import (
    GrowthComparableProduct,
    GrowthCompetitiveAnalysis,
)
from src.growth.models.meli_integration import (
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
)
from src.growth.services.competitive_engine import (
    compute_comparable_stats,
    compute_confidence,
    compute_opportunity_and_classification,
    compute_unit_economics,
)
from src.growth.services.competitive_intelligence_service import CompetitiveIntelligenceService
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductSKU, ProductVariant
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "competitive_test.db"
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
    monkeypatch.setattr(settings, "MELI_APP_ID", "9988776655")
    monkeypatch.setattr(settings, "MELI_CLIENT_SECRET", "comp_test_secret_123")
    monkeypatch.setattr(settings, "MELI_API_BASE_URL", "https://api.mercadolibre.com")
    monkeypatch.setattr(settings, "MELI_SITE_ID", "MLM")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_competitive_32chars")


async def _seed_company(db: AsyncSession, suffix: str) -> tuple[Company, User, UserSession]:
    tenant = Tenant(name=f"T-{suffix}", slug=f"t-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()

    company = Company(
        tenant_id=tenant.id,
        legal_name=f"Comercial {suffix} SA",
        rfc=f"COM{uuid4().hex[:9].upper()}"[:13],
    )
    db.add(company)

    user = User(
        email=f"ci-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("SecretPass123!"),
        full_name=f"User {suffix}",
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
# 1. No confundir precio competitivo con rentabilidad (motor matemático)
# ----------------------------------------------------------------------


def test_price_gap_unprofitable_to_match_is_rejected() -> None:
    comp_stats = compute_comparable_stats(
        Decimal("500.00"),
        [Decimal("410.00"), Decimal("435.00"), Decimal("460.00")],
    )
    assert comp_stats["price_position"] == "most_expensive"
    assert comp_stats["comp_min_price"] == Decimal("410.00")

    economics = compute_unit_economics(
        my_price=Decimal("500.00"),
        unit_cost=Decimal("340.00"),
        cost_source="erp_variant_cogs",
        commission_amount=Decimal("75.00"),
        commission_pct=Decimal("0.1500"),
        fixed_fee_amount=Decimal("0.00"),
        commission_source="meli_listing_prices",
        shipping_cost=Decimal("60.00"),
        shipping_source="meli_shipping_options",
        comp_min_price=comp_stats["comp_min_price"],
    )

    assert economics.net_margin_mxn == Decimal("25.00")
    assert economics.profitable_at_current_price is True
    # Igualar a $410 deja: 410 - 340 - 61.50 - 60 = -51.50 MXN -> pérdida
    assert economics.profitable_to_match_min_comp is False
    assert economics.margin_at_min_comp_mxn == Decimal("-51.50")

    conf_score, conf_level, _ = compute_confidence(
        has_cost=True,
        has_commission=True,
        has_shipping=True,
        comparable_count=3,
        has_own_orders=False,
        has_own_visits=False,
        has_attributes_or_catalog=True,
        trends_available=False,
    )
    score, breakdown, classification, growth_pot, _, recs = compute_opportunity_and_classification(
        economics=economics,
        comp_stats=comp_stats,
        catalog_opportunity=False,
        attributes_completeness_ratio=0.9,
        own_orders_30d=None,
        own_visits_30d=None,
        trend_match_count=0,
        confidence_score=conf_score,
    )

    assert conf_level == "high"
    assert classification == "uncompetitive_unprofitable"
    assert growth_pot is False
    assert breakdown["price_competitiveness_pts"] == 5
    assert 0 <= score <= 100
    assert any(r["type"] == "do_not_match_price_war" for r in recs)


# ----------------------------------------------------------------------
# 2. Transparencia ante datos faltantes: nunca inventar costos, ventas o visitas
# ----------------------------------------------------------------------


async def test_missing_cost_visits_and_trends_explicitly_flagged(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_id = 9007199254741234

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/items/MLM500":
            return httpx.Response(200, json={"id": "MLM500", "attributes": []})
        if path == "/sites/MLM/listing_prices":
            return httpx.Response(404, json={"error": "not_found"})
        if path == "/items/MLM500/shipping_options":
            return httpx.Response(403, json={"error": "forbidden"})
        if path == "/sites/MLM/search":
            return httpx.Response(200, json={"results": []})
        if path == "/products/search":
            return httpx.Response(200, json={"results": []})
        if path.startswith("/trends/"):
            return httpx.Response(403, json={"error": "forbidden"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    service = CompetitiveIntelligenceService(http_transport=transport)

    async with db_session_factory() as db:
        company, _, _ = await _seed_company(db, "missing")
        acct = MeliAccount(
            company_id=company.id,
            meli_user_id=seller_id,
            nickname="SELLER_MISSING",
            site_id="MLM",
            access_token_enc=encrypt_token("tok"),
            refresh_token_enc=encrypt_token("ref"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(acct)
        await db.flush()

        listing = GrowthMeliListing(
            company_id=company.id,
            meli_account_id=acct.id,
            meli_item_id="MLM500",
            meli_user_id=seller_id,
            title="Producto Sin Costo Ni Comparables",
            category_id="MLM1051",
            status="active",
            currency_id="MXN",
            price=Decimal("399.00"),
            free_shipping=True,
            last_synced_at=datetime.now(timezone.utc),
        )
        db.add(listing)
        await db.flush()

        res = await service.analyze_account(db, company_id=company.id, meli_account_id=acct.id)
        await db.commit()

        assert res["listings_analyzed"] == 1
        row = (
            await db.execute(select(GrowthCompetitiveAnalysis).where(GrowthCompetitiveAnalysis.meli_item_id == "MLM500"))
        ).scalar_one()

        assert row.cost_source == "unavailable"
        assert row.unit_cost is None
        assert row.net_margin_mxn is None
        assert row.commission_source == "unavailable"
        assert row.shipping_source == "unavailable"
        assert row.own_orders_30d is None
        assert row.own_visits_30d is None
        assert row.trends_available is False
        assert row.demand_evidence_level == "no_evidence"
        assert row.classification == "insufficient_data"
        assert row.confidence_level == "low"
        assert row.data_availability["third_party_sales_or_visits_invented"] is False
        assert len(row.data_availability["missing_fields"]) >= 5


# ----------------------------------------------------------------------
# 3. Análisis completo, catálogo, tendencias, historial, filtros, CSV y aislamiento
# ----------------------------------------------------------------------


async def test_full_competitive_analysis_catalog_trends_growth_history_filters_reports_and_isolation(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_a_id = 9007199254745001
    write_requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            write_requests.append(f"{request.method} {request.url.path}")
        path = request.url.path

        if path == "/items/MLM2001":
            return httpx.Response(
                200,
                json={
                    "id": "MLM2001",
                    "catalog_listing": False,
                    "attributes": [
                        {"id": "BRAND", "name": "Marca", "value_name": "Sony"},
                        {"id": "MODEL", "name": "Modelo", "value_name": "WH-1000"},
                        {"id": "COLOR", "name": "Color", "value_name": "Negro"},
                    ],
                },
            )
        if path == "/items/MLM2002":
            return httpx.Response(
                200,
                json={
                    "id": "MLM2002",
                    "catalog_listing": False,
                    "attributes": [{"id": "BRAND", "name": "Marca", "value_name": "Genérica"}],
                },
            )
        if path == "/sites/MLM/listing_prices":
            price = float(request.url.params.get("price", "0"))
            return httpx.Response(
                200,
                json=[
                    {
                        "listing_type_id": "gold_special",
                        "sale_fee_amount": round(price * 0.15, 2),
                        "sale_fee_details": {"percentage_fee": 15.0, "fixed_fee": 0.0, "gross_amount": round(price * 0.15, 2)},
                    }
                ],
            )
        if path in ("/items/MLM2001/shipping_options", "/items/MLM2002/shipping_options"):
            return httpx.Response(200, json={"options": [{"list_cost": 90.0}]})
        if path == "/products/search":
            q = request.url.params.get("q", "").lower()
            if "audifonos" in q or "audífonos" in q or "sony" in q:
                return httpx.Response(200, json={"results": [{"id": "MLM_CAT_99", "name": "Audífonos Sony WH-1000 Negro"}]})
            return httpx.Response(200, json={"results": []})
        if path == "/sites/MLM/search":
            q = request.url.params.get("q", "").lower()
            if "sony" in q or "aud" in q:
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            # Propia debe ser excluida
                            {"id": "MLM2001", "title": "Audifonos Sony WH-1000 Negro", "price": 2200.0, "seller": {"id": seller_a_id}},
                            {"id": "MLM_COMP_1", "title": "Audifonos Sony WH-1000 Negro", "price": 2050.0, "category_id": "MLM1051", "seller": {"id": 8881}, "shipping": {"free_shipping": True, "logistic_type": "fulfillment"}, "attributes": [{"id": "GTIN", "value_name": "12345"}]},
                            {"id": "MLM_COMP_2", "title": "Audifonos Sony WH-1000 Pro", "price": 2350.0, "category_id": "MLM1051", "seller": {"id": 8882}, "shipping": {"free_shipping": True}},
                            {"id": "MLM_COMP_3", "title": "Audifonos Sony WH-1000 Original", "price": 2490.0, "category_id": "MLM1051", "seller": {"id": 8883}, "shipping": {"free_shipping": False}},
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"id": "MLM_COMP_9", "title": "Funda Basica Genérica", "price": 180.0, "category_id": "MLM1052", "seller": {"id": 9991}, "shipping": {"free_shipping": False}}
                    ]
                },
            )
        if path == "/trends/MLM/MLM1051":
            return httpx.Response(200, json=[{"keyword": "audifonos sony wh-1000", "url": "https://listado.mercadolibre.com.mx/audifonos-sony"}])
        if path == "/trends/MLM/MLM1052":
            return httpx.Response(404, json={"error": "not_found"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    auth_service = GrowthMeliAuthService(http_transport=transport)
    comp_service = CompetitiveIntelligenceService(auth_service=auth_service, http_transport=transport)

    async with db_session_factory() as db:
        company_a, user_a, sess_a = await _seed_company(db, "A")
        company_b, user_b, sess_b = await _seed_company(db, "B")

        acct_a = MeliAccount(
            company_id=company_a.id,
            meli_user_id=seller_a_id,
            nickname="TIENDA_TOP_MX",
            site_id="MLM",
            access_token_enc=encrypt_token("tok-a"),
            refresh_token_enc=encrypt_token("ref-a"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=4),
            is_active=True,
        )
        db.add(acct_a)
        await db.flush()

        # Catálogo ERP con costos reales para ambos productos
        p1 = Product(company_id=company_a.id, name="Audifonos Sony WH-1000", cost_price=1100.0)
        p2 = Product(company_id=company_a.id, name="Funda Basica", cost_price=220.0)
        db.add_all([p1, p2])
        await db.flush()
        v1 = ProductVariant(company_id=company_a.id, product_id=p1.id, variant_name="Negro", sku="SKU-WH1000", cogs_cost=1100.0)
        v2 = ProductVariant(company_id=company_a.id, product_id=p2.id, variant_name="Unica", sku="SKU-FUNDA", cogs_cost=220.0)
        db.add_all([v1, v2])
        await db.flush()
        db.add_all([
            ProductSKU(company_id=company_a.id, meli_account_id=acct_a.id, variant_id=v1.id, meli_item_id="MLM2001", seller_sku="SKU-WH1000", price=2200.0),
            ProductSKU(company_id=company_a.id, meli_account_id=acct_a.id, variant_id=v2.id, meli_item_id="MLM2002", seller_sku="SKU-FUNDA", price=190.0),
        ])

        now = datetime.now(timezone.utc)
        db.add_all([
            GrowthMeliListing(
                company_id=company_a.id,
                meli_account_id=acct_a.id,
                meli_item_id="MLM2001",
                meli_user_id=seller_a_id,
                title="Audifonos Sony WH-1000 Negro",
                category_id="MLM1051",
                listing_type_id="gold_special",
                status="active",
                currency_id="MXN",
                price=Decimal("2200.00"),
                free_shipping=True,
                last_synced_at=now,
            ),
            GrowthMeliListing(
                company_id=company_a.id,
                meli_account_id=acct_a.id,
                meli_item_id="MLM2002",
                meli_user_id=seller_a_id,
                title="Funda Basica Generica",
                category_id="MLM1052",
                listing_type_id="gold_special",
                status="active",
                currency_id="MXN",
                price=Decimal("190.00"),
                free_shipping=True,
                last_synced_at=now,
            ),
            GrowthMeliSyncCursor(
                company_id=company_a.id,
                meli_account_id=acct_a.id,
                resource_type="orders",
                status="completed",
                last_completed_at=now,
            ),
            GrowthMeliSyncCursor(
                company_id=company_a.id,
                meli_account_id=acct_a.id,
                resource_type="visits",
                status="completed",
                last_completed_at=now,
            ),
            GrowthMeliOrderSnapshot(
                company_id=company_a.id,
                meli_account_id=acct_a.id,
                meli_order_id=9007199254749001,
                status="paid",
                currency_id="MXN",
                total_amount=Decimal("4400.00"),
                order_items=[{"item_id": "MLM2001", "quantity": 2}],
                payments=[],
                meli_date_created=now - timedelta(days=3),
                last_synced_at=now,
            ),
            GrowthMeliOrderSnapshot(
                company_id=company_a.id,
                meli_account_id=acct_a.id,
                meli_order_id=9007199254749002,
                status="paid",
                currency_id="MXN",
                total_amount=Decimal("2200.00"),
                order_items=[{"item_id": "MLM2001", "quantity": 1}],
                payments=[],
                meli_date_created=now - timedelta(days=1),
                last_synced_at=now,
            ),
            GrowthMeliVisitMetric(
                company_id=company_a.id,
                meli_account_id=acct_a.id,
                meli_item_id="MLM2001",
                metric_date=now.date(),
                visits_count=120,
                source_endpoint="/visits/items",
                observed_at=now,
            ),
        ])
        await db.commit()
        acct_a_id = acct_a.id
        comp_a_id = company_a.id
        comp_b_id = company_b.id
        jwt_a = create_access_token({"sub": str(user_a.id), "jti": sess_a.token_jti})
        jwt_b = create_access_token({"sub": str(user_b.id), "jti": sess_b.token_jti})

    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_competitive_auth_service] = lambda: auth_service
    app.dependency_overrides[get_competitive_service] = lambda: comp_service

    headers_a = {"Authorization": f"Bearer {jwt_a}", "X-Company-Id": str(comp_a_id)}
    headers_b = {"Authorization": f"Bearer {jwt_b}", "X-Company-Id": str(comp_b_id)}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        # Dos corridas para verificar historial de análisis + is_latest
        run1 = await http.post(f"/api/v1/growth/competitive/accounts/{acct_a_id}/analyze", json={}, headers=headers_a)
        assert run1.status_code == 200
        assert run1.json()["listings_analyzed"] == 2
        assert run1.json()["read_only_no_changes_executed"] is True

        run2 = await http.post(f"/api/v1/growth/competitive/accounts/{acct_a_id}/analyze", json={}, headers=headers_a)
        assert run2.status_code == 200

        # Verificar que nunca hubo requests de escritura hacia MeLi
        assert write_requests == []

        # Filtros: growth_potential=true y catalog_opportunity=true debe traer MLM2001
        filtered = await http.get(
            "/api/v1/growth/competitive/analyses",
            params={"account_id": str(acct_a_id), "growth_potential": True, "catalog_opportunity": True, "min_score": 60},
            headers=headers_a,
        )
        assert filtered.status_code == 200
        items = filtered.json()
        assert len(items) == 1
        mlm2001 = items[0]
        assert mlm2001["meli_item_id"] == "MLM2001"
        assert mlm2001["opportunity_score"] >= 70
        assert mlm2001["confidence_level"] == "high"
        assert mlm2001["catalog_opportunity"] is True
        assert mlm2001["growth_potential"] is True
        assert mlm2001["trends_available"] is True
        assert mlm2001["own_orders_30d"] == 2
        assert mlm2001["own_visits_30d"] == 120
        assert mlm2001["comparable_count"] == 3  # excluyó MLM2001 propio

        # MLM2002 debe clasificarse como margin_at_risk (precio 190 < COGS 220 + tarifa + envío)
        risk_res = await http.get(
            "/api/v1/growth/competitive/analyses",
            params={"classification": "margin_at_risk"},
            headers=headers_a,
        )
        assert risk_res.status_code == 200
        assert len(risk_res.json()) == 1
        assert risk_res.json()[0]["meli_item_id"] == "MLM2002"

        # Detalle con comparables reales
        detail_resp = await http.get(f"/api/v1/growth/competitive/analyses/{mlm2001['id']}", headers=headers_a)
        assert detail_resp.status_code == 200
        assert len(detail_resp.json()["comparables"]) == 3
        assert all(c["comparable_item_id"] != "MLM2001" for c in detail_resp.json()["comparables"])

        # Historial de análisis: deben existir 2 entradas cronológicas
        hist_resp = await http.get(
            f"/api/v1/growth/competitive/accounts/{acct_a_id}/listings/MLM2001/history",
            headers=headers_a,
        )
        assert hist_resp.status_code == 200
        assert len(hist_resp.json()) == 2
        assert sum(1 for x in hist_resp.json() if x["is_latest"]) == 1

        # Reporte JSON y Exportación CSV
        rep_resp = await http.get("/api/v1/growth/competitive/report", headers=headers_a)
        assert rep_resp.status_code == 200
        rep = rep_resp.json()
        assert rep["total_listings_analyzed"] == 2
        assert rep["margin_at_risk_count"] == 1
        assert rep["catalog_opportunities_count"] == 1

        csv_resp = await http.get("/api/v1/growth/competitive/report/export", headers=headers_a)
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        assert "MLM2001" in csv_resp.text and "MLM2002" in csv_resp.text

        # Aislamiento multiempresa (Company B NO puede ver análisis ni reportes de Company A)
        idor_detail = await http.get(f"/api/v1/growth/competitive/analyses/{mlm2001['id']}", headers=headers_b)
        assert idor_detail.status_code == 404
        rep_b = await http.get("/api/v1/growth/competitive/report", headers=headers_b)
        assert rep_b.status_code == 200
        assert rep_b.json()["total_listings_analyzed"] == 0

    async with db_session_factory() as verify_db:
        total_comp = (await verify_db.execute(select(func.count(GrowthComparableProduct.id)))).scalar_one()
        assert total_comp >= 6


def test_competitive_ui_js_imports_and_route_registered() -> None:
    """Verifica que la vista SPA de Inteligencia Competitiva resuelve todos sus imports ES."""
    import posixpath
    import re

    js_root = Path(__file__).resolve().parent.parent.parent / "src" / "static" / "js"

    def exports_of(path: Path) -> set[str]:
        src = path.read_text(encoding="utf-8")
        names = set(re.findall(r"^export (?:async )?function (\w+)", src, re.M))
        names |= set(re.findall(r"^export (?:const|let|var|class) (\w+)", src, re.M))
        return names

    files = {p.relative_to(js_root).as_posix(): exports_of(p) for p in js_root.rglob("*.js")}
    for target_file in ("views/competitive_intelligence.js", "app.js", "components/sidebar.js"):
        src = (js_root / target_file).read_text(encoding="utf-8")
        for match in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", src):
            names = [n.strip().split(" as ")[0].strip() for n in match.group(1).split(",") if n.strip()]
            # Fix 20: los imports llevan ?v=<BUILD_ID>; se ignora el query.
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(target_file), match.group(2).split("?", 1)[0]))
            assert resolved in files, f"{target_file} apunta a módulo inexistente: {resolved}"
            for name in names:
                assert name in files[resolved], f"{name} faltante en {resolved}"

    app_src = (js_root / "app.js").read_text(encoding="utf-8")
    sidebar_src = (js_root / "components" / "sidebar.js").read_text(encoding="utf-8")
    icons_src = (js_root / "icons.js").read_text(encoding="utf-8")
    assert "competitive: renderCompetitiveIntelligence" in app_src
    assert 'id: "competitive"' in sidebar_src
    assert "competitive:" in icons_src
