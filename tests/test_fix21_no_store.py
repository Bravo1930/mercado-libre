"""Pruebas de regresión del fix 21 (2026-12-01).

Causa raíz: index.html se servía con FileResponse SIN Cache-Control. El
no-store del fix 18 solo cubre /static (NoCacheStaticFiles), pero /app y /
no pasan por ahí: el navegador podía reutilizar un index.html viejo que
apunta al ?v= del build anterior, y el fix parecía no aplicado aunque el
proceso sirviera el JS nuevo. Ahora /app y / sirven index.html con
no-store, y el test lo exige.

Además: el banner de auto-chequeo de versión (app.js compara su
APP_BUILD_ID con /api/v1/health) solo funciona si la constante del JS y
el BUILD_ID del backend coinciden; el test exige esa igualdad. Y ningún
import JS puede quedar sin ?v=<BUILD_ID> (patrón del test fix20).
"""
from __future__ import annotations

import re
from pathlib import Path

from starlette.testclient import TestClient

from src.core.build import BUILD_ID
from src.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_ROOT = REPO_ROOT / "src" / "static" / "js"
APP_JS = JS_ROOT / "app.js"

IMPORT_SPEC_RE = re.compile(r"""(?:from\s+['"]|import\(\s*['"])([^'"]+?\.js)(\?v=[^'"]*)?(['"])""")
BARE_SPEC_RE = re.compile(r"""(?:from\s+['"]|import\(\s*['"])([^'"]+?\.js)(['"])""")


def test_build_id_is_fix21():
    """El build vigente debe ser fix21."""
    assert BUILD_ID.startswith("fix21-")


def test_app_serves_index_with_no_store():
    """GET /app debe servir index.html con Cache-Control: no-store."""
    with TestClient(app) as client:
        res = client.get("/app")
    assert res.status_code == 200
    assert res.headers.get("Cache-Control") == "no-store, no-cache, must-revalidate"
    assert f"/static/js/app.js?v={BUILD_ID}" in res.text


def test_root_serves_index_with_no_store_for_html():
    """GET / con Accept: text/html debe servir index.html con no-store.

    Sin Accept HTML la raíz devuelve el JSON de la API (sin no-store);
    eso no cambia: solo el HTML tiene el hueco de caché.
    """
    with TestClient(app) as client:
        res = client.get("/", headers={"Accept": "text/html"})
    assert res.status_code == 200
    assert res.headers.get("Cache-Control") == "no-store, no-cache, must-revalidate"
    assert f"/static/js/app.js?v={BUILD_ID}" in res.text


def test_no_bare_js_imports():
    """Ningún import JS de la SPA puede ir sin ?v=<BUILD_ID> (patrón fix20)."""
    bad: list[str] = []
    for path in sorted(JS_ROOT.rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        for m in IMPORT_SPEC_RE.finditer(text):
            spec, version = m.group(1), m.group(2)
            if not spec.startswith("."):
                continue  # solo importes relativos de la SPA
            if version != f"?v={BUILD_ID}":
                bad.append(f"{path.relative_to(REPO_ROOT)}: {spec} (versión: {version!r})")
        bare = [m.group(1) for m in BARE_SPEC_RE.finditer(text)]
        assert not bare, f"{path.relative_to(REPO_ROOT)}: imports sin versión: {bare}"
    assert not bad, "imports JS sin ?v=<BUILD_ID>:\n" + "\n".join(bad)


def test_app_build_id_matches_backend():
    """La constante APP_BUILD_ID de app.js debe coincidir con BUILD_ID.

    El banner de versión compara el build del JS cargado con el de
    /api/v1/health; si la constante se queda en un fix anterior, el
    banner saldría siempre (o nunca) aunque el backend esté al día.
    """
    text = APP_JS.read_text(encoding="utf-8")
    m = re.search(r"""const APP_BUILD_ID = ["']([^"']+)["']""", text)
    assert m, "app.js no define APP_BUILD_ID"
    assert m.group(1) == BUILD_ID
    assert f"ERP BUILD: {BUILD_ID}" in text
    assert "Hay una versión nueva del ERP: recarga la página" in text


def test_api_timeout_message_present():
    """api.js debe convertir el AbortError en el mensaje en español."""
    api_text = (JS_ROOT / "api.js").read_text(encoding="utf-8")
    assert "AbortController" in api_text
    assert "Tiempo de espera agotado (30 s), inténtalo de nuevo" in api_text
