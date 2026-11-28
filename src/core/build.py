"""Identificador de build del ERP.

Fix 18 (2026-11-28): el fix 17 no se veía en vivo porque el proceso que
sirve el puerto 8000 seguía corriendo código viejo (el reinicio tras el
parche no reemplazó el proceso: el nuevo proceso crea las tablas en el
lifespan y LUEGO muere con "address already in use", mientras el viejo
sigue sirviendo el JS anterior). Para que eso se detecte en segundos, el
build_id viaja en /api/v1/health y como marcador en src/static/js/app.js,
y el <script> de index.html lleva ?v=<BUILD_ID> para que el navegador no
reutilice el JS de un build anterior.

REGLA: subir BUILD_ID en cada fix que cambie frontend o backend.
"""

BUILD_ID = "fix19-20261128"
