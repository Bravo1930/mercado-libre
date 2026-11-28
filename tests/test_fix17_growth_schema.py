"""Pruebas de regresión del fix 17 (2026-11-28).

Cubre los defectos verificados en la prueba de solo lectura del ERP v0.1.0:
1. Los módulos Growth daban 500 ("no such table: growth_...") porque la app
   nunca creaba las tablas growth_* al arrancar (ni corría las migraciones).
2. `alembic upgrade head` desde cero fallaba en 0002 (company_users no
   existía en 0001; ALTER COLUMN no soportado por SQLite).
3. Transferencias y conteos de almacén daban 500: get_paginated() rechazaba
   el argumento `options`.
4. ingest_webhook() rechazaba el argumento `raw_body` (TypeError).
5. Frontend: diálogo de la lámpara sin Materiales/Incluye focos, contador
   "Total: 0 productos maestros", filas "undefined" en Precios, pie
   "undefined registros" en Inventario, rutas /api/v1 duplicadas en ECA.
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.testclient import TestClient

from src.core.database import get_db
from src.main import app
from src.models import Base

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Arranque con DB pre-growth: los endpoints Growth deben responder 200
# ---------------------------------------------------------------------------


def _auth_headers(client: TestClient) -> dict[str, str]:
    reg = client.post(
        "/api/v1/auth/register-tenant",
        json={
            "tenant_name": "Fix17 S.A.",
            "tenant_slug": "fix17",
            "company_legal_name": "Fix17 de México S.A. de C.V.",
            "company_rfc": "FIX260101XYZ",
            "admin_email": "admin@fix17.mx",
            "admin_password": "PasswordFuerte2026!",
            "admin_full_name": "Admin Fix17",
        },
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@fix17.mx", "password": "PasswordFuerte2026!"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_startup_creates_missing_growth_tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """La app, al arrancar sobre una DB sin tablas growth_*, las crea y los
    endpoints Growth dejan de dar 500 (simula la laptop de Armando)."""
    import src.core.database as dbmod
    from src.core.config import get_settings

    db_file = tmp_path / "fix17.db"

    # DB "estilo laptop": todas las tablas menos las growth_*.
    sync_engine = sa.create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(sync_engine)
    with sync_engine.begin() as conn:
        for table in list(Base.metadata.tables.values()):
            if table.name.startswith("growth_"):
                conn.execute(sa.text(f'DROP TABLE IF EXISTS "{table.name}"'))
    sync_engine.dispose()
    con = sqlite3.connect(db_file)
    assert (
        con.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name LIKE 'growth_%'"
        ).fetchone()[0]
        == 0
    )
    con.close()

    # El lifespan solo corre el arranque completo fuera de ENVIRONMENT=testing,
    # así que se apunta a la DB temporal y se fuerza development para esta
    # prueba; al final se restaura todo.
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    get_settings.cache_clear()
    dbmod._engine = None
    dbmod._session_factory = None
    try:
        async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
        session_factory = async_sessionmaker(
            bind=async_engine, class_=AsyncSession, expire_on_commit=False
        )

        async def override_get_db():
            async with session_factory() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db] = override_get_db
        try:
            with TestClient(app) as client:
                headers = _auth_headers(client)
                for path in (
                    "/api/v1/growth/competitive/analyses",
                    "/api/v1/growth/optimizer/optimizations",
                    "/api/v1/growth/pricing/proposals",
                    "/api/v1/growth/opportunities/top20",
                    "/api/v1/growth/dashboard/executive",
                    "/api/v1/growth/ai-agent/runs",
                    "/api/v1/growth/approvals/proposals",
                ):
                    res = client.get(path, headers=headers)
                    assert res.status_code == 200, f"{path} -> {res.status_code}: {res.text[:200]}"
        finally:
            app.dependency_overrides.pop(get_db, None)
    finally:
        get_settings.cache_clear()
        dbmod._engine = None
        dbmod._session_factory = None

    con = sqlite3.connect(db_file)
    n_growth = con.execute(
        "SELECT COUNT(*) FROM sqlite_master "
        "WHERE type='table' AND name LIKE 'growth_%'"
    ).fetchone()[0]
    con.close()
    assert n_growth >= 20, f"El arranque no creó las tablas growth_* ({n_growth})"


# ---------------------------------------------------------------------------
# 2. La cadena de migraciones corre desde cero hasta el head
# ---------------------------------------------------------------------------


def test_alembic_upgrade_head_from_scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`alembic upgrade head` sobre una SQLite vacía termina en 0010."""
    from alembic import command
    from alembic.config import Config

    from src.core.config import get_settings

    db_file = tmp_path / "mig.db"
    # alembic/env.py lee la URL de get_settings() (sync_database_url), no del
    # Config que se le pasa, así que hay que apuntar DATABASE_URL a la DB
    # temporal y limpiar la caché de settings.
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()
    try:
        cfg = Config(str(ROOT / "alembic.ini"))
        command.upgrade(cfg, "head")
    finally:
        get_settings.cache_clear()

    con = sqlite3.connect(db_file)
    version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    n_growth = con.execute(
        "SELECT COUNT(*) FROM sqlite_master "
        "WHERE type='table' AND name LIKE 'growth_%'"
    ).fetchone()[0]
    assert "company_users" in [
        r[0]
        for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    ]
    con.close()
    assert version == "20261128_0010"
    assert n_growth >= 20


