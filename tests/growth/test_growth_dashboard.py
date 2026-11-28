"""Pruebas del DASHBOARD EJECUTIVO de MELI GROWTH AI."""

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
from src.growth.models.advertising_analytics import GrowthAdsCampaignAnalysis
from src.growth.models.ai_agent import GrowthAiAgentRecommendation, GrowthAiAgentRun
from src.growth.models.approval_center import (
    GrowthApprovalDecision,
    GrowthApprovalExecutionLog,
    GrowthApprovalProposal,
)
from src.growth.models.competitive_intelligence import (
    GrowthCompetitiveAnalysis,
    GrowthCompetitiveAnalysisRun,
)
from src.growth.models.listing_optimizer import GrowthListingOptimization
from src.growth.models.meli_integration import (
    GrowthMeliListing,
    GrowthMeliOrderSnapshot,
    GrowthMeliSyncCursor,
    GrowthMeliVisitMetric,
)
from src.growth.models.pricing_engine import GrowthPricingProposal
from src.growth.models.sales_opportunities import (
    GrowthSalesOpportunity,
    GrowthSalesOpportunityRun,
)
from src.main import create_app
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.order import Order, OrderItem
from src.models.product import Product, ProductVariant
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession
from src.models.warehouse import Inventory, Warehouse


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "growth_dashboard_test.db"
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
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_dashboard_32chars_ok")


