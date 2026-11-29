/**
 * Panel Ejecutivo de SALES OPPORTUNITIES (MELI GROWTH AI).
 * Detecta los 10 tipos de oportunidades comerciales con evidencia real, ranking Top 20 y control de causalidad.
 */

import { api } from '../api.js?v=fix20-20261128';
import { icons } from '../icons.js?v=fix20-20261128';
import { escapeHtml } from '../security.js?v=fix20-20261128';
import { showToast } from '../components/toast.js?v=fix20-20261128';
import { openModal, closeModal } from '../components/modal.js?v=fix20-20261128';

const CLS_BADGES = {
  oportunidad_alta: { label: 'Oportunidad Alta', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  oportunidad_media: { label: 'Oportunidad Media', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
  oportunidad_baja: { label: 'Oportunidad Baja', cls: 'bg-slate-100 text-slate-700 border-slate-200' },
  requiere_investigacion: { label: 'Requiere Investigación', cls: 'bg-amber-100 text-amber-900 border-amber-300' },
};

const SIGNAL_LABELS = {
  high_visits_low_sales: 'Muchas visitas / pocas ventas',
  growing_sales: 'Ventas crecientes',
  declining_sales: 'Ventas decrecientes',
  low_inventory: 'Bajo inventario',
  high_margin: 'Margen elevado',
  low_listing_quality: 'Baja calidad publicación',
  optimization_opportunity: 'Oportunidad optimización',
  seasonality: 'Estacionalidad',
  replenishment_needed: 'Requiere reposición',
  promotion_opportunity: 'Oportunidad promoción',
};

let soAccounts = [];
let soPanel = null;
let soAllItems = [];

function fmtMoney(v) {
  if (v === null || v === undefined || v === '') return '<span class="text-slate-400">No cuantif.</span>';
  const n = Number(v);
  return Number.isNaN(n) ? '<span class="text-slate-400">N/D</span>' : `$${n.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export async function renderSalesOpportunities(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <!-- Encabezado -->
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h1 class="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            ${icons.opportunities('w-6 h-6 text-amber-500')} Panel Ejecutivo · Sales Opportunities
          </h1>
          <p class="text-sm text-slate-500 mt-1">
            Ranking Top 20 de atención prioritaria, detección en 10 señales reales de negocio y separación estricta entre correlación y causalidad.
          </p>
        </div>
        <button id="so-btn-scan" class="btn-primary text-xs font-bold px-4 py-2 flex items-center gap-1.5 shadow-sm">
          ${icons.refresh('w-4 h-4')} Escanear Oportunidades Reales
        </button>
      </div>

      <!-- KPIs del Panel Ejecutivo -->
      <div id="so-exec-kpis" class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <div class="card p-4 text-center text-xs text-slate-400 col-span-full">Cargando panel ejecutivo...</div>
      </div>

      <!-- Distribución por Señal y Brechas de Información -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div id="so-signal-summary" class="card p-4 text-xs"></div>
        <div id="so-missing-summary" class="card p-4 text-xs"></div>
      </div>

      <!-- Filtros del Explorador -->
      <div class="card p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
        <div>
          <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Cuenta MeLi</label>
          <select id="so-filter-account" class="input-field text-xs">
            <option value="">Todas las cuentas</option>
          </select>
        </div>
        <div>
          <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Clasificación</label>
          <select id="so-filter-class" class="input-field text-xs">
            <option value="">Todas</option>
            <option value="oportunidad_alta">Oportunidad Alta</option>
            <option value="oportunidad_media">Oportunidad Media</option>
            <option value="oportunidad_baja">Oportunidad Baja</option>
            <option value="requiere_investigacion">Requiere Investigación</option>
          </select>
        </div>
        <div>
          <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Señal Detectada</label>
          <select id="so-filter-signal" class="input-field text-xs">
            <option value="">Todas las 10 señales</option>
            ${Object.entries(SIGNAL_LABELS).map(([k, lbl]) => `<option value="${k}">${escapeHtml(lbl)}</option>`).join('')}
          </select>
        </div>
        <div>
          <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Buscar Producto / SKU / MLM</label>
          <input id="so-filter-search" type="text" placeholder="Ej. SKU, MLM o nombre" class="input-field text-xs" />
        </div>
        <div class="flex justify-end">
          <button id="so-btn-apply" class="px-4 py-2 text-xs font-bold text-white bg-slate-800 hover:bg-slate-900 rounded-lg">Filtrar</button>
        </div>
      </div>

      <!-- Ranking Top 20 -->
      <div class="card overflow-hidden">
        <div class="p-4 border-b border-slate-200 flex items-center justify-between bg-slate-50">
          <h2 class="text-sm font-extrabold text-slate-900 uppercase tracking-wider">Ranking Top 20 Productos con Mayor Atención</h2>
          <span class="text-[11px] text-slate-500">Ordenado por prioridad y confianza verificable</span>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="bg-slate-50 border-b border-slate-200 text-[11px] font-bold uppercase text-slate-500">
                <th class="py-3 px-3 text-center">#</th>
                <th class="py-3 px-3">Producto / SKU / MLM</th>
                <th class="py-3 px-3">Problema Detectado</th>
                <th class="py-3 px-3">Clasificación</th>
                <th class="py-3 px-3 text-right">Impacto Est.</th>
                <th class="py-3 px-3 text-center">Riesgo / Conf.</th>
                <th class="py-3 px-3">Acción Propuesta</th>
                <th class="py-3 px-3 text-right">Detalle</th>
              </tr>
            </thead>
            <tbody id="so-top20-body" class="divide-y divide-slate-100 text-xs">
              <tr><td colspan="8" class="py-8 text-center text-slate-400">Cargando ranking...</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Explorador Completo Filtrado -->
      <div class="card overflow-hidden">
        <div class="p-4 border-b border-slate-200 flex items-center justify-between">
          <h2 class="text-sm font-bold text-slate-900">Todas las Oportunidades Detectadas (<span id="so-all-count">0</span>)</h2>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="bg-slate-50 border-b border-slate-200 text-[11px] font-bold uppercase text-slate-500">
                <th class="py-2.5 px-3">Producto / SKU</th>
                <th class="py-2.5 px-3">Señal</th>
                <th class="py-2.5 px-3">Clasificación</th>
                <th class="py-2.5 px-3">Problema</th>
                <th class="py-2.5 px-3 text-right">Impacto</th>
                <th class="py-2.5 px-3 text-center">Confianza</th>
                <th class="py-2.5 px-3 text-right">Evidencia</th>
              </tr>
            </thead>
            <tbody id="so-all-body" class="divide-y divide-slate-100 text-xs"></tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  await loadAccounts(container);
  await refreshAll(container);
  bindEvents(container);
}

async function loadAccounts(container) {
  try {
    soAccounts = await api.get('/growth/competitive/accounts');
    const sel = container.querySelector('#so-filter-account');
    if (sel && Array.isArray(soAccounts)) {
      soAccounts.forEach((a) => {
        const opt = document.createElement('option');
        opt.value = a.id;
        opt.textContent = `${a.nickname} (${a.site_id})`;
        sel.appendChild(opt);
      });
    }
  } catch (err) {
    console.warn('Error cargando cuentas:', err);
  }
}

async function refreshAll(container) {
  const accountId = container.querySelector('#so-filter-account')?.value || '';
  const listParams = {};
  if (accountId) listParams.account_id = accountId;
  const cls = container.querySelector('#so-filter-class')?.value;
  const sig = container.querySelector('#so-filter-signal')?.value;
  const search = container.querySelector('#so-filter-search')?.value?.trim();
  if (cls) listParams.classification = cls;
  if (sig) listParams.opportunity_type = sig;
  if (search) listParams.search = search;

  try {
    const [panel, items] = await Promise.all([
      api.get('/growth/opportunities/executive-panel', accountId ? { account_id: accountId } : {}),
      api.get('/growth/opportunities', listParams),
    ]);
    soPanel = panel;
    soAllItems = items;
    renderExecutivePanel(container, panel);
    renderAllOpportunities(container, items);
  } catch (err) {
    showToast(err.message || 'Error al cargar oportunidades comerciales', 'error');
  }
}

function renderExecutivePanel(container, panel) {
  const kpiEl = container.querySelector('#so-exec-kpis');
  if (kpiEl) {
    kpiEl.innerHTML = `
      <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-slate-400">Oportunidades</span><span class="block text-xl font-extrabold text-slate-900 mt-1">${Number(panel.total_opportunities)}</span></div>
      <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-emerald-700">Oport. Alta</span><span class="block text-xl font-extrabold text-emerald-700 mt-1">${Number(panel.high_opportunities)}</span></div>
      <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-blue-700">Oport. Media</span><span class="block text-xl font-extrabold text-blue-700 mt-1">${Number(panel.medium_opportunities)}</span></div>
      <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-slate-500">Oport. Baja</span><span class="block text-xl font-extrabold text-slate-700 mt-1">${Number(panel.low_opportunities)}</span></div>
      <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-amber-700">Req. Investigación</span><span class="block text-xl font-extrabold text-amber-700 mt-1">${Number(panel.requires_investigation)}</span></div>
      <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-indigo-700">Impacto Verif.</span><span class="block text-lg font-extrabold text-indigo-700 mt-1">${fmtMoney(panel.total_verified_estimated_impact_mxn)}</span></div>
    `;
  }

  const sigEl = container.querySelector('#so-signal-summary');
  if (sigEl) {
    const entries = Object.entries(panel.by_signal_type || {});
    sigEl.innerHTML = `
      <h3 class="font-bold text-slate-900 mb-2">Detecciones por Tipo de Señal (10 Dimensiones)</h3>
      <div class="flex flex-wrap gap-1.5">
        ${entries.length ? entries.map(([k, cnt]) => `<span class="px-2 py-1 rounded-lg bg-slate-100 border border-slate-200 text-[11px]">${escapeHtml(SIGNAL_LABELS[k] || k)}: <strong>${Number(cnt)}</strong></span>`).join('') : '<span class="text-slate-400">Sin detecciones aún.</span>'}
      </div>
    `;
  }

  const missEl = container.querySelector('#so-missing-summary');
  if (missEl) {
    const m = panel.missing_data_summary || [];
    missEl.innerHTML = `
      <div class="flex justify-between items-center mb-2">
        <h3 class="font-bold text-slate-900">Datos Faltantes (Sin Simulación)</h3>
        <span class="text-[11px] font-semibold text-slate-500">Confianza prom.: ${Number(panel.avg_confidence_score || 0).toFixed(1)}/100</span>
      </div>
      <div class="flex flex-wrap gap-1.5">
        ${m.length ? m.map((x) => `<span class="px-2 py-1 rounded-lg bg-amber-50 border border-amber-200 text-amber-900 text-[11px]">${escapeHtml(x.reason)}: <strong>${Number(x.count)}</strong></span>`).join('') : '<span class="text-emerald-700">Cobertura completa de señales verificables.</span>'}
      </div>
    `;
  }

  const topBody = container.querySelector('#so-top20-body');
  if (!topBody) return;
  const top20 = panel.top_20_ranking || [];
  if (!top20.length) {
    topBody.innerHTML = '<tr><td colspan="8" class="py-8 text-center text-slate-400">Sin oportunidades para el ranking Top 20. Presiona <strong>Escanear Oportunidades Reales</strong>.</td></tr>';
    return;
  }

  topBody.innerHTML = top20.map((item) => {
    const o = item.opportunity;
    const clsMeta = CLS_BADGES[o.classification] || CLS_BADGES.requiere_investigacion;
    return `
      <tr class="hover:bg-slate-50/80 transition-smooth">
        <td class="py-3 px-3 text-center font-extrabold text-slate-900">#${Number(item.rank)}</td>
        <td class="py-3 px-3 max-w-[220px]">
          <div class="font-bold text-slate-900 truncate" title="${escapeHtml(o.product_name)}">${escapeHtml(o.product_name)}</div>
          <div class="text-[10px] font-mono text-slate-500">${escapeHtml(o.meli_item_id)} ${o.seller_sku ? `· SKU: ${escapeHtml(o.seller_sku)}` : ''}</div>
          <div class="text-[10px] text-indigo-700 font-semibold">${escapeHtml(SIGNAL_LABELS[o.opportunity_type] || o.opportunity_type)}</div>
        </td>
        <td class="py-3 px-3 max-w-xs text-slate-700">${escapeHtml(o.detected_problem)}</td>
        <td class="py-3 px-3">
          <span class="inline-flex px-2 py-0.5 rounded-full border text-[10px] font-bold ${clsMeta.cls}">${escapeHtml(clsMeta.label)}</span>
        </td>
        <td class="py-3 px-3 text-right font-bold text-slate-900">${fmtMoney(o.estimated_impact_mxn)}</td>
        <td class="py-3 px-3 text-center">
          <div class="font-semibold capitalize">${escapeHtml(o.risk_level)}</div>
          <div class="text-[10px] text-slate-500">Conf: ${escapeHtml(o.confidence_level)} (${Number(o.confidence_score)})</div>
        </td>
        <td class="py-3 px-3 max-w-xs text-[11px] text-slate-600">${escapeHtml(o.proposed_action)}</td>
        <td class="py-3 px-3 text-right">
          <button data-opp-id="${escapeHtml(o.id)}" class="btn-so-detail px-2.5 py-1.5 rounded-lg bg-blue-50 text-blue-700 font-bold text-[11px] hover:bg-blue-100">Evidencia</button>
        </td>
      </tr>
    `;
  }).join('');

  topBody.querySelectorAll('.btn-so-detail').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-opp-id');
      const found = top20.find((x) => x.opportunity.id === id)?.opportunity;
      if (found) openOpportunityModal(container, found);
    });
  });
}

function renderAllOpportunities(container, items) {
  const cntEl = container.querySelector('#so-all-count');
  if (cntEl) cntEl.textContent = String(items.length);
  const tbody = container.querySelector('#so-all-body');
  if (!tbody) return;
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="py-6 text-center text-slate-400">Sin oportunidades bajo estos filtros.</td></tr>';
    return;
  }
  tbody.innerHTML = items.map((o) => {
    const clsMeta = CLS_BADGES[o.classification] || CLS_BADGES.requiere_investigacion;
    return `
      <tr class="hover:bg-slate-50/80">
        <td class="py-2.5 px-3"><div class="font-bold text-slate-900">${escapeHtml(o.product_name)}</div><div class="text-[10px] font-mono text-slate-500">${escapeHtml(o.meli_item_id)} ${o.seller_sku ? `· ${escapeHtml(o.seller_sku)}` : ''}</div></td>
        <td class="py-2.5 px-3 font-medium text-indigo-800">${escapeHtml(SIGNAL_LABELS[o.opportunity_type] || o.opportunity_type)}</td>
        <td class="py-2.5 px-3"><span class="inline-flex px-2 py-0.5 rounded-full border text-[10px] font-bold ${clsMeta.cls}">${escapeHtml(clsMeta.label)}</span></td>
        <td class="py-2.5 px-3 max-w-sm">${escapeHtml(o.detected_problem)}</td>
        <td class="py-2.5 px-3 text-right font-bold">${fmtMoney(o.estimated_impact_mxn)}</td>
        <td class="py-2.5 px-3 text-center">${escapeHtml(o.confidence_level)} (${Number(o.confidence_score)})</td>
        <td class="py-2.5 px-3 text-right"><button data-opp-all-id="${escapeHtml(o.id)}" class="btn-so-all-detail px-2.5 py-1 rounded bg-slate-100 hover:bg-slate-200 font-bold text-[11px]">Ver</button></td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('.btn-so-all-detail').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-opp-all-id');
      const found = items.find((x) => x.id === id);
      if (found) openOpportunityModal(container, found);
    });
  });
}

