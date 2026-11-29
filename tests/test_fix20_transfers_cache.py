"""Pruebas de regresión del fix 20 (2026-11-28).

Causa raíz del error vivo en Almacenes -> Transferencias: el ?v=<BUILD_ID>
solo estaba en app.js. Las 30+ vistas y los módulos compartidos se
importaban con rutas relativas SIN versión (`./views/warehouses.js`), y
los imports relativos NO heredan el query del módulo que los importa.
El navegador podía seguir sirviendo un warehouses.js viejo (pre-fix19)
aunque /health ya dijera fix19. La prueba es el "Cargando módulo..."
pegado en vivo: el adaptador del fix 19 lo limpia en cuanto monta, así
que con código fix19 ese texto no puede quedarse (reproducido en jsdom
y contra la SPA real con backend en vivo: con fix19 el spinner
desaparece y Transferencias carga). Con el fix 20 TODOS los imports JS
llevan ?v=<BUILD_ID> y ningún import .js sin versión puede existir.

Además: una transferencia con origen/destino nulo tumbaba TODA la
pestaña (`.slice` sobre null -> TypeError -> div rojo sin tabla);
el fix 20 muestra "—" (shortId) y la tabla carga.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from src.core.build import BUILD_ID
from src.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_ROOT = REPO_ROOT / "src" / "static" / "js"

# from '...js' / import('...js') — el especificador debe terminar en .js?v=<BUILD_ID>
IMPORT_SPEC_RE = re.compile(r"""(?:from\s+['"]|import\(\s*['"])([^'"]+?\.js)(\?v=[^'"]*)?(['"])""")
BARE_SPEC_RE = re.compile(r"""(?:from\s+['"]|import\(\s*['"])([^'"]+?\.js)(['"])""")


def test_no_bare_js_imports():
    """Ningún import JS de la SPA puede ir sin ?v=<BUILD_ID>.

    Antes del fix 20 había 182 imports sin versión (181 estáticos + 1
    dinámico en header.js); un navegador con cualquiera de ellos en
    caché sirve código viejo aunque /health diga el build nuevo.
    """
    assert BUILD_ID.startswith("fix20-")
    bad: list[str] = []
    for path in sorted(JS_ROOT.rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        for m in IMPORT_SPEC_RE.finditer(text):
            spec, version = m.group(1), m.group(2)
            if not spec.startswith("."):
                continue  # solo importes relativos de la SPA
            if version != f"?v={BUILD_ID}":
                bad.append(f"{path.relative_to(REPO_ROOT)}: {spec} (versión: {version!r})")
        # Doble seguridad: no debe quedar ningún especificador .js pelado.
        bare = [m.group(1) for m in BARE_SPEC_RE.finditer(text)]
        assert not bare, f"{path.relative_to(REPO_ROOT)}: imports sin versión: {bare}"
    assert not bad, "imports JS sin ?v=<BUILD_ID>:\n" + "\n".join(bad)


def test_index_html_versions_all_local_assets():
    """index.html debe cargar app.js y styles.css con ?v=<BUILD_ID>."""
    with TestClient(app) as client:
        res = client.get("/app")
    assert res.status_code == 200
    assert f"/static/js/app.js?v={BUILD_ID}" in res.text
    assert f"/static/css/styles.css?v={BUILD_ID}" in res.text


def test_served_view_imports_are_versioned():
    """El warehouses.js SERVIDO por HTTP debe importar con ?v=<BUILD_ID>.

    Es el archivo que el navegador cacheaba sin versión: si el texto
    servido no lleva el query, la caché vieja vuelve a ganar.
    """
    with TestClient(app) as client:
        res = client.get("/static/js/views/warehouses.js")
    assert res.status_code == 200
    assert "?v=" + BUILD_ID in res.text
    assert "../api.js?v=" + BUILD_ID in res.text


def test_build_id_is_fix20_everywhere():
    """El build vigente debe ser fix20 en /health, en el marcador de
    app.js y en el ?v= de index.html."""
    assert BUILD_ID.startswith("fix20-")
    with TestClient(app) as client:
        assert client.get("/api/v1/health").json()["build_id"] == BUILD_ID
        assert f"ERP BUILD: {BUILD_ID}" in client.get("/static/js/app.js").text
        assert f"/static/js/app.js?v={BUILD_ID}" in client.get("/app").text


def _node_with_jsdom_available() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    probe = subprocess.run(
        [node, "-e", "require.resolve('jsdom')"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return probe.returncode == 0


@pytest.mark.parametrize("scenario", ["empty", "null-ids"])
def test_transfers_renders_in_jsdom(scenario):
    """Render de Transferencias con el warehouses.js real en jsdom.

    empty: lista vacía -> tabla + estado vacío, sin div rojo.
    null-ids: transferencia con origen/destino nulos -> la tabla carga
    y la fila muestra "—" (antes del fix: div rojo
    "Cannot read properties of null (reading 'slice')" sin tabla).
    Requiere node + jsdom en el repo (`npm install --no-save jsdom`).
    """
    if not _node_with_jsdom_available():
        pytest.skip("node + jsdom no disponibles (npm install --no-save jsdom)")
    script = REPO_ROOT / "tests" / "test_fix20_transfers_render.mjs"
    proc = subprocess.run(
        [shutil.which("node"), str(script), scenario],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
