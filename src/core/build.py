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

Fix 20 (2026-11-28): el ?v= solo estaba en app.js; las 30+ vistas y los
módulos compartidos se importaban con rutas relativas SIN versión
(`./views/warehouses.js`), y los imports relativos NO heredan el query
del módulo que los importa. El navegador podía seguir sirviendo un
warehouses.js viejo (pre-fix19) aunque /health ya dijera fix19: la
prueba es el "Cargando módulo..." pegado en vivo, que el adaptador del
fix 19 limpia en cuanto monta (reproducido en jsdom + SPA real: con el
código fix19 el spinner desaparece y Transferencias carga). Desde este
fix TODOS los imports estáticos y dinámicos de src/static/js llevan
?v=<BUILD_ID>, y el test test_fix20 lo exige: ningún import .js sin
versión.

Fix 21 (2026-12-01): index.html se servía con FileResponse SIN
Cache-Control (el no-store del fix 18 solo cubre /static, y /app y /
no pasan por ahí), así que el navegador podía reutilizar un index.html
viejo que apunta al ?v= del build anterior. Ahora /app y / sirven
index.html con no-store. Además: banner en app.js que avisa cuando el
build servido difiere del build del JS cargado; loadView con try/catch
+ toast en vez de dejar el spinner pegado; timeout de 30 s en api.js;
guardas nulas en dashboard.js; shortId en variant_id de warehouses.js;
mapa de categorías ampliado + fallback por SKU y atributos requeridos
de MLM438480 (OUTPUT_CONNECTORS) y MLM171885 (INCLUDES_POWER_SUPPLY)
en el modal de publicar.
"""

BUILD_ID = "fix21-20261201"