function openOpportunityModal(container, o) {
  const ev = o.evidence || {};
  const html = `
    <div class="space-y-3.5 text-xs text-slate-700">
      <div class="p-3 rounded-xl bg-slate-50 border border-slate-200">
        <div class="font-bold text-sm text-slate-900">${escapeHtml(o.product_name)}</div>
        <div class="font-mono text-[11px] text-slate-500">${escapeHtml(o.meli_item_id)} · SKU: ${escapeHtml(o.seller_sku || 'N/D')} · Prioridad: ${Number(o.priority_score)}/100</div>
      </div>
      <div><strong>Problema detectado:</strong> ${escapeHtml(o.detected_problem)}</div>
      <div class="p-3 rounded-lg bg-amber-50 border border-amber-200 text-amber-900">
        <strong>Advertencia de Correlación vs Causalidad:</strong> ${escapeHtml(o.causality_note)}
      </div>
      <div><strong>Recomendación:</strong> ${escapeHtml(o.recommendation)}</div>
      <div><strong>Acción propuesta:</strong> ${escapeHtml(o.proposed_action)}</div>
      <div><strong>Impacto estimado:</strong> ${fmtMoney(o.estimated_impact_mxn)} — ${escapeHtml(o.estimated_impact_detail)}</div>
      <div><strong>Riesgo (${escapeHtml(o.risk_level)}):</strong> ${escapeHtml(o.risk_detail)}</div>
      <div>
        <strong class="block mb-1">Evidencia Real Registrada:</strong>
        <pre class="p-2.5 rounded-lg bg-slate-900 text-slate-100 text-[11px] overflow-x-auto">${escapeHtml(JSON.stringify(ev, null, 2))}</pre>
      </div>
      <div class="flex justify-end gap-2 pt-2 border-t border-slate-200">
        <button id="so-btn-dismiss" class="px-3 py-1.5 rounded-lg bg-slate-100 text-slate-700 font-bold">Descartar</button>
        <button id="so-btn-review" class="px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-bold">Marcar Revisada</button>
      </div>
    </div>
  `;
  openModal({ title: `Oportunidad · ${SIGNAL_LABELS[o.opportunity_type] || o.opportunity_type}`, content: html, size: 'lg' });

  const modalRoot = document.getElementById('modal-root');
  const setStatus = async (action_status) => {
    try {
      await api.patch(`/growth/opportunities/${o.id}/status`, { action_status });
      showToast('Estado actualizado correctamente.', 'success');
      closeModal();
      await refreshAll(container);
    } catch (err) {
      showToast(err.message || 'Error actualizando oportunidad', 'error');
    }
  };
  modalRoot?.querySelector('#so-btn-review')?.addEventListener('click', () => setStatus('reviewed'));
  modalRoot?.querySelector('#so-btn-dismiss')?.addEventListener('click', () => setStatus('dismissed'));
}

function bindEvents(container) {
  container.querySelector('#so-btn-apply')?.addEventListener('click', () => refreshAll(container));
  container.querySelector('#so-btn-scan')?.addEventListener('click', async () => {
    let target = container.querySelector('#so-filter-account')?.value;
    if (!target && soAccounts.length > 0) target = soAccounts[0].id;
    if (!target) {
      showToast('Conecta una cuenta de Mercado Libre primero.', 'warning');
      return;
    }
    try {
      showToast('Escaneando oportunidades con evidencia real...', 'info');
      const res = await api.post(`/growth/opportunities/accounts/${target}/scan`, {});
      showToast(`Escaneo listo: ${res.opportunities_detected} oportunidad(es) detectadas.`, 'success');
      await refreshAll(container);
    } catch (err) {
      showToast(err.message || 'Error escaneando oportunidades', 'error');
    }
  });
}
