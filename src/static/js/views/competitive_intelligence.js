/**
 * Vista de Inteligencia Competitiva (MELI GROWTH AI) — Mercado Libre México.
 * Compara publicaciones, economía unitaria verificable, catálogo, tendencias autorizadas y reportes.
 * Modo estrictamente informativo y de solo lectura (sin cambios comerciales automáticos).
 */

import { api } from '../api.js?v=fix21-20261201';
import { icons } from '../icons.js?v=fix21-20261201';
import { escapeHtml, sanitizeUrl } from '../security.js?v=fix21-20261201';
import { showToast } from '../components/toast.js?v=fix21-20261201';
import { openModal } from '../components/modal.js?v=fix21-20261201';

const CLASSIFICATION_LABELS = {
  high_opportunity: { label: 'Alta Oportunidad', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  growth_candidate: { label: 'Potencial Crecimiento', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
  catalog_opportunity: { label: 'Oportunidad Catálogo', cls: 'bg-indigo-100 text-indigo-800 border-indigo-200' },
  margin_protected: { label: 'Margen Protegido', cls: 'bg-teal-100 text-teal-800 border-teal-200' },
  margin_at_risk: { label: 'Margen en Riesgo', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
  uncompetitive_unprofitable: { label: 'No Igualar (Pérdida)', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  insufficient_data: { label: 'Datos Insuficientes', cls: 'bg-slate-100 text-slate-700 border-slate-200' },
  monitor: { label: 'Monitoreo', cls: 'bg-slate-100 text-slate-700 border-slate-200' },
};

const CONFIDENCE_LABELS = {
  high: { label: 'Alta', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  medium: { label: 'Media', cls: 'bg-amber-50 text-amber-700 border-amber-200' },
  low: { label: 'Baja', cls: 'bg-rose-50 text-rose-700 border-rose-200' },
};

let accountsList = [];
let currentReport = null;

function fmtMoney(val) {
  if (val === null || val === undefined || val === '') return '<span class="text-slate-400">No disp.</span>';
  const num = Number(val);
  if (Number.isNaN(num)) return '<span class="text-slate-400">No disp.</span>';
  return `$${num.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtPct(val) {
  if (val === null || val === undefined || val === '') return 'N/D';
  const num = Number(val);
  if (Number.isNaN(num)) return 'N/D';
  return `${num.toFixed(1)}%`;
}

function getFilterParams(container) {
  const params = {};
  const accountId = container.querySelector('#ci-filter-account')?.value;
  const classification = container.querySelector('#ci-filter-class')?.value;
  const confidence = container.querySelector('#ci-filter-confidence')?.value;
  const minScore = container.querySelector('#ci-filter-min-score')?.value;
  const search = container.querySelector('#ci-filter-search')?.value?.trim();
  const profitableOnly = container.querySelector('#ci-filter-profitable')?.checked;
  const catalogOnly = container.querySelector('#ci-filter-catalog')?.checked;
  const growthOnly = container.querySelector('#ci-filter-growth')?.checked;

  if (accountId) params.account_id = accountId;
  if (classification) params.classification = classification;
  if (confidence) params.confidence_level = confidence;
  if (minScore !== '' && minScore !== undefined) params.min_score = Number(minScore);
  if (search) params.search = search;
  if (profitableOnly) params.profitable_only = true;
  if (catalogOnly) params.catalog_opportunity = true;
  if (growthOnly) params.growth_potential = true;
  return params;
}

export async function renderCompetitiveIntelligence(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <!-- Encabezado -->
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h1 class="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            ${icons.competitive('w-6 h-6 text-blue-600')} Inteligencia Competitiva · MELI GROWTH AI
          </h1>
          <p class="text-sm text-slate-500 mt-1">
            Comparables legales en MLM, economía unitaria verificable (precio, COGS, comisión, envío y margen neto), oportunidades de catálogo y puntuación 0–100.
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button id="ci-btn-export-csv" class="btn-secondary text-xs font-semibold px-3 py-2 flex items-center gap-1.5">
            ${icons.reports('w-4 h-4')} Exportar Reporte CSV
          </button>
          <button id="ci-btn-analyze" class="btn-primary text-xs font-bold px-4 py-2 flex items-center gap-1.5 shadow-sm">
            ${icons.refresh('w-4 h-4')} Analizar Cuenta (Solo Lectura)
          </button>
        </div>
      </div>

      <!-- Aviso de Integridad y Solo Lectura -->
      <div class="p-3.5 rounded-xl bg-blue-50 border border-blue-200 text-xs text-blue-900 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <strong>Modo de solo lectura y evidencia verificable:</strong> No se ejecutan cambios automáticos de precios ni publicaciones. Tampoco se inventan ventas, visitas ni demanda de terceros; cualquier dato omitido por Mercado Libre o sin costo en ERP se reporta explícitamente.
        </div>
        <span class="shrink-0 px-2.5 py-1 rounded-full bg-white border border-blue-200 font-bold text-[11px] text-blue-800">Sin cambios automáticos</span>
      </div>

      <!-- Tarjetas KPI del Reporte -->
      <div id="ci-kpi-grid" class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <div class="card p-4 text-center text-xs text-slate-400 col-span-full">Cargando métricas...</div>
      </div>

      <!-- Filtros Avanzados -->
      <div class="card p-4 space-y-3">
        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Cuenta MeLi</label>
            <select id="ci-filter-account" class="input-field text-xs">
              <option value="">Todas las cuentas</option>
            </select>
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Clasificación</label>
            <select id="ci-filter-class" class="input-field text-xs">
              <option value="">Todas</option>
              <option value="high_opportunity">Alta Oportunidad</option>
              <option value="growth_candidate">Potencial Crecimiento</option>
              <option value="catalog_opportunity">Oportunidad Catálogo</option>
              <option value="margin_protected">Margen Protegido</option>
              <option value="margin_at_risk">Margen en Riesgo</option>
              <option value="uncompetitive_unprofitable">No Igualar (Pérdida)</option>
              <option value="insufficient_data">Datos Insuficientes</option>
            </select>
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Confianza</label>
            <select id="ci-filter-confidence" class="input-field text-xs">
              <option value="">Cualquier nivel</option>
              <option value="high">Alta (>= 75)</option>
              <option value="medium">Media (45–74)</option>
              <option value="low">Baja (&lt; 45)</option>
            </select>
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Score Mínimo (0–100)</label>
            <input id="ci-filter-min-score" type="number" min="0" max="100" placeholder="0" class="input-field text-xs" />
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Buscar MLM / Título</label>
            <input id="ci-filter-search" type="text" placeholder="Ej. MLM123 o Audífonos" class="input-field text-xs" />
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-slate-100">
          <div class="flex flex-wrap items-center gap-4 text-xs text-slate-700 font-medium">
            <label class="inline-flex items-center gap-1.5 cursor-pointer">
              <input id="ci-filter-profitable" type="checkbox" class="rounded border-slate-300 text-blue-600" />
              Solo rentables hoy
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer">
              <input id="ci-filter-catalog" type="checkbox" class="rounded border-slate-300 text-blue-600" />
              Oportunidad de catálogo
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer">
              <input id="ci-filter-growth" type="checkbox" class="rounded border-slate-300 text-blue-600" />
              Potencial de crecimiento
            </label>
          </div>
          <div class="flex items-center gap-2">
            <button id="ci-btn-clear-filters" class="px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-lg">Limpiar</button>
            <button id="ci-btn-apply-filters" class="px-3.5 py-1.5 text-xs font-bold text-white bg-slate-800 hover:bg-slate-900 rounded-lg">Aplicar Filtros</button>
          </div>
        </div>
      </div>

      <!-- Brechas de Disponibilidad de Datos -->
      <div id="ci-missing-data-panel" class="hidden card p-4 border-l-4 border-l-amber-500"></div>

      <!-- Tabla Principal de Publicaciones Analizadas -->
      <div class="card overflow-hidden">
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="bg-slate-50 border-b border-slate-200 text-[11px] font-bold uppercase text-slate-500 tracking-wider">
                <th class="py-3 px-4">Publicación</th>
                <th class="py-3 px-3 text-right">Mi Precio</th>
                <th class="py-3 px-3 text-right">Competencia Observable</th>
                <th class="py-3 px-3 text-right">Margen Neto Real</th>
                <th class="py-3 px-3">Evidencia Demanda</th>
                <th class="py-3 px-3 text-center">Confianza</th>
                <th class="py-3 px-3 text-center">Score 0–100</th>
                <th class="py-3 px-3">Clasificación</th>
                <th class="py-3 px-4 text-right">Acciones</th>
              </tr>
            </thead>
            <tbody id="ci-table-body" class="divide-y divide-slate-100 text-xs">
              <tr><td colspan="9" class="py-8 text-center text-slate-400">Cargando análisis...</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  await loadAccounts(container);
  await loadReportAndTable(container);
  bindEvents(container);
}

async function loadAccounts(container) {
  try {
    accountsList = await api.get('/growth/competitive/accounts');
    const selectEl = container.querySelector('#ci-filter-account');
    if (selectEl && Array.isArray(accountsList)) {
      accountsList.forEach((acct) => {
        const opt = document.createElement('option');
        opt.value = acct.id;
        opt.textContent = `${acct.nickname} (${acct.site_id})`;
        selectEl.appendChild(opt);
      });
    }
  } catch (err) {
    console.warn('No se pudieron cargar cuentas MeLi:', err);
  }
}

async function loadReportAndTable(container) {
  const params = getFilterParams(container);
  try {
    currentReport = await api.get('/growth/competitive/report', params);
    renderKpis(container, currentReport);
    renderMissingDataSummary(container, currentReport);
    renderTable(container, currentReport.items || []);
  } catch (err) {
    showToast(err.message || 'Error al cargar inteligencia competitiva', 'error');
  }
}

function renderKpis(container, rep) {
  const kpiGrid = container.querySelector('#ci-kpi-grid');
  if (!kpiGrid) return;
  kpiGrid.innerHTML = `
    <div class="card p-3.5">
      <span class="block text-[10px] font-bold uppercase text-slate-400">Analizadas</span>
      <span class="block text-xl font-extrabold text-slate-900 mt-1">${Number(rep.total_listings_analyzed || 0)}</span>
    </div>
    <div class="card p-3.5">
      <span class="block text-[10px] font-bold uppercase text-slate-400">Score Promedio</span>
      <span class="block text-xl font-extrabold text-blue-700 mt-1">${Number(rep.avg_opportunity_score || 0).toFixed(1)}<span class="text-xs font-normal text-slate-400">/100</span></span>
    </div>
    <div class="card p-3.5">
      <span class="block text-[10px] font-bold uppercase text-slate-400">Alta Oportunidad</span>
      <span class="block text-xl font-extrabold text-emerald-700 mt-1">${Number(rep.high_opportunity_count || 0)}</span>
    </div>
    <div class="card p-3.5">
      <span class="block text-[10px] font-bold uppercase text-slate-400">Potencial Crecim.</span>
      <span class="block text-xl font-extrabold text-indigo-700 mt-1">${Number(rep.growth_candidates_count || 0)}</span>
    </div>
    <div class="card p-3.5">
      <span class="block text-[10px] font-bold uppercase text-slate-400">Oport. Catálogo</span>
      <span class="block text-xl font-extrabold text-violet-700 mt-1">${Number(rep.catalog_opportunities_count || 0)}</span>
    </div>
    <div class="card p-3.5">
      <span class="block text-[10px] font-bold uppercase text-slate-400">Riesgo Margen</span>
      <span class="block text-xl font-extrabold text-rose-700 mt-1">${Number(rep.margin_at_risk_count || 0) + Number(rep.uncompetitive_unprofitable_count || 0)}</span>
    </div>
  `;
}

function renderMissingDataSummary(container, rep) {
  const panel = container.querySelector('#ci-missing-data-panel');
  if (!panel) return;
  const reasons = rep.top_missing_data_reasons || [];
  if (!reasons.length) {
    panel.classList.add('hidden');
    return;
  }
  panel.classList.remove('hidden');
  panel.innerHTML = `
    <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 mb-2">
      <h3 class="text-xs font-bold uppercase tracking-wider text-amber-900">Transparencia de Disponibilidad de Datos (MeLi / ERP)</h3>
      <span class="text-[11px] font-semibold text-amber-800">Confianza promedio: ${Number(rep.avg_confidence_score || 0).toFixed(1)}/100</span>
    </div>
    <div class="flex flex-wrap gap-2">
      ${reasons.map((r) => `
        <span class="px-2.5 py-1 rounded-lg bg-amber-50 border border-amber-200 text-[11px] text-amber-900">
          ${escapeHtml(r.reason)}: <strong>${Number(r.listings_affected)}</strong>
        </span>
      `).join('')}
    </div>
  `;
}

function renderTable(container, items) {
  const tbody = container.querySelector('#ci-table-body');
  if (!tbody) return;
  if (!items.length) {
    tbody.innerHTML = `
      <tr>
        <td colspan="9" class="py-10 text-center text-slate-500">
          No hay análisis que coincidan con los filtros actuales. Sincroniza publicaciones y presiona <strong>Analizar Cuenta</strong>.
        </td>
      </tr>`;
    return;
  }

  tbody.innerHTML = items.map((row) => {
    const clsMeta = CLASSIFICATION_LABELS[row.classification] || { label: row.classification, cls: 'bg-slate-100 text-slate-700 border-slate-200' };
    const confMeta = CONFIDENCE_LABELS[row.confidence_level] || CONFIDENCE_LABELS.low;
    const score = Number(row.opportunity_score || 0);
    const barColor = score >= 70 ? 'bg-emerald-500' : score >= 45 ? 'bg-amber-500' : 'bg-rose-500';

    const compHtml = row.comparable_count > 0
      ? `<div class="font-semibold text-slate-800">Med: ${fmtMoney(row.comp_median_price)}</div>
         <div class="text-[10px] text-slate-500">Mín: ${fmtMoney(row.comp_min_price)} (${row.comparable_count} obs.)</div>
         <div class="text-[10px] ${Number(row.price_diff_vs_median_pct || 0) > 0 ? 'text-amber-700' : 'text-emerald-700'}">
           Dif vs med: ${row.price_diff_vs_median_pct !== null ? `${Number(row.price_diff_vs_median_pct) > 0 ? '+' : ''}${fmtPct(row.price_diff_vs_median_pct)}` : 'N/D'}
         </div>`
      : `<span class="text-[11px] text-slate-400">Sin comparables</span>`;

    let marginHtml = `<span class="text-[11px] text-slate-400">No calculable (falta COGS/tarifa)</span>`;
    if (row.net_margin_mxn !== null && row.net_margin_mxn !== undefined) {
      const mVal = Number(row.net_margin_mxn);
      marginHtml = `
        <div class="font-bold ${mVal > 0 ? 'text-emerald-700' : 'text-rose-700'}">${fmtMoney(row.net_margin_mxn)}</div>
        <div class="text-[10px] text-slate-500">${fmtPct(row.net_margin_pct)} margen</div>
        ${row.profitable_to_match_min_comp === false ? '<span class="inline-block mt-0.5 px-1.5 py-0.5 text-[9px] font-bold bg-rose-100 text-rose-800 rounded">Igualar mín = Pérdida</span>' : ''}
      `;
    }

    const demandHtml = `
      <div class="text-[11px] font-medium text-slate-700">${escapeHtml(row.demand_evidence_level)}</div>
      <div class="text-[10px] text-slate-500">
        Órd 30d: ${row.own_orders_30d !== null ? row.own_orders_30d : 'N/D'} · Vis: ${row.own_visits_30d !== null ? row.own_visits_30d : 'N/D'}
      </div>
    `;

    return `
      <tr class="hover:bg-slate-50/80 transition-smooth">
        <td class="py-3 px-4 max-w-xs">
          <div class="font-bold text-slate-900 truncate" title="${escapeHtml(row.title)}">${escapeHtml(row.title)}</div>
          <div class="text-[10px] font-mono text-slate-500 flex items-center gap-2 mt-0.5">
            <span>${escapeHtml(row.meli_item_id)}</span>
            ${row.catalog_opportunity ? '<span class="px-1.5 py-0.2 rounded bg-indigo-50 text-indigo-700 font-sans font-bold">Catálogo</span>' : ''}
            ${row.growth_potential ? '<span class="px-1.5 py-0.2 rounded bg-blue-50 text-blue-700 font-sans font-bold">Crecimiento</span>' : ''}
          </div>
        </td>
        <td class="py-3 px-3 text-right font-bold text-slate-900">${fmtMoney(row.my_price)}</td>
        <td class="py-3 px-3 text-right">${compHtml}</td>
        <td class="py-3 px-3 text-right">${marginHtml}</td>
        <td class="py-3 px-3">${demandHtml}</td>
        <td class="py-3 px-3 text-center">
          <span class="inline-flex px-2 py-0.5 rounded-full border text-[10px] font-bold ${confMeta.cls}">
            ${confMeta.label} (${Number(row.confidence_score)})
          </span>
        </td>
        <td class="py-3 px-3 text-center">
          <div class="font-extrabold text-slate-900">${score}</div>
          <div class="w-16 mx-auto h-1.5 bg-slate-200 rounded-full overflow-hidden mt-1">
            <div class="h-full ${barColor}" style="width: ${score}%"></div>
          </div>
        </td>
        <td class="py-3 px-3">
          <span class="inline-flex px-2 py-0.5 rounded-lg border text-[10px] font-bold ${clsMeta.cls}">
            ${escapeHtml(clsMeta.label)}
          </span>
        </td>
        <td class="py-3 px-4 text-right">
          <button data-analysis-id="${escapeHtml(row.id)}" class="btn-ci-detail px-2.5 py-1.5 text-[11px] font-bold text-blue-700 bg-blue-50 hover:bg-blue-100 rounded-lg">
            Ver Detalle
          </button>
        </td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('.btn-ci-detail').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-analysis-id');
      if (id) openDetailModal(id);
    });
  });
}

async function openDetailModal(analysisId) {
  try {
    const detail = await api.get(`/growth/competitive/analyses/${analysisId}`);
    const history = await api.get(
      `/growth/competitive/accounts/${detail.meli_account_id}/listings/${encodeURIComponent(detail.meli_item_id)}/history`
    );

    const missing = (detail.data_availability && detail.data_availability.missing_fields) || [];
    const recs = detail.recommendations || [];
    const comparables = detail.comparables || [];

    const html = `
      <div class="space-y-4 text-xs text-slate-700 max-h-[75vh] overflow-y-auto pr-1">
        <div class="p-3 rounded-xl bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div class="font-bold text-sm text-slate-900">${escapeHtml(detail.title)}</div>
            <div class="font-mono text-[11px] text-slate-500">${escapeHtml(detail.meli_item_id)} · Categoría: ${escapeHtml(detail.category_id || 'N/D')}</div>
          </div>
          <div class="text-right">
            <span class="text-lg font-extrabold text-blue-700">${Number(detail.opportunity_score)}/100</span>
            <div class="text-[10px] text-slate-500">Confianza: ${escapeHtml(detail.confidence_level)} (${Number(detail.confidence_score)}/100)</div>
          </div>
        </div>

        <!-- Economía Unitaria -->
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <div class="p-2.5 rounded-lg border border-slate-200">
            <span class="block text-[10px] text-slate-400 uppercase">Mi Precio</span>
            <strong class="text-sm text-slate-900">${fmtMoney(detail.my_price)}</strong>
          </div>
          <div class="p-2.5 rounded-lg border border-slate-200">
            <span class="block text-[10px] text-slate-400 uppercase">COGS (${escapeHtml(detail.cost_source)})</span>
            <strong class="text-sm text-slate-900">${fmtMoney(detail.unit_cost)}</strong>
          </div>
          <div class="p-2.5 rounded-lg border border-slate-200">
            <span class="block text-[10px] text-slate-400 uppercase">Comisión (${escapeHtml(detail.commission_source)})</span>
            <strong class="text-sm text-slate-900">${fmtMoney(detail.commission_amount)}</strong>
          </div>
          <div class="p-2.5 rounded-lg border border-slate-200">
            <span class="block text-[10px] text-slate-400 uppercase">Margen Neto</span>
            <strong class="text-sm ${Number(detail.net_margin_mxn || 0) > 0 ? 'text-emerald-700' : 'text-rose-700'}">${fmtMoney(detail.net_margin_mxn)} (${fmtPct(detail.net_margin_pct)})</strong>
          </div>
        </div>

        ${missing.length ? `
          <div class="p-3 rounded-lg bg-amber-50 border border-amber-200">
            <strong class="block text-amber-900 mb-1">Datos no proporcionados por Mercado Libre o ERP:</strong>
            <ul class="list-disc pl-4 space-y-0.5 text-amber-800">
              ${missing.map((m) => `<li>${escapeHtml(m)}</li>`).join('')}
            </ul>
          </div>
        ` : ''}

        ${recs.length ? `
          <div class="p-3 rounded-lg bg-blue-50 border border-blue-200">
            <strong class="block text-blue-900 mb-1">Recomendaciones informativas (sin ejecución automática):</strong>
            <ul class="list-disc pl-4 space-y-1 text-blue-900">
              ${recs.map((r) => `<li>${escapeHtml(r.message)}</li>`).join('')}
            </ul>
          </div>
        ` : ''}

        <!-- Comparables Observables -->
        <div>
          <h4 class="font-bold text-slate-900 mb-1.5">Competencia Observable (${comparables.length})</h4>
          ${comparables.length ? `
            <div class="border border-slate-200 rounded-lg overflow-hidden">
              <table class="w-full text-left text-[11px]">
                <thead class="bg-slate-50 border-b border-slate-200">
                  <tr>
                    <th class="p-2">Producto</th>
                    <th class="p-2 text-right">Precio</th>
                    <th class="p-2">Base / Similitud</th>
                    <th class="p-2">Logística</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-slate-100">
                  ${comparables.slice(0, 10).map((c) => `
                    <tr>
                      <td class="p-2 max-w-[220px] truncate">
                        ${c.permalink ? `<a href="${sanitizeUrl(c.permalink)}" target="_blank" rel="noopener noreferrer" class="text-blue-700 hover:underline font-medium">${escapeHtml(c.title)}</a>` : escapeHtml(c.title)}
                      </td>
                      <td class="p-2 text-right font-bold">${fmtMoney(c.price)}</td>
                      <td class="p-2">${escapeHtml(c.match_basis)} (${Number(c.similarity_score).toFixed(0)}%)</td>
                      <td class="p-2">${escapeHtml(c.logistic_type || 'N/D')} ${c.free_shipping ? '· Envío gratis' : ''}</td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          ` : '<p class="text-slate-400">No se encontraron productos comparables en fuentes públicas oficiales.</p>'}
        </div>

        <!-- Historial -->
        <div>
          <h4 class="font-bold text-slate-900 mb-1.5">Historial de Análisis (${history.length})</h4>
          <div class="border border-slate-200 rounded-lg overflow-hidden">
            <table class="w-full text-left text-[11px]">
              <thead class="bg-slate-50 border-b border-slate-200">
                <tr>
                  <th class="p-2">Fecha</th>
                  <th class="p-2 text-right">Precio</th>
                  <th class="p-2 text-right">Mediana Comp.</th>
                  <th class="p-2 text-center">Score</th>
                  <th class="p-2">Clasificación</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-100">
                ${history.map((h) => `
                  <tr>
                    <td class="p-2 font-mono">${escapeHtml(new Date(h.analyzed_at).toLocaleString('es-MX'))}</td>
                    <td class="p-2 text-right">${fmtMoney(h.my_price)}</td>
                    <td class="p-2 text-right">${fmtMoney(h.comp_median_price)}</td>
                    <td class="p-2 text-center font-bold">${Number(h.opportunity_score)}</td>
                    <td class="p-2">${escapeHtml((CLASSIFICATION_LABELS[h.classification] || {}).label || h.classification)}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    openModal({
      title: `Detalle Competitivo · ${detail.meli_item_id}`,
      content: html,
      size: 'xl',
    });
  } catch (err) {
    showToast(err.message || 'No se pudo abrir el detalle del análisis', 'error');
  }
}

function bindEvents(container) {
  container.querySelector('#ci-btn-apply-filters')?.addEventListener('click', () => loadReportAndTable(container));
  container.querySelector('#ci-btn-clear-filters')?.addEventListener('click', () => {
    ['#ci-filter-account', '#ci-filter-class', '#ci-filter-confidence', '#ci-filter-min-score', '#ci-filter-search']
      .forEach((sel) => {
        const el = container.querySelector(sel);
        if (el) el.value = '';
      });
    ['#ci-filter-profitable', '#ci-filter-catalog', '#ci-filter-growth'].forEach((sel) => {
      const el = container.querySelector(sel);
      if (el) el.checked = false;
    });
    loadReportAndTable(container);
  });

  container.querySelector('#ci-btn-analyze')?.addEventListener('click', async () => {
    let targetAccountId = container.querySelector('#ci-filter-account')?.value;
    if (!targetAccountId && accountsList.length > 0) {
      targetAccountId = accountsList[0].id;
    }
    if (!targetAccountId) {
      showToast('Conecta primero una cuenta de Mercado Libre antes de ejecutar el análisis.', 'warning');
      return;
    }
    try {
      showToast('Ejecutando análisis competitivo en modo solo lectura...', 'info');
      const res = await api.post(`/growth/competitive/accounts/${targetAccountId}/analyze`, {});
      showToast(`Análisis completado: ${res.listings_analyzed} publicaciones analizadas.`, 'success');
      await loadReportAndTable(container);
    } catch (err) {
      showToast(err.message || 'Error ejecutando análisis competitivo', 'error');
    }
  });

  container.querySelector('#ci-btn-export-csv')?.addEventListener('click', async () => {
    try {
      const params = getFilterParams(container);
      const qs = new URLSearchParams(params).toString();
      const endpoint = qs ? `/growth/competitive/report/export?${qs}` : '/growth/competitive/report/export';
      const blob = await api.downloadBlob(endpoint);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'reporte_inteligencia_competitiva.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      showToast(err.message || 'Error exportando reporte CSV', 'error');
    }
  });
}