# ---------------------------------------------------------------------------
# 3. get_paginated acepta `options` (transferencias y conteos de almacén)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_paginated_accepts_options(tmp_path: Path) -> None:
    """BaseRepository.get_paginated con options=[selectinload(...)] no debe
    lanzar TypeError (era el 500 de /warehouses/transfers/list y
    /warehouses/counts/list)."""
    from sqlalchemy.orm import selectinload

    from src.models.warehouse import StockTransfer
    from src.repositories.base import BaseRepository

    db_file = tmp_path / "repo.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    repo = BaseRepository(StockTransfer)

    from src.core.pagination import PaginationParams

    async with factory() as session:
        page = await repo.get_paginated(
            session,
            PaginationParams(page=1, page_size=20),
            options=[selectinload(StockTransfer.items)],
        )
    assert page.total_items == 0
    assert page.items == []
    await engine.dispose()


# ---------------------------------------------------------------------------
# 4. Guardas estáticas del frontend corregido
# ---------------------------------------------------------------------------


def _read_js(name: str) -> str:
    return (ROOT / "src" / "static" / "js" / "views" / name).read_text(encoding="utf-8")


def _code_only(src: str) -> str:
    """Código JS sin comentarios: las guardas buscan patrones en el código y
    los comentarios explicativos del fix 17 mencionan esos mismos patrones."""
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"(?m)^\s*//.*$", "", src)
    src = re.sub(r"(?m)(?<!:)//[^\n]*$", "", src)
    return src


def test_products_dialog_has_mlm171805_and_real_counter() -> None:
    """El diálogo de publicar trae MLM171805 (Materiales/Incluye focos) y el
    contador usa los campos reales de la API paginada."""
    src = _read_js("products.js")
    assert "MLM171805" in src
    assert '"MATERIALS"' in src
    assert '"INCLUDES_BULBS"' in src
    assert '"2748302"' in src  # Plástico
    assert '"242084"' in src  # Incluye focos: No
    assert "CATEGORY_ID_BY_NAME" in src
    assert "res.total_items" in src
    assert "res.total_pages" in src
    code = _code_only(src)
    assert "res.total ||" not in code
    assert "res.pages ||" not in code


def test_automations_has_no_duplicated_api_prefix() -> None:
    """Ninguna llamada de automations.js duplica /api/v1 (api.js ya lo
    antepone); con el prefijo duplicado todo daba 404 y el panel se quedaba
    en 'Cargando...'."""
    src = _read_js("automations.js")
    code = _code_only(src)
    assert "/api/v1/automation/" not in code
    assert re.search(r"api\.(get|post|put|delete)\('/automation/", code)


def test_pricing_uses_real_product_fields() -> None:
    """Precios usa name/sale_price/cost_price/variants[].sku de la API y ya
    no los valores fijos del simulador ni campos inexistentes."""
    src = _read_js("pricing.js")
    assert "prod.name" in src
    assert "prod.sale_price" in src
    assert "prod.cost_price" in src
    code = _code_only(src)
    assert "prod.title" not in code
    assert "prod.sku_code" not in code
    assert "defaultPvp" not in code
    assert "defaultCogs" not in code


def test_inventory_pagination_and_alerts_use_real_fields() -> None:
    """El pie de Inventario usa total_pages/total_items y el panel de
    alertas distingue 'sin registros' de 'todo en rango óptimo'."""
    src = _read_js("inventory.js")
    assert "data.total_pages" in src
    assert "data.total_items" in src
    assert "Sin registros de inventario para evaluar" in src
    code = _code_only(src)
    assert "data.pages ||" not in code
    assert "data.total}" not in code
    assert "p.title" not in code


def test_promotions_and_reports_use_real_product_fields() -> None:
    """Mismo error de campos en Promociones y Reportes: name/variants[].sku
    en vez de title/sku_code; y sin ID de publicación inventado."""
    promos = _read_js("promotions.js")
    assert "p.name" in promos
    promos_code = _code_only(promos)
    assert "MLM11223344" not in promos_code
    assert "prod.sku_code" not in promos_code
    reports = _read_js("reports.js")
    assert "p.name" in reports
    assert "p.sku_code" not in _code_only(reports)
