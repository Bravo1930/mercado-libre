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
"""

BUILD_ID = "fix20-20261128"
