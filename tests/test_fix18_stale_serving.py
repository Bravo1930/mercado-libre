"""Pruebas de regresión del fix 18 (2026-11-28).

Causa raíz del fix 17 "invisible" en vivo: el proceso que sirve el puerto
8000 seguía corriendo código anterior al fix 17. El reinicio tras aplicar
el parche no reemplazó el proceso (el nuevo proceso crea las tablas en el
lifespan y LUEGO muere con "address already in use", mientras el viejo
sigue sirviendo el JS anterior), y como las tablas ya existían, los
endpoints Growth dejaron de dar 500 — así que el backend parecía
arreglado mientras el frontend seguía viejo. Verificado por experimento:
un segundo uvicorn sobre el mismo puerto corre el lifespan (crea tablas)
y después falla el bind.

Por eso el fix 18 hace que el build sea verificable en segundos:
- /api/v1/health incluye build_id (src/core/build.py).
- /static/js/app.js lleva el marcador "ERP BUILD: <BUILD_ID>".
- index.html carga app.js con ?v=<BUILD_ID> (invalida caché del navegador).
- Los estáticos se sirven con Cache-Control: no-store fuera de producción.

Además cubre los defectos reales de código que quedaban tras el fix 17:
- Carrera en las pestañas de Almacenes: un fetch viejo escribía innerHTML
  sobre un elemento que ya no existe ("Cannot set properties of null").
- ECA: un Promise.all hacía que una sola llamada fallida dejara todo el
  panel en "Cargando..." para siempre.
- SaaS/Seguridad: el 403 se detectaba solo por el texto del mensaje.
"""

from __future__ import annotations

import re
from pathlib import Path

from starlette.testclient import TestClient

from src.core.build import BUILD_ID
from src.main import app

JS_ROOT = Path(__file__).resolve().parent.parent / "src" / "static" / "js"


def test_health_includes_build_id():
    """El build que sirve el proceso debe ser visible en /health."""
    with TestClient(app) as client:
        data = client.get("/api/v1/health").json()
    assert data["build_id"] == BUILD_ID
    # Fix 20: el build vigente es fix20 (antes fix19); el resto del test
    # sigue valiendo igual: el build debe ser visible y coincidir en los
    # tres sitios (health, marcador de app.js, ?v= de index.html).
    assert BUILD_ID.startswith("fix20-")


def test_served_app_js_contains_build_marker():
    """El JS servido por HTTP debe llevar el marcador del build vigente."""
    with TestClient(app) as client:
        res = client.get("/static/js/app.js")
    assert res.status_code == 200
    assert f"ERP BUILD: {BUILD_ID}" in res.text


def test_index_html_loads_versioned_app_js():
    """index.html debe cargar app.js con ?v=<BUILD_ID> (anti-caché)."""
    with TestClient(app) as client:
        res = client.get("/app")
    assert res.status_code == 200
    assert f"/static/js/app.js?v={BUILD_ID}" in res.text


def test_static_js_served_no_store_outside_production():
    """Fuera de producción los estáticos no deben cachearse."""
    with TestClient(app) as client:
        res = client.get("/static/js/app.js")
    assert res.status_code == 200
    assert "no-store" in res.headers.get("cache-control", "")


def test_api_client_attaches_http_status_to_errors():
    """api.js debe adjuntar err.status para detectar el 403 sin depender
    del texto del mensaje."""
    src = (JS_ROOT / "api.js").read_text(encoding="utf-8")
    assert "error.status = response.status" in src


def test_saas_and_security_detect_403_by_status():
    """SaaS y Seguridad deben mostrar 'Acceso restringido' ante un 403,
    detectado por status y no solo por el texto."""
    for name in ("saas_admin.js", "security.js"):
        src = (JS_ROOT / "views" / name).read_text(encoding="utf-8")
        assert "err.status === 403" in src, name
        assert "Acceso restringido" in src, name


def test_automation_loads_sections_independently():
    """ECA no debe usar un Promise.all que deje todo en 'Cargando...' si
    una sola llamada falla; cada sección muestra su propio error."""
    src = (JS_ROOT / "views" / "automations.js").read_text(encoding="utf-8")
    assert "Promise.allSettled" in src
    assert "Promise.all([" not in src
    assert "No se pudo cargar esta sección" in src


def test_warehouses_tab_renders_are_generation_guarded():
    """Cada render de pestaña de Almacenes debe abortar si ya no es el
    vigente, y nunca escribir innerHTML sobre un elemento nulo."""
    src = (JS_ROOT / "views" / "warehouses.js").read_text(encoding="utf-8")
    assert "viewSeq" in src
    assert src.count("if (seq !== viewSeq) return;") >= 6
    assert "if (!tbody) return;" in src
    assert "if (!grid) return;" in src


def test_lamp_category_lookup_is_normalized():
    """La deducción de MLM171805 por nombre de categoría debe ser
    insensible a capitalización y aceptar 'Lámparas de Pared'."""
    src = (JS_ROOT / "views" / "products.js").read_text(encoding="utf-8")
    assert '"lámparas de pared": "MLM171805"' in src
    assert '.toLowerCase()' in src
