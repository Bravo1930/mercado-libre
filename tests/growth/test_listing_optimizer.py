"""Pruebas de integración del módulo LISTING OPTIMIZER (MELI GROWTH AI)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.core.config import get_settings
from src.core.database import get_db
from src.core.security import create_access_token, encrypt_token, hash_password
from src.growth.api.listing_optimizer import (
    get_listing_optimizer_service,
    get_optimizer_auth_service,
    get_optimizer_ollama_client,
)
from src.growth.integrations.meli.auth import GrowthMeliAuthService
from src.growth.services.listing_audit_engine import (
    extract_verified_fact_sheet,
    verify_and_sanitize_proposal,
)
from src.growth.services.listing_optimizer_service import ListingOptimizerService
from src.growth.services.ollama_listing_optimizer import OllamaListingOptimizerClient
from src.main import create_app
from src.models.ai import AISettings
from src.models.base import Base
from src.models.meli_account import MeliAccount
from src.models.product import Product, ProductSKU, ProductVariant
from src.models.tenant import Company, Tenant
from src.models.user import CompanyUser, User, UserSession


@pytest.fixture
async def db_session_factory(tmp_path: Path) -> async_sessionmaker[AsyncSession]:
    db_file = tmp_path / "optimizer_test.db"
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
    monkeypatch.setattr(settings, "MELI_APP_ID", "5566778899")
    monkeypatch.setattr(settings, "MELI_CLIENT_SECRET", "opt_test_secret_123")
    monkeypatch.setattr(settings, "MELI_API_BASE_URL", "https://api.mercadolibre.com")
    monkeypatch.setattr(settings, "MELI_SITE_ID", "MLM")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_jwt_secret_optimizer_32chars")


async def _seed_company(db: AsyncSession, suffix: str) -> tuple[Company, User, UserSession]:
    tenant = Tenant(name=f"TO-{suffix}", slug=f"to-{suffix}-{uuid4().hex[:6]}", plan_tier="pro")
    db.add(tenant)
    await db.flush()

    company = Company(
        tenant_id=tenant.id,
        legal_name=f"Optimizadora {suffix} SA",
        rfc=f"OPT{uuid4().hex[:9].upper()}"[:13],
    )
    db.add(company)

    user = User(
        email=f"opt-{suffix}-{uuid4().hex[:6]}@example.com",
        password_hash=hash_password("OptPass123!"),
        full_name=f"Editor {suffix}",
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
# 1. Guardrail contra términos promocionales y especificaciones inventadas
# ----------------------------------------------------------------------


def test_policy_sanitizer_blocks_promo_terms_and_unverified_specs() -> None:
    facts = extract_verified_fact_sheet(
        item={
            "id": "MLM700",
            "title": "Taladro Inalambrico GSR 120",
            "attributes": [{"id": "BRAND", "value_name": "Bosch"}, {"id": "MODEL", "value_name": "GSR 120"}],
        },
        description="Taladro compacto con maletin de transporte.",
        erp_facts={"brand": "Bosch", "model": "GSR 120"},
    )

    sanitized = verify_and_sanitize_proposal(
        proposed_title="OFERTA ENVIO GRATIS Taladro Bosch GSR 120 5000mAh IP68!!!",
        proposed_alternatives=[
            {"title": "Taladro Inalambrico Bosch GSR 120 Original", "focus": "marca_modelo"},
            {"title": "Taladro Bosch GSR 120 2000W Potencia", "focus": "hallucinated"},
        ],
        proposed_description="Visita https://tiendafalsa.com o escribe por WhatsApp. Incluye bateria de 5000mah.",
        verified_facts=facts,
    )

    assert len(sanitized["proposed_primary_title"]) <= 60
    assert "5000mah" not in sanitized["proposed_primary_title"].lower()
    assert "ip68" not in sanitized["proposed_primary_title"].lower()
    assert "oferta" not in sanitized["proposed_primary_title"].lower()
    assert sanitized["policy_validation"]["verified_specs_only"] is False
    assert len(sanitized["policy_validation"]["warnings"]) >= 2
    assert all("2000w" not in a["title"].lower() for a in sanitized["proposed_alternative_titles"])
    assert "tiendafalsa.com" not in sanitized["proposed_description"]
    assert "5000mah" not in sanitized["proposed_description"].lower()


# ----------------------------------------------------------------------
# 2. Flujo completo en modo lectura: MeLi API + Ollama + Versiones + Aprobación
# ----------------------------------------------------------------------


async def test_real_listing_optimizer_flow_with_ollama_approval_versions_and_audit(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_settings(monkeypatch)
    seller_id = 9007199254747001
    meli_writes: list[str] = []
    ollama_calls = 0

    def meli_handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            meli_writes.append(f"{request.method} {request.url.path}")
        path = request.url.path

        if path == f"/users/{seller_id}/items/search":
            return httpx.Response(200, json={"paging": {"total": 1}, "results": ["MLM8001"]})
        if path == "/items/MLM8001":
            return httpx.Response(
                200,
                json={
                    "id": "MLM8001",
                    "seller_id": seller_id,
                    "title": "OFERTA!! Taladro Inalambrico GSR 120 Profesional ENVIO GRATIS!!!",
                    "category_id": "MLM189530",
                    "domain_id": "MLM-ELECTRIC_DRILLS",
                    "status": "active",
                    "sub_status": [],
                    "catalog_listing": False,
                    "seller_custom_field": "SKU-GSR120",
                    "pictures": [
                        {"id": "PIC_LOW", "secure_url": "https://http2.mlstatic.com/D_low.jpg", "size": "400x400", "max_size": "400x400"},
                        {"id": "PIC_HD", "secure_url": "https://http2.mlstatic.com/D_hd.jpg", "size": "1200x1200", "max_size": "1200x1200"},
                    ],
                    "attributes": [
                        {"id": "MODEL", "name": "Modelo", "value_name": "GSR 120"},
                    ],
                },
            )
        if path == "/items/MLM8001/description":
            return httpx.Response(200, json={"plain_text": "Taladro compacto de uso profesional."})
        if path == "/items/MLM8001/health":
            return httpx.Response(
                200,
                json={
                    "level": "warning",
                    "score": 68,
                    "goals": [{"id": "pictures", "status": "warning"}],
                    "actions": [{"id": "ADD_BRAND", "description": "Completa el atributo Marca"}],
                },
            )
        if path == "/items/MLM8001/health/actions":
            return httpx.Response(
                200,
                json={"actions": [{"id": "FIX_TITLE", "description": "Evita términos promocionales en el título"}]},
            )
        if path == "/categories/MLM189530/attributes":
            return httpx.Response(
                200,
                json=[
                    {"id": "BRAND", "name": "Marca", "tags": {"required": True}},
                    {"id": "MODEL", "name": "Modelo", "tags": {"required": True}},
                    {"id": "VOLTAGE", "name": "Voltaje", "tags": {"catalog_required": True}},
                ],
            )
        if path == "/sites/MLM/domain_discovery/search":
            return httpx.Response(200, json=[{"domain_id": "MLM-ELECTRIC_DRILLS", "domain_name": "Taladros", "category_id": "MLM189530"}])
        if path == "/products/search":
            return httpx.Response(200, json={"results": [{"id": "MLM_PROD_1", "name": "Taladro Bosch GSR 120", "status": "active"}]})
        if path == "/trends/MLM/MLM189530":
            return httpx.Response(200, json=[{"keyword": "taladro inalambrico bosch"}])
        return httpx.Response(404)

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        nonlocal ollama_calls
        ollama_calls += 1
        assert request.url.path == "/api/chat"
        return httpx.Response(
            200,
            json={
                "model": "llama3.2",
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "semantic_analysis": {
                                "buyer_intent": "herramienta eléctrica profesional marca Bosch",
                                "clarity_score_0_100": 72,
                                "conversion_blockers": ["Título con términos promocionales", "Primera foto en baja resolución"],
                                "strengths": ["Modelo exacto GSR 120 incluido"],
                            },
                            "quality_evaluation": {
                                "summary": "Alto potencial de mejora al limpiar título, priorizar foto 1200x1200 y completar Marca.",
                                "conversion_readiness": "needs_improvement",
                            },
                            "classification": "needs_improvement",
                            "primary_title": "Taladro Inalambrico Bosch GSR 120 Profesional",
                            "alternative_titles": [
                                {"title": "Taladro Bosch GSR 120 Compacto Profesional", "focus": "uso_profesional"},
                                {"title": "Bosch GSR 120 Taladro Inalambrico", "focus": "marca_modelo"},
                            ],
                            "optimized_description": (
                                "Taladro Inalámbrico Bosch GSR 120.\n\n"
                                "Características verificadas:\n- Marca: Bosch\n- Modelo: GSR 120\n"
                                "- Uso recomendado: trabajo profesional compacto."
                            ),
                            "keyword_opportunities": ["taladro inalambrico bosch", "taladro gsr 120"],
                            "photo_recommendations": ["Usar PIC_HD (1200x1200) como portada con fondo blanco."],
                            "optimization_proposals": ["Reemplazar foto principal de 400x400 por 1200x1200"],
                        }
                    ),
                },
            },
        )

    meli_transport = httpx.MockTransport(meli_handler)
    auth_service = GrowthMeliAuthService(http_transport=meli_transport)
    ollama_client = OllamaListingOptimizerClient(http_transport=httpx.MockTransport(ollama_handler))
    opt_service = ListingOptimizerService(
        auth_service=auth_service,
        ollama_client=ollama_client,
        http_transport=meli_transport,
    )

    async with db_session_factory() as db:
        company_a, user_a, sess_a = await _seed_company(db, "optA")
        company_b, user_b, sess_b = await _seed_company(db, "optB")

        acct = MeliAccount(
            company_id=company_a.id,
            meli_user_id=seller_id,
            nickname="FERRETERIA_MLM",
            site_id="MLM",
            access_token_enc=encrypt_token("tok-opt"),
            refresh_token_enc=encrypt_token("ref-opt"),
            token_expires_at=datetime.now(timezone.utc) + timedelta(hours=3),
            is_active=True,
        )
        db.add(acct)
        db.add(
            AISettings(
                company_id=company_a.id,
                provider="local_ollama",
                base_url="http://127.0.0.1:11434",
                model_name="llama3.2",
                temperature=0.2,
                is_active=True,
            )
        )
        await db.flush()

        prod = Product(company_id=company_a.id, name="Taladro GSR 120", brand="Bosch", model="GSR 120", cost_price=1200.0)
        db.add(prod)
        await db.flush()
        var = ProductVariant(company_id=company_a.id, product_id=prod.id, variant_name="Base", sku="SKU-GSR120", cogs_cost=1200.0)
        db.add(var)
        await db.flush()
        db.add(ProductSKU(company_id=company_a.id, meli_account_id=acct.id, variant_id=var.id, meli_item_id="MLM8001", seller_sku="SKU-GSR120", price=2500.0))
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
    app.dependency_overrides[get_optimizer_auth_service] = lambda: auth_service
    app.dependency_overrides[get_optimizer_ollama_client] = lambda: ollama_client
    app.dependency_overrides[get_listing_optimizer_service] = lambda: opt_service

    headers_a = {"Authorization": f"Bearer {jwt_a}", "X-Company-Id": str(comp_a_id)}
    headers_b = {"Authorization": f"Bearer {jwt_b}", "X-Company-Id": str(comp_b_id)}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        # Versión 1
        res1 = await http.post(f"/api/v1/growth/optimizer/accounts/{acct_id}/analyze", json={}, headers=headers_a)
        assert res1.status_code == 200
        assert res1.json()["listings_optimized"] == 1
        assert res1.json()["read_only_mode"] is True

        # Versión 2 (debe conservar v1 intacta)
        res2 = await http.post(f"/api/v1/growth/optimizer/accounts/{acct_id}/analyze", json={}, headers=headers_a)
        assert res2.status_code == 200
        v2_id = res2.json()["optimizations"][0]["id"]

        assert meli_writes == []
        assert ollama_calls == 2

        detail = (await http.get(f"/api/v1/growth/optimizer/optimizations/{v2_id}", headers=headers_a)).json()
        assert detail["version_number"] == 2
        assert detail["ai_provider_used"] == "ollama"
        assert "OFERTA!!" in detail["original_title"]
        assert detail["proposed_primary_title"] == "Taladro Inalambrico Bosch GSR 120 Profesional"
        assert detail["meli_health_available"] is True
        # Foto HD (1200x1200) recomendada primero que foto 400x400
        assert detail["proposed_pictures_order"]["suggested_order_ids"][0] == "PIC_HD"
        assert detail["proposed_pictures_order"]["reordering_recommended"] is True
        # BRAND verificada desde ERP; VOLTAGE marcado como requires_user_input (no inventado!)
        brand_act = next(a for a in detail["proposed_attribute_actions"] if a["attribute_id"] == "BRAND")
        volt_act = next(a for a in detail["proposed_attribute_actions"] if a["attribute_id"] == "VOLTAGE")
        assert brand_act["proposed_value"] == "Bosch"
        assert volt_act["proposed_value"] is None and volt_act["requires_user_input"] is True

        # Decisión humana: título con palabra promocional -> rechazado 422
        bad_edit = await http.post(
            f"/api/v1/growth/optimizer/optimizations/{v2_id}/decision",
            json={"action": "edit_and_approve", "edited_title": "OFERTA Taladro Bosch"},
            headers=headers_a,
        )
        assert bad_edit.status_code == 422

        # Edición limpia y aprobación
        ok_edit = await http.post(
            f"/api/v1/growth/optimizer/optimizations/{v2_id}/decision",
            json={
                "action": "edit_and_approve",
                "edited_title": "Taladro Inalambrico Bosch GSR 120 Compacto",
                "edited_description": "Taladro Bosch GSR 120 compacto para trabajo profesional.",
                "notes": "Validado con catálogo interno.",
            },
            headers=headers_a,
        )
        assert ok_edit.status_code == 200
        ok_data = ok_edit.json()
        assert ok_data["approval_status"] == "approved_edited"
        assert ok_data["publication_applied"] is False  # Nunca publica sin permiso explícito
        assert "OFERTA!!" in ok_data["original_title"]  # Original preservado

        # Versiones e historial de auditoría
        versions_resp = await http.get(
            f"/api/v1/growth/optimizer/accounts/{acct_id}/listings/MLM8001/versions",
            headers=headers_a,
        )
        assert versions_resp.status_code == 200
        assert len(versions_resp.json()) == 2

        detail_after = (await http.get(f"/api/v1/growth/optimizer/optimizations/{v2_id}", headers=headers_a)).json()
        events = [entry["event_type"] for entry in detail_after["audit_logs"]]
        assert "edited" in events and "generated" in events

        # Aislamiento multiempresa (Company B -> 404)
        idor = await http.get(f"/api/v1/growth/optimizer/optimizations/{v2_id}", headers=headers_b)
        assert idor.status_code == 404


# ----------------------------------------------------------------------
# 3. Respaldo determinista si Ollama está fuera de línea
# ----------------------------------------------------------------------


async def test_ollama_offline_uses_grounded_fallback(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    def failing_ollama(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Ollama offline")

    client = OllamaListingOptimizerClient(http_transport=httpx.MockTransport(failing_ollama))
    async with db_session_factory() as db:
        company, _, _ = await _seed_company(db, "fallback")
        res = await client.generate_optimization(
            db,
            company_id=company.id,
            verified_facts={"title": "ENVIO GRATIS Mouse Logitech G203", "attributes": {"BRAND": "Logitech"}, "erp": {"model": "G203"}},
            audits={"overall_quality_score": 60, "quality_classification": "needs_improvement", "incomplete_info_flags": []},
            trends_keywords=["mouse gamer"],
        )
        assert res["provider"] == "deterministic_fallback"
        assert "envio gratis" not in res["primary_title"].lower()
        assert "Logitech" in res["primary_title"]


# ----------------------------------------------------------------------
# 4. Integridad del editor comparativo frontend SPA
# ----------------------------------------------------------------------


def test_optimizer_ui_js_imports_and_route_registered() -> None:
    import posixpath
    import re

    js_root = Path(__file__).resolve().parent.parent.parent / "src" / "static" / "js"

    def exports_of(path: Path) -> set[str]:
        src = path.read_text(encoding="utf-8")
        names = set(re.findall(r"^export (?:async )?function (\w+)", src, re.M))
        names |= set(re.findall(r"^export (?:const|let|var|class) (\w+)", src, re.M))
        return names

    files = {p.relative_to(js_root).as_posix(): exports_of(p) for p in js_root.rglob("*.js")}
    view_src = (js_root / "views" / "listing_optimizer.js").read_text(encoding="utf-8")
    for match in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]", view_src):
        names = [n.strip().split(" as ")[0].strip() for n in match.group(1).split(",") if n.strip()]
        # Fix 20: los imports llevan ?v=<BUILD_ID>; se ignora el query.
        resolved = posixpath.normpath(posixpath.join("views", match.group(2).split("?", 1)[0]))
        assert resolved in files
        for name in names:
            assert name in files[resolved]

    assert "PUBLICACIÓN ORIGINAL" in view_src
    assert "PROPUESTA DE IA" in view_src
    assert "Aprobar Propuesta" in view_src
    assert "Modificar y Aprobar" in view_src
    assert "Rechazar" in view_src
    assert "optimizer: renderListingOptimizer" in (js_root / "app.js").read_text(encoding="utf-8")
    assert 'id: "optimizer"' in (js_root / "components" / "sidebar.js").read_text(encoding="utf-8")
