/**
 * DASHBOARD EJECUTIVO DE MELI GROWTH AI (Centro de Control Comercial).
 * Complementa sin duplicar el dashboard operativo del ERP (#dashboard).
 * Muestra las 12 secciones, 12 indicadores diferenciando Confirmado vs Estimado vs N/D,
 * última sincronización verificada, filtros completos, comparación de periodos y exportación CSV.
 */

import { api } from '../api.js?v=fix20-20261128';
import { icons } from '../icons.js?v=fix20-20261128';
import { escapeHtml } from '../security.js?v=fix20-20261128';
import { state } from '../state.js?v=fix20-20261128';
import { showToast } from '../components/toast.js?v=fix20-20261128';

const NATURE_BADGES = {
  confirmed: { label: 'Confirmado', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  estimated: { label: 'Estimado', cls: 'bg-amber-50 text-amber-800 border-amber-200' },
  unavailable: { label: 'Sin datos reales', cls: 'bg-slate-100 text-slate-500 border-slate-200' },
};

let growthChartInstance = null;
let currentOverview = null;

function fmtIndicator(ind) {
  if (ind.value === null || ind.value === undefined) return 'N/D';
  const n = Number(ind.value);
  if (ind.unit === 'MXN') return `$${n.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  if (ind.unit === 'pct') return `${n.toFixed(2)}%`;
  if (ind.unit === 'ratio') return `${n.toFixed(2)}x`;
  return n.toLocaleString('es-MX');
}

export async function renderGrowthDashboard(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <!-- Encabezado Ejecutivo Growth -->
      <div class="flex flex-col lg:flex-row lg:items-center justify-between p-6 bg-gradient-to-r from-indigo-950 via-slate-900 to-violet-950 rounded-3xl text-white shadow-xl gap-4">
        <div>
          <div class="flex flex-wrap items-center gap-2 text-[#FFE600] text-xs font-bold uppercase tracking-wider mb-1">
            <span>MELI GROWTH AI · Centro de Control Ejecutivo</span>
            <span id="gd-last-sync-badge" class="px-2.5 py-0.5 rounded-full bg-white/10 text-white font-normal normal-case">
              Última sincronización: verificando...
            </span>
          </div>
          <h1 class="text-2xl font-black tracking-tight flex items-center gap-2">
            ${icons.growth_dashboard('w-6 h-6 text-[#FFE600]')} Rendimiento Comercial y Oportunidades
          </h1>
          <p class="text-xs text-slate-300 mt-1">
            Indicadores confirmados vs estimados, comparación de periodos y control de propuestas sin cifras inventadas.
          </p>
        </div>
        <div class="flex flex-wrap gap-2 text-xs">
          <button id="gd-btn-refresh" class="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-xl shadow-sm">
            Actualizar Datos
          </button>
          <button id="gd-btn-export" class="px-4 py-2 bg-white/10 hover:bg-white/20 text-white font-bold rounded-xl border border-white/20">
            Exportar CSV
          </button>
        </div>
      </div>

      <!-- Barra de Filtros -->
      <div class="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3 text-xs">
        <div>
          <label class="block font-semibold text-slate-600 mb-1">Periodo</label>
          <select id="gd-preset" class="w-full rounded-xl border border-slate-300 px-3 py-2">
            <option value="7d">Últimos 7 días</option>
            <option value="14d">Últimos 14 días</option>
            <option value="30d" selected>Últimos 30 días</option>
            <option value="90d">Últimos 90 días</option>
          </select>
        </div>
        <div>
          <label class="block font-semibold text-slate-600 mb-1">Fecha Desde</label>
          <input id="gd-date-from" type="date" class="w-full rounded-xl border border-slate-300 px-3 py-2" />
        </div>
        <div>
          <label class="block font-semibold text-slate-600 mb-1">Fecha Hasta</label>
          <input id="gd-date-to" type="date" class="w-full rounded-xl border border-slate-300 px-3 py-2" />
        </div>
        <div>
          <label class="block font-semibold text-slate-600 mb-1">Cuenta MeLi</label>
          <select id="gd-account" class="w-full rounded-xl border border-slate-300 px-3 py-2">
            <option value="">Todas las cuentas</option>
          </select>
        </div>
        <div>
          <label class="block font-semibold text-slate-600 mb-1">Categoría</label>
          <select id="gd-category" class="w-full rounded-xl border border-slate-300 px-3 py-2">
            <option value="">Todas</option>
          </select>
        </div>
        <div>
          <label class="block font-semibold text-slate-600 mb-1">SKU / Comparar</label>
          <div class="flex gap-2">
            <input id="gd-sku" type="text" placeholder="SKU..." class="w-full rounded-xl border border-slate-300 px-3 py-2" />
            <label class="flex items-center gap-1 text-[11px] font-semibold text-slate-600 shrink-0">
              <input id="gd-compare" type="checkbox" checked class="rounded" /> Comp.
            </label>
          </div>
        </div>
      </div>

      <!-- 12 Indicadores Clave -->
      <div id="gd-indicators-grid" class="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4"></div>

      <!-- Sección 1 y 2: Resumen de Crecimiento + Ventas y Rentabilidad (Chart.js) -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div class="lg:col-span-4 bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-3" id="gd-sec-growth-summary"></div>
        <div class="lg:col-span-8 bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-3">
          <div class="flex items-center justify-between">
            <h2 class="text-sm font-bold text-slate-900">2. Ventas y Rentabilidad Diaria (Datos Reales)</h2>
            <span id="gd-sales-summary-pill" class="text-xs text-slate-500"></span>
          </div>
          <div class="h-64"><canvas id="gd-sales-chart"></canvas></div>
        </div>
      </div>

      <!-- Secciones 3 a 12 -->
      <div id="gd-sections-grid" class="grid grid-cols-1 md:grid-cols-2 gap-5 text-xs"></div>
    </div>
  `;

  ['gd-preset', 'gd-date-from', 'gd-date-to', 'gd-account', 'gd-category', 'gd-compare'].forEach(id => {
    document.getElementById(id)?.addEventListener('change', loadDashboardData);
  });
  document.getElementById('gd-sku')?.addEventListener('change', loadDashboardData);
  document.getElementById('gd-btn-refresh')?.addEventListener('click', handleRefresh);
  document.getElementById('gd-btn-export')?.addEventListener('click', handleExportCsv);

  await loadDashboardData();
}

function buildFilterParams() {
  const qs = new URLSearchParams();
  const preset = document.getElementById('gd-preset')?.value || '30d';
  const df = document.getElementById('gd-date-from')?.value || '';
  const dt = document.getElementById('gd-date-to')?.value || '';
  const acct = document.getElementById('gd-account')?.value || '';
  const cat = document.getElementById('gd-category')?.value || '';
  const sku = document.getElementById('gd-sku')?.value.trim() || '';
  const cmp = Boolean(document.getElementById('gd-compare')?.checked);
  qs.set('preset', preset);
  qs.set('compare', String(cmp));
  if (df) qs.set('date_from', df);
  if (dt) qs.set('date_to', dt);
  if (acct) qs.set('meli_account_id', acct);
  if (cat) qs.set('category_id', cat);
  if (sku) qs.set('sku', sku);
  return qs;
}

async function loadDashboardData() {
  try {
    const qs = buildFilterParams();
    currentOverview = await api.get(`/growth/dashboard/executive?${qs.toString()}`);
    populateFilterDropdowns(currentOverview.filter_options || {});
    renderSyncBadge(currentOverview.last_sync_at);
    renderIndicators(currentOverview.indicators || []);
    renderGrowthSummaryAndChart(currentOverview.sections || {}, currentOverview.period || {});
    renderRemainingSections(currentOverview.sections || {});
  } catch (err) {
    showToast(`Error cargando Dashboard Growth: ${err.message}`, 'error');
  }
}

async function handleRefresh() {
  const btn = document.getElementById('gd-btn-refresh');
  if (btn) { btn.disabled = true; btn.textContent = 'Actualizando...'; }
  try {
    const res = await api.post('/growth/dashboard/refresh', {
      preset: document.getElementById('gd-preset')?.value || '30d',
      meli_account_id: document.getElementById('gd-account')?.value || null,
      sku: document.getElementById('gd-sku')?.value.trim() || null,
      category_id: document.getElementById('gd-category')?.value || null,
      compare: Boolean(document.getElementById('gd-compare')?.checked),
      rescan_opportunities: true,
    });
    currentOverview = res.dashboard;
    renderSyncBadge(currentOverview.last_sync_at);
    renderIndicators(currentOverview.indicators || []);
    renderGrowthSummaryAndChart(currentOverview.sections || {}, currentOverview.period || {});
    renderRemainingSections(currentOverview.sections || {});
    showToast(`Datos actualizados (${res.listings_refreshed} publicaciones reevaluadas).`, 'success');
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Actualizar Datos'; }
  }
}

async function handleExportCsv() {
  try {
    const qs = buildFilterParams();
    qs.set('format', 'csv');
    const resp = await fetch(`/api/v1/growth/dashboard/export?${qs.toString()}`, {
      headers: { Authorization: `Bearer ${state.token}` },
    });
    if (!resp.ok) throw new Error('Error exportando CSV');
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'meli_growth_ai_executive_report.csv';
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function populateFilterDropdowns(opts) {
  const acctSel = document.getElementById('gd-account');
  if (acctSel && opts.accounts && acctSel.options.length <= 1) {
    const prev = acctSel.value;
    acctSel.innerHTML = '<option value="">Todas las cuentas</option>' + opts.accounts.map(
      a => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.nickname)}</option>`
    ).join('');
    acctSel.value = prev;
  }
  const catSel = document.getElementById('gd-category');
  if (catSel && opts.categories && catSel.options.length <= 1) {
    const prev = catSel.value;
    catSel.innerHTML = '<option value="">Todas</option>' + opts.categories.map(
      c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`
    ).join('');
    catSel.value = prev;
  }
}

function renderSyncBadge(lastSyncAt) {
  const el = document.getElementById('gd-last-sync-badge');
  if (!el) return;
  el.textContent = lastSyncAt
    ? `Última sincronización: ${new Date(lastSyncAt).toLocaleString('es-MX')}`
    : 'Última sincronización: Sin sincronizar aún';
}

function renderIndicators(indicators) {
  const grid = document.getElementById('gd-indicators-grid');
  if (!grid) return;
  grid.innerHTML = indicators.map(ind => {
    const nat = NATURE_BADGES[ind.data_nature] || NATURE_BADGES.unavailable;
    const deltaHtml = ind.delta_pct !== null && ind.delta_pct !== undefined
      ? `<span class="text-[11px] font-bold ${ind.delta_pct >= 0 ? 'text-emerald-600' : 'text-rose-600'}">${ind.delta_pct >= 0 ? '+' : ''}${ind.delta_pct}% vs prev</span>`
      : '';
    return `
      <div class="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-1.5">
        <div class="flex items-center justify-between gap-1">
          <span class="text-xs font-semibold text-slate-600">${escapeHtml(ind.label)}</span>
          <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold border ${nat.cls}">${escapeHtml(nat.label)}</span>
        </div>
        <div class="text-xl font-black text-slate-900">${escapeHtml(fmtIndicator(ind))}</div>
        <div class="flex items-center justify-between gap-2 text-[11px] text-slate-400">
          <span class="truncate" title="${escapeHtml(ind.source_note)}">${escapeHtml(ind.source_note)}</span>
          ${deltaHtml}
        </div>
      </div>
    `;
  }).join('');
}

function renderGrowthSummaryAndChart(sections, period) {
  const sumBox = document.getElementById('gd-sec-growth-summary');
  const gs = sections.growth_summary || {};
  if (sumBox) {
    sumBox.innerHTML = `
      <h2 class="text-sm font-bold text-slate-900">1. Resumen de Crecimiento</h2>
      <div class="text-xs text-slate-500">Ventana: ${escapeHtml(period.date_from || '')} a ${escapeHtml(period.date_to || '')}</div>
      <div class="grid grid-cols-2 gap-3 text-xs pt-2">
        <div class="bg-slate-50 rounded-xl p-3"><div class="text-slate-500">Cuentas Activas</div><div class="text-lg font-bold">${gs.active_accounts ?? 0}</div></div>
        <div class="bg-slate-50 rounded-xl p-3"><div class="text-slate-500">Publicaciones</div><div class="text-lg font-bold">${gs.listings_tracked ?? 0}</div></div>
        <div class="bg-amber-50 rounded-xl p-3"><div class="text-amber-800">Oport. Altas</div><div class="text-lg font-bold text-amber-900">${gs.opportunities_high ?? 0}</div></div>
        <div class="bg-blue-50 rounded-xl p-3"><div class="text-blue-800">Por Autorizar</div><div class="text-lg font-bold text-blue-900">${gs.pending_authorizations ?? 0}</div></div>
      </div>
      <p class="text-[11px] text-slate-500 pt-1">${escapeHtml(gs.data_availability_note || '')}</p>
    `;
  }

  const sp = sections.sales_and_profitability || {};
  const pill = document.getElementById('gd-sales-summary-pill');
  if (pill) pill.textContent = `${sp.orders_count ?? 0} órdenes · ${sp.units_sold ?? 0} u.`;

  const canvas = document.getElementById('gd-sales-chart');
  if (canvas && typeof window.Chart === 'function') {
    if (growthChartInstance) growthChartInstance.destroy();
    const series = sp.daily_series || [];
    growthChartInstance = new window.Chart(canvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels: series.map(d => d.date),
        datasets: [
          { label: 'Ventas Confirmadas (MXN)', data: series.map(d => d.revenue), backgroundColor: '#3483FA' },
          { label: 'Utilidad Neta (MXN)', data: series.map(d => d.profit), backgroundColor: '#00A650' },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  }
}

function renderCard(title, routeHash, bodyHtml) {
  return `
    <div class="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-2.5">
      <div class="flex items-center justify-between border-b border-slate-100 pb-2">
        <h3 class="font-bold text-slate-900">${escapeHtml(title)}</h3>
        <a href="#${escapeHtml(routeHash)}" class="text-[11px] font-semibold text-indigo-600 hover:underline">Abrir módulo &rarr;</a>
      </div>
      ${bodyHtml}
    </div>
  `;
}

function renderRemainingSections(s) {
  const grid = document.getElementById('gd-sections-grid');
  if (!grid) return;

  const listItems = (arr, fn, emptyMsg = 'Sin registros en este rango.') =>
    arr && arr.length ? `<ul class="space-y-1.5">${arr.slice(0, 5).map(fn).join('')}</ul>` : `<div class="text-slate-400">${emptyMsg}</div>`;

  grid.innerHTML = [
    renderCard('3. Productos Ganadores', 'pricing_engine', listItems(s.winning_products, w =>
      `<li class="flex justify-between"><span>${escapeHtml(w.title || w.sku || w.meli_item_id)}</span><strong class="text-emerald-700">${w.margin_pct}% margen</strong></li>`)),
    renderCard('4. Productos con Problemas', 'pricing_engine', listItems(s.problem_products, p =>
      `<li class="flex justify-between"><span>${escapeHtml(p.title || p.sku || p.meli_item_id)}</span><strong class="text-rose-700">${escapeHtml(p.issue)}</strong></li>`)),
    renderCard('5. Inteligencia Competitiva', 'competitive',
      `<div class="text-slate-600 mb-1">Analizados: <strong>${s.competitive_intelligence?.analyzed_count ?? 0}</strong> · Score promedio: <strong>${s.competitive_intelligence?.avg_opportunity_score ?? 'N/D'}</strong></div>` +
      listItems(s.competitive_intelligence?.items, c => `<li class="flex justify-between"><span>${escapeHtml(c.meli_item_id)}</span><span>Score ${c.opportunity_score}/100</span></li>`)),
    renderCard('6. Publicaciones por Optimizar', 'optimizer', listItems(s.listings_to_optimize, l =>
      `<li class="flex justify-between"><span>${escapeHtml(l.meli_item_id)}</span><strong class="text-amber-700">${l.quality_score}/100</strong></li>`)),
    renderCard('7. Recomendaciones de Precios', 'pricing_engine', listItems(s.pricing_recommendations, pr =>
      `<li class="flex justify-between"><span>${escapeHtml(pr.meli_item_id)}</span><span>$${pr.current_price} &rarr; $${pr.recommended_price ?? 'N/D'}</span></li>`)),
    renderCard('8. Rendimiento Publicitario', 'ads_analytics',
      `<div class="text-slate-600 mb-1">Gasto: <strong>$${s.advertising_performance?.ad_spend_mxn ?? 0}</strong> · Atribuido: <strong>${s.advertising_performance?.attributed_revenue_mxn ?? 'N/D'}</strong> · ROAS: <strong>${s.advertising_performance?.roas ?? 'N/D'}</strong> · ACOS: <strong>${s.advertising_performance?.acos_pct ?? 'N/D'}%</strong></div>` +
      listItems(s.advertising_performance?.campaigns, c => `<li class="flex justify-between"><span>${escapeHtml(c.campaign_name || String(c.campaign_id))}</span><span>${escapeHtml(c.performance_status)}</span></li>`)),
    renderCard('9. Oportunidades Detectadas', 'opportunities', listItems(s.detected_opportunities, o =>
      `<li class="flex justify-between"><span>${escapeHtml(o.meli_item_id)} (${escapeHtml(o.opportunity_type)})</span><strong class="text-indigo-700">${escapeHtml(o.classification)}</strong></li>`)),
    renderCard('10. Recomendaciones Agente IA', 'ai_agent', listItems(s.ai_agent_recommendations, r =>
      `<li class="flex justify-between"><span>#${r.priority_rank} ${escapeHtml(r.title)}</span><span>${escapeHtml(r.status)}</span></li>`)),
    renderCard('11. Acciones Pendientes de Autorización', 'approval_center', listItems(s.pending_authorizations, a =>
      `<li class="flex justify-between"><span>${escapeHtml(a.title)}</span><strong class="text-amber-700">${escapeHtml(a.risk_level)}</strong></li>`)),
    renderCard('12. Historial de Resultados', 'approval_center', listItems(s.results_history, h =>
      `<li class="flex justify-between"><span>${escapeHtml(h.action_type)} (${escapeHtml(h.operation_kind)})</span><strong class="text-emerald-700">${escapeHtml(h.status)}</strong></li>`)),
  ].join('');
}
