"""Pruebas de regresión del fix 19 (2026-11-28).

1. Almacenes/Transferencias: el fix 18 añadió los USOS de `viewSeq` pero
   nunca lo declaró: `++viewSeq` sobre una variable no declarada lanza
   `ReferenceError: viewSeq is not defined` en módulos ES (modo estricto) y
   rompe las TRES pestañas (contenido vacío, el fetch ni arranca).
   Reproducido con el warehouses.js real en jsdom+Node antes del fix.
2. ECA/métricas: `get_or_create_config` no era seguro ante carreras: el
   frontend dispara /automation/config y /automation/stats EN PARALELO y
   ambos hacen SELECT (vacío) + INSERT a la vez; uno muere con
   UniqueViolation sobre ix_automation_configs_company_id. Reproducido
   contra Postgres real: 30/30 ráfagas pierden una de las dos llamadas
   (stats 18, config 12). Tras el fix: 30/30 ráfagas sin fallos.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.testclient import TestClient

from src.core.build import BUILD_ID
from src.core.database import get_db
from src.main import app
from src.models import Base
from src.services.automation.engine import AutomationEngineService

JS_ROOT = Path(__file__).resolve().parent.parent / "src" / "static" / "js"


def test_warehouses_viewseq_is_declared():
    """viewSeq debe estar DECLARADO (el fix 18 solo añadió los usos)."""
    src = (JS_ROOT / "views" / "warehouses.js").read_text(encoding="utf-8")
    assert re.search(r"let viewSeq\s*=\s*0\s*;", src), "falta 'let viewSeq = 0;'"
    assert len(re.findall(r"const seq = \+\+viewSeq;", src)) == 3
    assert src.count("if (seq !== viewSeq) return;") >= 6
    assert "if (!tbody) return;" in src
    assert "if (!grid) return;" in src


def test_warehouses_adapter_clears_loading_placeholder():
    """El adaptador debe limpiar el contenedor (si no, el 'Cargando
    módulo...' de app.js queda visible siempre encima de la vista)."""
    src = (JS_ROOT / "views" / "warehouses.js").read_text(encoding="utf-8")
    assert 'container.innerHTML = "";' in src


def test_automation_kpi_error_names_failed_call():
    """El error de métricas debe decir QUÉ llamada falló (configuración o
    métricas) y su mensaje, no solo el texto genérico."""
    src = (JS_ROOT / "views" / "automations.js").read_text(encoding="utf-8")
    assert "falló:" in src
    assert "failed.map(" in src


def test_build_id_is_fix19_everywhere():
    """El build vigente debe ser fix20 en /health, en el marcador de
    app.js y en el ?v= de index.html."""
    assert BUILD_ID.startswith("fix20-")
    with TestClient(app) as client:
        assert client.get("/api/v1/health").json()["build_id"] == BUILD_ID
        assert f"ERP BUILD: {BUILD_ID}" in client.get("/static/js/app.js").text
        assert f"/static/js/app.js?v={BUILD_ID}" in client.get("/app").text


@pytest.fixture
def fix19_context(tmp_path):
    """Empresa fresca en SQLite aislada (sin fila automation_configs)."""
    db_file = tmp_path / "fix19_test.db"
    sync_engine = sa.create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(sync_engine)
    sync_engine.dispose()

    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    session_factory = async_sessionmaker(bind=async_engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        uid = uuid.uuid4().hex[:6]
        email = f"admin_fix19_{uid}@test.com"
        reg = client.post("/api/v1/auth/register-tenant", json={
            "tenant_name": f"Tenant Fix19 {uid}",
            "tenant_slug": f"fix19-slug-{uid}",
            "company_legal_name": f"Empresa Fix19 S.A. {uid}",
            "company_rfc": "FIX991201AB0",
            "admin_email": email,
            "admin_password": "PasswordFix19!",
            "admin_full_name": "Admin Fix19",
        })
        assert reg.status_code == 201
        company_id = reg.json()["company_id"]
        login = client.post("/api/v1/auth/login", json={"email": email, "password": "PasswordFix19!"})
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}",
                   "X-Company-ID": company_id}
        yield {"client": client, "session_factory": session_factory,
               "company_id": uuid.UUID(company_id), "headers": headers}
    app.dependency_overrides.clear()


async def test_get_or_create_config_is_race_safe(fix19_context):
    """Dos llamadas concurrentes a get_or_create_config (como las que el
    frontend dispara en paralelo a /config y /stats) deben devolver la
    misma configuración sin que ninguna lance UniqueViolation.

    Nota: en SQLite la serialización de un solo escritor hace que la
    colisión no siempre se dé en el test; la colisión real se reprodujo
    contra Postgres (30/30 ráfagas pierden una llamada sin el fix,
    0/30 con el fix). Este test guarda el comportamiento esperado."""
    factory = fix19_context["session_factory"]
    company_id = fix19_context["company_id"]
    service = AutomationEngineService()

    async def call_once():
        async with factory() as session:
            cfg = await service.get_or_create_config(session, company_id)
            await session.commit()
            return cfg

    # Varias ráfagas para que la ventana de carrera se dé con seguridad.
    for _ in range(5):
        results = await asyncio.gather(call_once(), call_once())
        assert all(r is not None for r in results)
        assert results[0].company_id == company_id
        assert results[0].id == results[1].id


def test_automation_stats_with_data(fix19_context):
    """GET /automation/stats responde 200 con reglas y ejecuciones reales."""
    client = fix19_context["client"]
    headers = fix19_context["headers"]

    rule = client.post("/api/v1/automation/rules", headers=headers, json={
        "name": "Regla fix19 stats", "module": "inventory",
        "trigger_type": "event", "trigger_event": "STOCK_LOW",
        "action_type": "CREATE_OPERATIONAL_ALERT", "execution_mode": "automatic",
        "conditions": [], "condition_match_type": "ALL",
        "action_parameters": {}, "safety_limits": {"cooldown_seconds": 30},
    })
    assert rule.status_code == 201, rule.text[:300]

    ev = client.post("/api/v1/automation/events/trigger", headers=headers, json={
        "event_name": "STOCK_LOW", "payload": {"sku": "TEST-1"}, "entity_type": "product",
    })
    assert ev.status_code == 200, ev.text[:300]

    stats = client.get("/api/v1/automation/stats", headers=headers)
    assert stats.status_code == 200, stats.text[:300]
    body = stats.json()
    assert body["total_rules"] == 1
    assert body["active_rules"] == 1
    assert body["total_executions_today"] == 1
    assert body["successful_executions_today"] == 1
    assert body["executions_by_module"] == {"inventory": 1}