async def _seed_company(db: AsyncSession, suffix: str) -> tuple[Company, MeliAccount, User, UserSession]:
    tenant = Tenant(name=f"TGD-{suffix}", slug=f"tgd-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()
    company = Company(
        tenant_id=tenant.id,
        legal_name=f"Dash {suffix} SA",
        rfc=f"DSH{uuid4().hex[:9].upper()}"[:13],
    )
    db.add(company)
    user = User(
        email=f"dash-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("DashPass123!"),
        full_name=f"Dash {suffix}",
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
    acct = MeliAccount(
        company_id=company.id,
        meli_user_id=990000 + abs(hash(suffix)) % 99999,
        nickname=f"TIENDA_{suffix}",
        access_token_enc=encrypt_token(f"APP_USR-gd-{suffix}"),
        refresh_token_enc=encrypt_token(f"TG-gd-{suffix}"),
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=4),
    )
    db.add_all([sess, acct])
    await db.flush()
    return company, acct, user, sess


# ----------------------------------------------------------------------
# 1. 12 secciones, 12 indicadores, filtros, comparación de periodos y CSV
# ----------------------------------------------------------------------


async def test_growth_dashboard_all_12_sections_12_indicators_filters_period_comparison_and_export(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    now = datetime.now(timezone.utc)
    today = now.date()
    sync_ts = now - timedelta(minutes=12)

    async with db_session_factory() as db:
        comp_a, acct_a, user_a, sess_a = await _seed_company(db, "A")
        comp_b, acct_b, user_b, sess_b = await _seed_company(db, "B")

        db.add(
            GrowthMeliSyncCursor(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                resource_type="orders",
                status="completed",
                last_completed_at=sync_ts,
            )
        )

        # Productos e inventario ERP
        prod1 = Product(company_id=comp_a.id, name="Teclado Mecánico", cost_price=Decimal("400.00"), sale_price=Decimal("1000.00"))
        db.add(prod1)
        await db.flush()
        var1 = ProductVariant(
            company_id=comp_a.id,
            product_id=prod1.id,
            variant_name="RGB",
            sku="TEC-RGB-1",
            cogs_cost=Decimal("400.00"),
            sale_price=Decimal("1000.00"),
        )
        wh = Warehouse(company_id=comp_a.id, name="Central", code="CEN-01", warehouse_type="own")
        db.add_all([var1, wh])
        await db.flush()
        db.add(
            Inventory(
                warehouse_id=wh.id,
                variant_id=var1.id,
                quantity_on_hand=25,
                quantity_reserved=0,
                quantity_blocked=0,
                quantity_available=25,
                safety_stock=5,
            )
        )

        # Publicación MLM
        lst = GrowthMeliListing(
            company_id=comp_a.id,
            meli_account_id=acct_a.id,
            meli_item_id="MLM7001",
            meli_user_id=acct_a.meli_user_id,
            title="Teclado Mecánico RGB",
            category_id="MLM1648",
            seller_custom_field="TEC-RGB-1",
            status="active",
            price=Decimal("1000.00"),
            available_quantity=25,
            sold_quantity=10,
            last_synced_at=sync_ts,
        )
        db.add(lst)

        # Órdenes en periodo actual (hace 2 días) y periodo anterior (hace 35 días)
        o_curr = Order(
            meli_account_id=acct_a.id,
            meli_order_id=5000001,
            status="paid",
            total_amount=Decimal("2000.00"),
            paid_amount=Decimal("2000.00"),
            cogs_total=Decimal("800.00"),
            estimated_profit=Decimal("600.00"),
            net_margin_pct=Decimal("30.00"),
            date_created_meli=now - timedelta(days=2),
        )
        o_prev = Order(
            meli_account_id=acct_a.id,
            meli_order_id=5000002,
            status="paid",
            total_amount=Decimal("1000.00"),
            paid_amount=Decimal("1000.00"),
            cogs_total=Decimal("400.00"),
            estimated_profit=Decimal("250.00"),
            net_margin_pct=Decimal("25.00"),
            date_created_meli=now - timedelta(days=35),
        )
        db.add_all([o_curr, o_prev])
        await db.flush()
        db.add_all([
            OrderItem(
                order_id=o_curr.id,
                meli_item_id="MLM7001",
                seller_sku="TEC-RGB-1",
                title="Teclado Mecánico RGB",
                quantity=2,
                unit_price=Decimal("1000.00"),
            ),
            OrderItem(
                order_id=o_prev.id,
                meli_item_id="MLM7001",
                seller_sku="TEC-RGB-1",
                title="Teclado Mecánico RGB",
                quantity=1,
                unit_price=Decimal("1000.00"),
            ),
        ])

        # Visitas reales
        db.add_all([
            GrowthMeliVisitMetric(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                meli_item_id="MLM7001",
                metric_date=today - timedelta(days=1),
                visits_count=100,
                source_endpoint="/items/visits",
                observed_at=now,
            ),
            GrowthMeliVisitMetric(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                meli_item_id="MLM7001",
                metric_date=today - timedelta(days=35),
                visits_count=80,
                source_endpoint="/items/visits",
                observed_at=now,
            ),
        ])

        # Competencia, Optimizer, Pricing, Ads, Opportunities, AI Agent, Approval Center
        comp_run = GrowthCompetitiveAnalysisRun(
            company_id=comp_a.id,
            meli_account_id=acct_a.id,
            status="completed",
            listings_analyzed=1,
            started_at=now,
        )
        db.add(comp_run)
        await db.flush()
        db.add(
            GrowthCompetitiveAnalysis(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                run_id=comp_run.id,
                meli_item_id="MLM7001",
                title="Teclado Mecánico RGB",
                my_price=Decimal("1000.00"),
                comp_median_price=Decimal("980.00"),
                opportunity_score=82,
                classification="high_opportunity",
                growth_potential=True,
                is_latest=True,
                analyzed_at=now,
            )
        )
        db.add(
            GrowthListingOptimization(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                meli_item_id="MLM7001",
                original_title="Teclado RGB",
                proposed_primary_title="Teclado Mecánico RGB Compacto",
                overall_quality_score=64,
                quality_classification="needs_improvement",
                approval_status="pending_review",
                is_latest=True,
                analyzed_at=now,
            )
        )
        db.add(
            GrowthPricingProposal(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                meli_item_id="MLM7001",
                seller_sku="TEC-RGB-1",
                title="Teclado Mecánico RGB",
                current_price=Decimal("1000.00"),
                effective_price_after_discount=Decimal("1000.00"),
                recommended_price=Decimal("980.00"),
                current_net_profit=Decimal("300.00"),
                current_margin_pct=Decimal("30.00"),
                recommended_margin_pct=Decimal("28.50"),
                available_quantity=25,
                units_sold_30d=12,
                is_latest=True,
                evaluated_at=now,
            )
        )
        db.add(
            GrowthAdsCampaignAnalysis(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                advertiser_id=123,
                campaign_id=456,
                campaign_name="Campaña Teclados",
                status="active",
                date_from=today - timedelta(days=7),
                date_to=today,
                ad_spend=Decimal("200.00"),
                attributed_revenue=Decimal("1000.00"),
                roas=Decimal("5.0000"),
                acos_pct=Decimal("20.00"),
                performance_status="profitable",
                is_latest=True,
                analyzed_at=now,
            )
        )
        opp_run = GrowthSalesOpportunityRun(
            company_id=comp_a.id,
            meli_account_id=acct_a.id,
            status="completed",
            listings_scanned=1,
            opportunities_detected=1,
            high_count=1,
            started_at=now,
        )
        db.add(opp_run)
        await db.flush()
        db.add(
            GrowthSalesOpportunity(
                company_id=comp_a.id,
                meli_account_id=acct_a.id,
                run_id=opp_run.id,
                product_name="Teclado Mecánico RGB",
                seller_sku="TEC-RGB-1",
                meli_item_id="MLM7001",
                opportunity_type="high_margin",
                classification="oportunidad_alta",
                detected_problem="Margen alto sin pauta extendida",
                causality_note="Evidencia directa de rentabilidad >25%",
                recommendation="Aumentar visibilidad",
                estimated_impact_mxn=Decimal("1200.00"),
                estimated_impact_detail="Potencial mensual",
                risk_level="low",
                risk_detail="Riesgo bajo",
                confidence_level="high",
                confidence_score=90,
                proposed_action="Evaluar promoción",
                priority_score=88,
                is_latest=True,
                detected_at=now,
            )
        )
        ai_run = GrowthAiAgentRun(
            company_id=comp_a.id,
            meli_account_id=acct_a.id,
            model_used="llama3.2",
            provider_used="ollama_local",
            status="completed",
        )
        db.add(ai_run)
        await db.flush()
        db.add(
            GrowthAiAgentRecommendation(
                company_id=comp_a.id,
                run_id=ai_run.id,
                meli_account_id=acct_a.id,
                priority_rank=1,
                priority_score=Decimal("88.00"),
                agent_role="pricing_agent",
                action_type="pricing_competitive_adjustment",
                target_sku="TEC-RGB-1",
                meli_item_id="MLM7001",
                title="Ajuste competitivo Teclado",
                proposed_action="Ajustar a $980",
                evidence={"current_price": 1000.0},
                reasoning_summary="Mantiene 28.5% margen.",
                estimated_impact={"uplift": "medium"},
                confidence_level=Decimal("0.8900"),
                confidence_label="alta",
                status="approved",
                executed_directly=False,
            )
        )
        ac_pend = GrowthApprovalProposal(
            company_id=comp_a.id,
            meli_account_id=acct_a.id,
            action_type="price_update",
            target_resource_id="MLM7001",
            title="Aprobar ajuste $980",
            before_state={"price": 1000.0},
            after_state={"price": 980.0},
            data_version_hash="h" * 64,
            expires_at=now + timedelta(hours=24),
            status="pending",
        )
        ac_exec = GrowthApprovalProposal(
            company_id=comp_a.id,
            meli_account_id=acct_a.id,
            action_type="listing_update",
            target_resource_id="MLM7001",
            title="Título actualizado",
            before_state={"title": "A"},
            after_state={"title": "B"},
            data_version_hash="g" * 64,
            expires_at=now + timedelta(hours=24),
            status="executed",
        )
        db.add_all([ac_pend, ac_exec])
        await db.flush()
        db.add(
            GrowthApprovalDecision(
                company_id=comp_a.id,
                proposal_id=ac_exec.id,
                meli_account_id=acct_a.id,
                action_type="listing_update",
                bound_data_version_hash="g" * 64,
                decision="approve",
                actor_user_id=user_a.id,
                actor_email=user_a.email,
                actor_role="company_admin",
                decided_at=now,
            )
        )
        db.add(
            GrowthApprovalExecutionLog(
                company_id=comp_a.id,
                proposal_id=ac_exec.id,
                meli_account_id=acct_a.id,
                action_type="listing_update",
                operation_kind="execute",
                idempotency_key="idem-dash-1",
                bound_data_version_hash="g" * 64,
                actor_user_id=user_a.id,
                actor_email=user_a.email,
                target_endpoint="/items/MLM7001",
                request_method="PUT",
                request_payload={"title": "B"},
                meli_http_status=200,
                verification_passed=True,
                status="succeeded",
                executed_at=now,
            )
        )
        await db.commit()

    tok_a = create_access_token({"sub": str(user_a.id), "jti": sess_a.token_jti})
    tok_b = create_access_token({"sub": str(user_b.id), "jti": sess_b.token_jti})

    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Endpoint principal Growth Dashboard
        r = await client.get(
            f"/api/v1/growth/dashboard/executive?preset=30d&sku=TEC-RGB-1&category_id=MLM1648&meli_account_id={acct_a.id}&compare=true",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["last_sync_at"] is not None

        # Verificar los 12 indicadores y comparación con periodo previo
        inds = {i["key"]: i for i in body["indicators"]}
        assert len(inds) == 12
        assert inds["sales"]["value"] == 2000.0
        assert inds["sales"]["previous_value"] == 1000.0
        assert inds["sales"]["delta_pct"] == 100.0
        assert inds["sales"]["data_nature"] == "confirmed"
        assert inds["net_profit"]["value"] == 600.0
        assert inds["visits"]["value"] == 100
        assert inds["conversion_pct"]["value"] == 2.0
        assert inds["conversion_pct"]["data_nature"] == "estimated"
        assert inds["roas"]["value"] == 5.0
        assert inds["acos_pct"]["value"] == 20.0
        assert inds["inventory_units"]["value"] == 25
        assert inds["opportunities_detected"]["value"] == 1
        assert inds["approved_recommendations"]["value"] >= 2
        assert inds["action_results"]["value"] == 1

        # Verificar las 12 secciones completas
        secs = body["sections"]
        assert set(secs.keys()) == {
            "growth_summary",
            "sales_and_profitability",
            "winning_products",
            "problem_products",
            "competitive_intelligence",
            "listings_to_optimize",
            "pricing_recommendations",
            "advertising_performance",
            "detected_opportunities",
            "ai_agent_recommendations",
            "pending_authorizations",
            "results_history",
        }
        assert len(secs["winning_products"]) >= 1
        assert len(secs["pending_authorizations"]) == 1
        assert len(secs["results_history"]) == 1

        # 2. Exportación CSV verificable
        exp = await client.get(
            "/api/v1/growth/dashboard/export?format=csv",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert exp.status_code == 200
        assert "Ventas Confirmadas" in exp.text
        assert "Ultima Sincronizacion" in exp.text

        # 3. Refresh endpoint
        ref = await client.post(
            "/api/v1/growth/dashboard/refresh",
            json={"meli_account_id": str(acct_a.id)},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert ref.status_code == 200
        assert ref.json()["listings_refreshed"] >= 1

        # 4. El dashboard del ERP sigue intacto sin colisiones
        erp_dash = await client.get(
            "/api/v1/dashboard/executive",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert erp_dash.status_code == 200

        # 5. Aislamiento multi-tenant estricto
        iso = await client.get(
            f"/api/v1/growth/dashboard/executive?meli_account_id={acct_a.id}",
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert iso.status_code == 404


# ----------------------------------------------------------------------
# 2. Cero datos inventados cuando faltan costos, visitas o publicidad
# ----------------------------------------------------------------------


async def test_growth_dashboard_never_fabricates_missing_visits_profit_or_roas(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    now = datetime.now(timezone.utc)
    async with db_session_factory() as db:
        comp, acct, user, sess = await _seed_company(db, "NOFAKE")
        # Orden snapshot sin costos ERP, sin visitas, sin Ads, sin sync cursor
        db.add(
            GrowthMeliOrderSnapshot(
                company_id=comp.id,
                meli_account_id=acct.id,
                meli_order_id=88001,
                status="paid",
                total_amount=Decimal("500.00"),
                paid_amount=Decimal("500.00"),
                meli_date_created=now - timedelta(days=1),
                last_synced_at=now,
            )
        )
        await db.commit()

    tok = create_access_token({"sub": str(user.id), "jti": sess.token_jti})
    app = create_app()

    async def override_get_db():
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get(
            "/api/v1/growth/dashboard/executive",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["last_sync_at"] is None
        inds = {i["key"]: i for i in body["indicators"]}
        assert inds["sales"]["value"] == 500.0
        assert inds["net_profit"]["value"] is None
        assert inds["net_profit"]["data_nature"] == "unavailable"
        assert inds["margin_pct"]["value"] is None
        assert inds["visits"]["value"] is None
        assert inds["conversion_pct"]["value"] is None
        assert inds["roas"]["value"] is None
        assert inds["acos_pct"]["value"] is None


# ----------------------------------------------------------------------
# 3. Integridad Frontend JS y sin duplicación de dashboard ERP
# ----------------------------------------------------------------------


def test_growth_dashboard_ui_js_imports_and_route_registered() -> None:
    root = Path(__file__).resolve().parents[2]
    view_js = (root / "src/static/js/views/growth_dashboard.js").read_text(encoding="utf-8")
    app_js = (root / "src/static/js/app.js").read_text(encoding="utf-8")
    sidebar_js = (root / "src/static/js/components/sidebar.js").read_text(encoding="utf-8")
    icons_js = (root / "src/static/js/icons.js").read_text(encoding="utf-8")

    assert "export async function renderGrowthDashboard" in view_js
    assert "/growth/dashboard/executive" in view_js
    assert "growth_dashboard: renderGrowthDashboard" in app_js
    assert "dashboard: renderDashboard" in app_js  # Dashboard ERP intacto
    assert 'id: "growth_dashboard"' in sidebar_js
    assert 'id: "dashboard"' in sidebar_js
    assert "growth_dashboard:" in icons_js
