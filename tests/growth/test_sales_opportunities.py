"""Pruebas del módulo SALES OPPORTUNITIES (MELI GROWTH AI)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.core.config import get_settings
from src.core.database import get_db
from src.core.security import create_access_token, encrypt_token, hash_password
from src.growth.models.competitive_intelligence import GrowthCompetitiveAnalysis
from src.growth.models.listing_optimizer import GrowthListingOptimization
from src.growth.models.meli_integration import (
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
)
from src.growth.services.sales_opportunities_engine import (
    ListingSignalContext,
    detect_opportunities_for_listing,
)
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductSKU, ProductVariant
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "sales_opps_test.db"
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
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_opps_32chars_long")


async def _seed_company(db: AsyncSession, suffix: str) -> tuple[Company, User, UserSession]:
    tenant = Tenant(name=f"TS-{suffix}", slug=f"ts-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()
    company = Company(tenant_id=tenant.id, legal_name=f"Oport {suffix} SA", rfc=f"OPP{uuid4().hex[:9].upper()}"[:13])
    db.add(company)
    user = User(
        email=f"so-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("OppsPass123!"),
        full_name=f"Exec {suffix}",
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
# 1. Detector determinista: 10 señales, correlación vs causalidad, sin datos ficticios
# ----------------------------------------------------------------------


def test_all_10_signals_detected_with_causality_and_no_fake_data() -> None:
    # Caso A: muchas visitas, pocas ventas, ventas decrecientes y falta precio competencia -> requiere_investigacion
    ctx_a = ListingSignalContext(
        product_name="Licuadora Pro",
        seller_sku="SKU-LIC-1",
        meli_item_id="MLM100",
        price=Decimal("1200.00"),
        available_quantity=2,
        warehouse_available=3,
        min_stock=5,
        safety_stock=4,
        units_7d=0,
        units_14d=1,
        units_prev_14d=6,
        units_30d=7,
        units_prev_30d=None,
        history_days_covered=30,
        visits_30d=600,
        net_margin_pct=Decimal("28.00"),
        net_profit_mxn=Decimal("336.00"),
        comp_median_price=None,
        is_uncompetitive=False,
        quality_score=55,
        quality_errors_count=2,
        catalog_opportunity=True,
        missing_mandatory_attrs_count=1,
        has_active_promo=False,
        min_profitable_price=Decimal("950.00"),
        trends_matched=[],
        missing_data_fields=["Sin análisis de competencia observable"],
    )
    res_a = detect_opportunities_for_listing(ctx_a)
    types_a = {r["opportunity_type"] for r in res_a}
    assert {
        "high_visits_low_sales",
        "declining_sales",
        "low_inventory",
        "replenishment_needed",
        "high_margin",
        "low_listing_quality",
        "optimization_opportunity",
    }.issubset(types_a)
    # Con solo 30 días y sin tendencias, NO debe inventar estacionalidad
    assert "seasonality" not in types_a

    hv = next(r for r in res_a if r["opportunity_type"] == "high_visits_low_sales")
    assert hv["classification"] == "requiere_investigacion"
    assert "correlaci" in hv["causality_note"].lower()

    # Caso B: ventas crecientes + estacionalidad real (>=45d) + oportunidad promoción
    ctx_b = ListingSignalContext(
        product_name="Ventilador Torre",
        seller_sku="SKU-VEN-2",
        meli_item_id="MLM200",
        price=Decimal("1500.00"),
        available_quantity=40,
        warehouse_available=50,
        min_stock=10,
        safety_stock=10,
        units_7d=8,
        units_14d=12,
        units_prev_14d=5,
        units_30d=22,
        units_prev_30d=10,
        history_days_covered=55,
        visits_30d=None,  # Visitas ausentes -> NO debe inventar high_visits_low_sales
        net_margin_pct=Decimal("26.00"),
        net_profit_mxn=Decimal("390.00"),
        comp_median_price=Decimal("1520.00"),
        is_uncompetitive=False,
        quality_score=88,
        quality_errors_count=0,
        catalog_opportunity=False,
        missing_mandatory_attrs_count=0,
        has_active_promo=False,
        min_profitable_price=Decimal("1200.00"),
        trends_matched=["ventilador torre"],
        missing_data_fields=["Visitas propias no disponibles/autorizadas"],
    )
    res_b = detect_opportunities_for_listing(ctx_b)
    types_b = {r["opportunity_type"] for r in res_b}
    assert {"growing_sales", "seasonality", "promotion_opportunity", "high_margin"}.issubset(types_b)
    assert "high_visits_low_sales" not in types_b


# ----------------------------------------------------------------------
# 2. Scan end-to-end, Top 20 ranking, Panel Ejecutivo, Filtros e IDOR
# ----------------------------------------------------------------------


async def test_opportunities_scan_top20_ranking_executive_panel_and_isolation(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_id = 9007199254749111

    async with db_session_factory() as db:
        company_a, user_a, sess_a = await _seed_company(db, "execA")
        company_b, user_b, sess_b = await _seed_company(db, "execB")

        acct = MeliAccount(
            company_id=company_a.id,
            meli_user_id=seller_id,
            nickname="EXEC_MLM",
            site_id="MLM",
            access_token_enc=encrypt_token("tok"),
            refresh_token_enc=encrypt_token("ref"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=4),
            is_active=True,
        )
        db.add(acct)
        await db.flush()

        now = datetime.now(timezone.utc)
        db.add_all([
            GrowthMeliSyncCursor(company_id=company_a.id, meli_account_id=acct.id, resource_type="orders", status="completed", last_completed_at=now),
            GrowthMeliSyncCursor(company_id=company_a.id, meli_account_id=acct.id, resource_type="visits", status="completed", last_completed_at=now),
            # Orden antigua (>45d) para habilitar historia estacional real
            GrowthMeliOrderSnapshot(
                company_id=company_a.id,
                meli_account_id=acct.id,
                meli_order_id=9007199254749900,
                status="paid",
                currency_id="MXN",
                total_amount=Decimal("2000.00"),
                order_items=[{"item_id": "MLM_OP_1", "quantity": 2}],
                payments=[],
                meli_date_created=now - timedelta(days=50),
                last_synced_at=now,
            ),
        ])

        # Creamos 25 productos para probar que el ranking Top 20 acota exactamente a 20 únicos
        for idx in range(1, 26):
            iid = f"MLM_OP_{idx}"
            sku_code = f"SKU-OP-{idx:02d}"
            p = Product(company_id=company_a.id, name=f"Producto Growth {idx}", cost_price=300.0)
            db.add(p)
            await db.flush()
            v = ProductVariant(company_id=company_a.id, product_id=p.id, variant_name="Std", sku=sku_code, cogs_cost=300.0)
            db.add(v)
            await db.flush()
            db.add(ProductSKU(company_id=company_a.id, meli_account_id=acct.id, variant_id=v.id, meli_item_id=iid, seller_sku=sku_code, price=800.0))

            db.add(
                GrowthMeliListing(
                    company_id=company_a.id,
                    meli_account_id=acct.id,
                    meli_item_id=iid,
                    meli_user_id=seller_id,
                    seller_custom_field=sku_code,
                    title=f"Producto Growth {idx}",
                    status="active",
                    currency_id="MXN",
                    price=Decimal("800.00"),
                    available_quantity=2 if idx <= 10 else 25,
                    last_synced_at=now,
                )
            )
            db.add(
                GrowthMeliOrderSnapshot(
                    company_id=company_a.id,
                    meli_account_id=acct.id,
                    meli_order_id=9007199254749900 + idx,
                    status="paid",
                    currency_id="MXN",
                    total_amount=Decimal("2400.00"),
                    order_items=[{"item_id": iid, "quantity": 4 if idx <= 5 else 2}],
                    payments=[],
                    meli_date_created=now - timedelta(days=3),
                    last_synced_at=now,
                )
            )
            db.add(
                GrowthMeliVisitMetric(
                    company_id=company_a.id,
                    meli_account_id=acct.id,
                    meli_item_id=iid,
                    metric_date=now.date(),
                    visits_count=300 if idx <= 3 else 40,
                    source_endpoint="/visits/items",
                    observed_at=now,
                )
            )
            db.add(
                GrowthCompetitiveAnalysis(
                    company_id=company_a.id,
                    meli_account_id=acct.id,
                    meli_item_id=iid,
                    is_latest=True,
                    title=f"Producto Growth {idx}",
                    my_price=Decimal("800.00"),
                    net_margin_mxn=Decimal("220.00"),
                    net_margin_pct=Decimal("27.50"),
                    comp_median_price=Decimal("780.00"),
                    comparable_count=3,
                    catalog_opportunity=(idx % 2 == 0),
                    data_availability={},
                    confidence_score=85,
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
            db.add(
                GrowthListingOptimization(
                    company_id=company_a.id,
                    meli_account_id=acct.id,
                    meli_item_id=iid,
                    version_number=1,
                    is_latest=True,
                    original_title=f"Producto Growth {idx}",
                    original_description="Desc",
                    original_pictures=[],
                    original_attributes=[],
                    overall_quality_score=52 if idx <= 4 else 85,
                    quality_classification="needs_improvement" if idx <= 4 else "excellent",
                    publication_errors=[{"code": "low_res", "severity": "high", "message": "Baja res"}] if idx <= 4 else [],
                    proposed_primary_title=f"Producto Growth {idx}",
                    proposed_description="Desc",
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
    headers_a = {"Authorization": f"Bearer {jwt_a}", "X-Company-Id": str(comp_a_id)}
    headers_b = {"Authorization": f"Bearer {jwt_b}", "X-Company-Id": str(comp_b_id)}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        scan = await http.post(f"/api/v1/growth/opportunities/accounts/{acct_id}/scan", json={}, headers=headers_a)
        assert scan.status_code == 200
        scan_data = scan.json()
        assert scan_data["listings_scanned"] == 25
        assert scan_data["opportunities_detected"] >= 25

        # Top 20 exacto y ordenado descendente por priority_score
        top20 = (await http.get("/api/v1/growth/opportunities/top20", headers=headers_a)).json()
        assert len(top20) == 20
        assert [t["rank"] for t in top20] == list(range(1, 21))
        scores = [t["opportunity"]["priority_score"] for t in top20]
        assert scores == sorted(scores, reverse=True)
        first = top20[0]["opportunity"]
        for req_field in (
            "product_name",
            "seller_sku",
            "meli_item_id",
            "detected_problem",
            "evidence",
            "recommendation",
            "estimated_impact_detail",
            "risk_level",
            "confidence_level",
            "proposed_action",
        ):
            assert first[req_field] is not None

        # Panel ejecutivo
        panel = (await http.get("/api/v1/growth/opportunities/executive-panel", headers=headers_a)).json()
        assert panel["total_opportunities"] == scan_data["opportunities_detected"]
        assert panel["high_opportunities"] > 0
        assert len(panel["top_20_ranking"]) == 20

        # Actualizar estado de oportunidad + verificar aislamiento multiempresa
        opp_id = first["id"]
        upd = await http.patch(
            f"/api/v1/growth/opportunities/{opp_id}/status",
            json={"action_status": "reviewed"},
            headers=headers_a,
        )
        assert upd.status_code == 200
        assert upd.json()["action_status"] == "reviewed"

        idor = await http.patch(
            f"/api/v1/growth/opportunities/{opp_id}/status",
            json={"action_status": "dismissed"},
            headers=headers_b,
        )
        assert idor.status_code == 404
        panel_b = (await http.get("/api/v1/growth/opportunities/executive-panel", headers=headers_b)).json()
        assert panel_b["total_opportunities"] == 0


# ----------------------------------------------------------------------
# 3. Integridad frontend SPA Panel Ejecutivo Sales Opportunities
# ----------------------------------------------------------------------


def test_sales_opportunities_ui_js_imports_and_route_registered() -> None:
    import posixpath
    import re

    js_root = Path(__file__).resolve().parent.parent.parent / "src" / "static" / "js"

    def exports_of(path: Path) -> set[str]:
        src = path.read_text(encoding="utf-8")
        names = set(re.findall(r"^export (?:async )?function (\w+)", src, re.M))
        names |= set(re.findall(r"^export (?:const|let|var|class) (\w+)", src, re.M))
        return names

    files = {p.relative_to(js_root).as_posix(): exports_of(p) for p in js_root.rglob("*.js")}
    view_src = (js_root / "views" / "sales_opportunities.js").read_text(encoding="utf-8")
    for match in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", view_src):
        names = [n.strip().split(" as ")[0].strip() for n in match.group(1).split(",") if n.strip()]
        # Fix 20: los imports llevan ?v=<BUILD_ID>; se ignora el query.
        resolved = posixpath.normpath(posixpath.join("views", match.group(2).split("?", 1)[0]))
        assert resolved in files
        for name in names:
            assert name in files[resolved]

    assert "opportunities: renderSalesOpportunities" in (js_root / "app.js").read_text(encoding="utf-8")
    assert 'id: "opportunities"' in (js_root / "components" / "sidebar.js").read_text(encoding="utf-8")
