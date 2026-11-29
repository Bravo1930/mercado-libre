"""Añade ?v=<BUILD_ID> a todos los imports JS de la SPA (fix 20).

Uso: .venv/bin/python scripts/version_js_imports.py   (o python3)
Reescribe en su sitio cada `from './x.js'` / `import('./x.js')` de
src/static/js para que lleve `?v=<BUILD_ID>`. Si el import ya lleva
una versión anterior (?v=fixNN-...), la sustituye. Idempotente.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.core.build import BUILD_ID

JS_DIR = ROOT / "src" / "static" / "js"

# from '...js' / from "...js"  y  import('...js') / import("...js")
PATTERNS = [
    re.compile(r"(from\s+['\"][^'\"]*?\.js)(\?v=[^'\"]*)?(['\"])"),
    re.compile(r"(import\(\s*['\"][^'\"]*?\.js)(\?v=[^'\"]*)?(['\"])"),
]


def main() -> int:
    changed_files = 0
    changed_imports = 0
    for path in sorted(JS_DIR.rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        new_text = text
        for pat in PATTERNS:
            new_text, n = pat.subn(
                lambda m: f"{m.group(1)}?v={BUILD_ID}{m.group(3)}", new_text
            )
            changed_imports += n
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
            changed_files += 1
    print(f"versioned {changed_imports} imports in {changed_files} files (?v={BUILD_ID})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
