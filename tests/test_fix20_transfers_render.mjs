// Regresión jsdom del fix 20 (2026-11-28).
//
// Uso: node tests/test_fix20_transfers_render.mjs <escenario>
// Escenarios: empty | null-ids
//
// Monta el warehouses.js REAL en jsdom (como lo monta app.js: el
// contenedor trae "Cargando módulo..." y renderWarehouses lo limpia),
// hace click en la pestaña Transferencias y verifica que la tabla
// renderice.
//
// El escenario null-ids reproduce el fallo latente del fix 19: una
// transferencia con origen/destino nulo tumbaba TODA la pestaña
// (`.slice` sobre null -> TypeError -> div rojo sin tabla). Con el fix
// 20 (shortId) la fila se muestra con "—" y la tabla carga.
//
// Requiere jsdom instalado en el repo (`npm install --no-save jsdom`);
// node_modules/ está en .gitignore y NO va en el parche.
import pkg from "jsdom";
const { JSDOM } = pkg;
import { fileURLToPath } from "node:url";
import path from "node:path";

const scenario = process.argv[2] || "empty";
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const JS_ROOT =
  process.env.JS_ROOT || path.join(ROOT, "src", "static", "js");

const dom = new JSDOM(
  `<!DOCTYPE html><html><head></head><body>` +
    `<div id="app-root"><div id="main-view-container"></div></div>` +
    `</body></html>`,
  { url: "http://127.0.0.1:8000/app", pretendToBeVisual: true }
);

globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.localStorage = dom.window.localStorage;
globalThis.requestAnimationFrame = dom.window.requestAnimationFrame.bind(dom.window);
globalThis.Node = dom.window.Node;
globalThis.Element = dom.window.Element;
globalThis.HTMLElement = dom.window.HTMLElement;

const errors = [];
process.on("unhandledRejection", (e) =>
  errors.push("UNHANDLED: " + (e && e.message ? e.message : String(e)))
);
dom.window.addEventListener("error", (e) => errors.push("WINDOW ERROR: " + e.message));

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json" },
  });

globalThis.fetch = async (url) => {
  const u = String(url);
  if (u.includes("/warehouses/transfers/list")) {
    if (scenario === "null-ids") {
      return json({
        items: [
          {
            id: "t1",
            transfer_number: "TRF-1",
            source_warehouse_id: null,
            target_warehouse_id: null,
            status: "in_transit",
            shipped_at: null,
            items: [],
          },
        ],
        total: 1,
      });
    }
    return json({ items: [], total: 0 });
  }
  return json({ items: [], total: 0 });
};

dom.window.localStorage.setItem("erp_token", "fake");
dom.window.localStorage.setItem(
  "erp_current_company",
  JSON.stringify({ id: "c1", company_id: "c1" })
);

const { renderWarehouses } = await import(
  "file://" + JS_ROOT + "/views/warehouses.js"
);

const viewContainer = document.getElementById("main-view-container");
viewContainer.innerHTML =
  `<div class="flex items-center justify-center p-12 text-slate-400">` +
  `<span>Cargando módulo...</span></div>`;
renderWarehouses(viewContainer);

const tick = (ms) => new Promise((r) => setTimeout(r, ms));
await tick(100);

const failures = [];
if (viewContainer.textContent.includes("Cargando módulo")) {
  failures.push("el adaptador no limpió 'Cargando módulo...'");
}
if (!document.querySelector("#tab-btn-transfers")) {
  failures.push("no montó la vista de Almacenes");
} else {
  document.querySelector("#tab-btn-transfers").click();
  await tick(200);
  const content = document.querySelector("#tab-content-container");
  if (!document.querySelector("#transfers-table-tbody")) {
    failures.push(
      "no renderizó la tabla de Transferencias: " +
        (content ? content.textContent.slice(0, 160) : "NULL")
    );
  }
  if (content && content.querySelector(".text-red-600")) {
    failures.push("mostró el div rojo de error en Transferencias");
  }
  if (scenario === "null-ids") {
    const row = document.querySelector("#transfers-table-tbody tr");
    if (!row || !row.textContent.includes("—")) {
      failures.push("la fila con ids nulos no muestra '—'");
    }
    const tbodyEl = document.querySelector("#transfers-table-tbody");
    if (!tbodyEl || !tbodyEl.textContent.includes("TRF-1")) {
      failures.push("la transferencia TRF-1 no aparece en la tabla");
    }
  }
  if (scenario === "empty" && !document.body.textContent.includes("No hay transferencias registradas")) {
    failures.push("no mostró el estado vacío de transferencias");
  }
}
if (errors.length) failures.push("errores no controlados: " + errors.join(" | "));

if (failures.length) {
  console.error(`FAIL [${scenario}]: ` + failures.join(" ; "));
  process.exit(1);
}
console.log(`OK [${scenario}]`);
