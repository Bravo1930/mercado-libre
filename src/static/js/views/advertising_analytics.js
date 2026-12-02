/**
 * Vista de ADVERTISING ANALYTICS (MELI GROWTH AI) — Product Ads & Centro de Recomendaciones.
 * Diferencia ventas atribuidas de totales, calcula ROAS/ACOS, compara periodos y exige aprobación humana.
 */

import { api } from '../api.js?v=fix21-20261201';
import { icons } from '../icons.js?v=fix21-20261201';
import { escapeHtml } from '../security.js?v=fix21-20261201';
import { showToast } from '../components/toast.js?v=fix21-20261201';

const REC_STATUS_BADGES = {
  pending_approval: { label: 'Pendiente Aprobación', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  approved: { label: 'Aprobada', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  approved_modified: { label: 'Aprobada (Ajustada)', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
  rejected: { label: 'Rechazada', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
};

let adsAccounts = [];
let adsCampaigns = [];
let adsProducts = [];
let adsRecs = [];

function fmtMoney(v) {
  if (v === null || v === undefined || v === '') return '<span class="text-slate-400">N/D</span>';
  const n = Number(v);
  return Number.isNaN(n) ? '<span class="text-slate-400">N/D</span>' : `$${n.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtNum(v, suffix = '') {
  if (v === null || v === undefined || v === '') return 'N/D';
  const n = Number(v);
  return Number.isNaN(n) ? 'N/D' : `${n.toFixed(2)}${suffix}`;
}

export async function renderAdvertisingAnalytics(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h1 class="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            ${icons.ads_analytics('w-6 h-6 text-violet-600')} Advertising Analytics · Product Ads MLM
          </h1>
          <p class="text-sm text-slate-500 mt-1">
            ROAS, ACOS, CPC, ventas atribuidas vs totales, comparación de periodos, simulador de inversión y centro de aprobación humana.
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <select id="ads-account-select" class="input-field text-xs w-52">
            <option value="">Todas las cuentas</option>
          </select>
          <button id="ads-btn-analyze" class="btn-primary text-xs font-bold px-4 py-2 flex items-center gap-1.5 shadow-sm">
            ${icons.refresh('w-4 h-4')} Analizar Product Ads (Solo Lectura)
          </button>
        </div>
      </div>

      <div class="p-3.5 rounded-xl bg-violet-50 border border-violet-200 text-xs text-violet-900 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <strong>Reglas estrictas de inversión:</strong> Las ventas atribuidas a Product Ads se separan de las ventas totales de la cuenta. Nunca se modifican presupuestos, ni se crean campañas automáticamente ni se exceden tus límites configurados.
        </div>
        <span class="shrink-0 px-2.5 py-1 rounded-full bg-white border border-violet-200 font-bold text-[11px] text-violet-800">Permisos verificados API</span>
      </div>

      <div id="ads-permission-banner" class="hidden p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900"></div>

      <!-- KPIs Consolidados -->
      <div id="ads-kpi-grid" class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3"></div>

      <!-- Simulador de Inversión & Límites de Seguridad -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="card p-4 space-y-3">
          <h3 class="text-sm font-bold text-slate-900">Límites de Inversión (Guardrails)</h3>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div><label class="block text-[10px] text-slate-500">Tope Diario $</label><input id="ads-g-daily" type="number" step="50" value="3000" class="input-field text-xs" /></div>
            <div><label class="block text-[10px] text-slate-500">Tope Mensual $</label><input id="ads-g-monthly" type="number" step="500" value="90000" class="input-field text-xs" /></div>
            <div><label class="block text-[10px] text-slate-500">Tope Campaña $</label><input id="ads-g-camp" type="number" step="50" value="1500" class="input-field text-xs" /></div>
            <div><label class="block text-[10px] text-slate-500">ACOS Máx %</label><input id="ads-g-acos" type="number" step="1" value="25" class="input-field text-xs" /></div>
            <div><label class="block text-[10px] text-slate-500">ROAS Mín x</label><input id="ads-g-roas" type="number" step="0.5" value="4" class="input-field text-xs" /></div>
            <div class="flex items-end"><button id="ads-btn-save-guard" class="w-full py-2 rounded-lg bg-slate-800 text-white text-xs font-bold">Guardar Límites</button></div>
          </div>
        </div>

        <div class="card p-4 space-y-3">
          <h3 class="text-sm font-bold text-slate-900">Simulador de Inversión Publicitaria</h3>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div><label class="block text-[10px] text-slate-500">Presupuesto Diario $</label><input id="ads-sim-daily" type="number" step="50" value="500" class="input-field text-xs font-bold" /></div>
            <div><label class="block text-[10px] text-slate-500">Días</label><input id="ads-sim-days" type="number" min="1" max="90" value="30" class="input-field text-xs" /></div>
            <div class="flex items-end"><button id="ads-btn-sim" class="w-full py-2 rounded-lg bg-violet-600 text-white text-xs font-bold">Simular</button></div>
          </div>
          <div id="ads-sim-result" class="p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-[11px] text-slate-600">
            Ejecuta una simulación basada en ROAS/CPC reales observados.
          </div>
        </div>
      </div>

      <!-- Centro de Recomendaciones Publicitarias con Aprobación Humana -->
      <div class="card overflow-hidden">
        <div class="p-4 border-b border-slate-200 bg-slate-50 flex items-center justify-between">
          <h2 class="text-sm font-extrabold text-slate-900 uppercase tracking-wider">Centro de Recomendaciones Publicitarias (Aprobación Humana)</h2>
          <span class="text-[11px] text-slate-500">Sin cambios automáticos en Mercado Ads</span>
        </div>
        <div id="ads-recs-list" class="divide-y divide-slate-100 text-xs"></div>
      </div>

      <!-- Campañas Product Ads -->
      <div class="card overflow-hidden">
        <div class="p-4 border-b border-slate-200"><h2 class="text-sm font-bold text-slate-900">Campañas Product Ads & Comparación de Periodos</h2></div>
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="bg-slate-50 border-b border-slate-200 text-[11px] font-bold uppercase text-slate-500">
                <th class="py-3 px-4">Campaña</th>
                <th class="py-3 px-3 text-right">Inversión</th>
                <th class="py-3 px-3 text-right">Ingresos Atribuidos / Totales</th>
                <th class="py-3 px-3 text-right">ROAS / ACOS</th>
                <th class="py-3 px-3 text-right">Impr / Clics / CPC</th>
                <th class="py-3 px-3 text-right">Rentabilidad Est.</th>
                <th class="py-3 px-3">Estado & Periodo Ant.</th>
              </tr>
            </thead>
            <tbody id="ads-camp-tbody" class="divide-y divide-slate-100 text-xs"></tbody>
          </table>
        </div>
      </div>

      <!-- Productos Anunciados -->
      <div class="card overflow-hidden">
        <div class="p-4 border-b border-slate-200"><h2 class="text-sm font-bold text-slate-900">Rendimiento por Producto Anunciado</h2></div>
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="bg-slate-50 border-b border-slate-200 text-[11px] font-bold uppercase text-slate-500">
                <th class="py-2.5 px-4">Publicación</th>
                <th class="py-2.5 px-3 text-right">Inversión</th>
                <th class="py-2.5 px-3 text-right">Atribuidos ($ / u.)</th>
                <th class="py-2.5 px-3 text-right">ROAS / ACOS</th>
                <th class="py-2.5 px-3 text-right">ACOS Break-Even</th>
                <th class="py-2.5 px-3">Eficiencia</th>
              </tr>
            </thead>
            <tbody id="ads-prod-tbody" class="divide-y divide-slate-100 text-xs"></tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  await loadAccounts(container);
  await loadData(container);
  bindEvents(container);
}

async function loadAccounts(container) {
  try {
    adsAccounts = await api.get('/growth/competitive/accounts');
    const sel = container.querySelector('#ads-account-select');
    if (sel && Array.isArray(adsAccounts)) {
      adsAccounts.forEach((a) => {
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

async function loadData(container) {
  const acct = container.querySelector('#ads-account-select')?.value || '';
  const params = acct ? { account_id: acct } : {};
  try {
    const [camps, prods, recs] = await Promise.all([
      api.get('/growth/ads/campaigns', params),
      api.get('/growth/ads/products', params),
      api.get('/growth/ads/recommendations', params),
    ]);
    adsCampaigns = camps;
    adsProducts = prods;
    adsRecs = recs;
    if (acct) {
      const g = await api.get(`/growth/ads/accounts/${acct}/guardrails`);
      container.querySelector('#ads-g-daily').value = Number(g.max_daily_budget_mxn);
      container.querySelector('#ads-g-monthly').value = Number(g.max_monthly_budget_mxn);
      container.querySelector('#ads-g-camp').value = Number(g.max_campaign_budget_mxn);
      container.querySelector('#ads-g-acos').value = Number(g.max_target_acos_pct);
      container.querySelector('#ads-g-roas').value = Number(g.min_acceptable_roas);
    }
    renderKpis(container);
    renderRecommendations(container);
    renderCampaigns(container);
    renderProducts(container);
  } catch (err) {
    showToast(err.message || 'Error al cargar datos de Product Ads', 'error');
  }
}

function renderKpis(container) {
  const el = container.querySelector('#ads-kpi-grid');
  if (!el) return;
  const spend = adsCampaigns.reduce((acc, c) => acc + Number(c.ad_spend || 0), 0);
  const attrRev = adsCampaigns.reduce((acc, c) => acc + Number(c.attributed_revenue || 0), 0);
  const attrUnits = adsCampaigns.reduce((acc, c) => acc + Number(c.attributed_units || 0), 0);
  const roas = spend > 0 && attrRev > 0 ? (attrRev / spend) : null;
  const acos = attrRev > 0 ? ((spend / attrRev) * 100) : null;
  const acctTotal = adsCampaigns.length && adsCampaigns[0].total_account_revenue_period !== null ? Number(adsCampaigns[0].total_account_revenue_period) : null;

  el.innerHTML = `
    <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-slate-400">Inversión Ads</span><span class="block text-xl font-extrabold text-slate-900 mt-1">${fmtMoney(spend)}</span></div>
    <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-emerald-700">Ingresos Atribuidos</span><span class="block text-xl font-extrabold text-emerald-700 mt-1">${fmtMoney(attrRev)}</span></div>
    <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-slate-400">Ventas Totales Cuenta</span><span class="block text-xl font-extrabold text-slate-700 mt-1">${fmtMoney(acctTotal)}</span></div>
    <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-indigo-700">ROAS Global</span><span class="block text-xl font-extrabold text-indigo-700 mt-1">${roas !== null ? `${roas.toFixed(2)}x` : 'N/D'}</span></div>
    <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-blue-700">ACOS Global</span><span class="block text-xl font-extrabold text-blue-700 mt-1">${acos !== null ? `${acos.toFixed(2)}%` : 'N/D'}</span></div>
    <div class="card p-3.5"><span class="block text-[10px] font-bold uppercase text-slate-400">Unid. Atribuidas</span><span class="block text-xl font-extrabold text-slate-900 mt-1">${attrUnits}</span></div>
  `;
}

function renderRecommendations(container) {
  const el = container.querySelector('#ads-recs-list');
  if (!el) return;
  if (!adsRecs.length) {
    el.innerHTML = '<div class="p-6 text-center text-slate-400">Sin recomendaciones publicitarias generadas.</div>';
    return;
  }
  el.innerHTML = adsRecs.map((r) => {
    const st = REC_STATUS_BADGES[r.approval_status] || REC_STATUS_BADGES.pending_approval;
    return `
      <div class="p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        <div class="space-y-1 max-w-2xl">
          <div class="flex items-center gap-2 flex-wrap">
            <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold ${st.cls}">${escapeHtml(st.label)}</span>
            <span class="font-bold text-slate-900">${escapeHtml(r.title)}</span>
          </div>
          <p class="text-slate-600">${escapeHtml(r.rationale)}</p>
          <div class="text-[11px] text-slate-500">
            ${r.recommended_budget !== null ? `Presupuesto actual: ${fmtMoney(r.current_budget)} → Propuesto: <strong>${fmtMoney(r.recommended_budget)}</strong> · ` : ''}
            ${escapeHtml(r.limit_check_detail)}
          </div>
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0">
          ${r.recommended_budget !== null ? `<input data-rec-budget="${escapeHtml(r.id)}" type="number" step="10" value="${Number(r.human_approved_budget || r.recommended_budget)}" class="input-field text-xs w-28" />` : ''}
          <button data-rec-act="approve" data-rec-id="${escapeHtml(r.id)}" class="btn-ads-rec px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-bold text-[11px]">Aprobar</button>
          ${r.recommended_budget !== null ? `<button data-rec-act="modify_and_approve" data-rec-id="${escapeHtml(r.id)}" class="btn-ads-rec px-3 py-1.5 rounded-lg bg-blue-600 text-white font-bold text-[11px]">Ajustar y Aprobar</button>` : ''}
          <button data-rec-act="reject" data-rec-id="${escapeHtml(r.id)}" class="btn-ads-rec px-3 py-1.5 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 font-bold text-[11px]">Rechazar</button>
        </div>
      </div>
    `;
  }).join('');

  el.querySelectorAll('.btn-ads-rec').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.getAttribute('data-rec-id');
      const action = btn.getAttribute('data-rec-act');
      const body = { action };
      if (action === 'modify_and_approve') {
        const inp = el.querySelector(`input[data-rec-budget="${id}"]`);
        body.approved_budget = Number(inp?.value || 0);
      }
      try {
        await api.post(`/growth/ads/recommendations/${id}/decision`, body);
        showToast('Decisión registrada en el centro de aprobaciones.', 'success');
        await loadData(container);
      } catch (err) {
        showToast(err.message || 'Acción rechazada por límites de inversión', 'error');
      }
    });
  });
}

function renderCampaigns(container) {
  const tbody = container.querySelector('#ads-camp-tbody');
  if (!tbody) return;
  if (!adsCampaigns.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="py-8 text-center text-slate-400">Sin campañas analizadas.</td></tr>';
    return;
  }
  tbody.innerHTML = adsCampaigns.map((c) => {
    const comp = c.period_comparison || {};
    return `
      <tr class="hover:bg-slate-50/80">
        <td class="py-3 px-4"><div class="font-bold text-slate-900">${escapeHtml(c.campaign_name || `Campaña ${c.campaign_id}`)}</div><div class="text-[10px] font-mono text-slate-500">ID ${escapeHtml(c.campaign_id)} · ${escapeHtml(c.status)} · Presup: ${fmtMoney(c.budget)}</div></td>
        <td class="py-3 px-3 text-right font-bold">${fmtMoney(c.ad_spend)}</td>
        <td class="py-3 px-3 text-right">
          <div class="font-bold text-emerald-700">${fmtMoney(c.attributed_revenue)} (${c.attributed_units !== null ? `${c.attributed_units} u.` : 'u. N/D'})</div>
          <div class="text-[10px] text-slate-500">${c.attributed_share_of_total_pct !== null ? `${fmtNum(c.attributed_share_of_total_pct, '%')} del total` : 'Total cuenta N/D'}</div>
        </td>
        <td class="py-3 px-3 text-right"><div>ROAS: <strong>${fmtNum(c.roas, 'x')}</strong></div><div class="text-[10px] text-slate-500">ACOS: ${fmtNum(c.acos_pct, '%')}</div></td>
        <td class="py-3 px-3 text-right text-[11px]"><div>Impr: ${c.impressions ?? 'N/D'} · Clics: ${c.clicks ?? 'N/D'}</div><div class="text-[10px] text-slate-500">CPC: ${fmtMoney(c.cpc)}</div></td>
        <td class="py-3 px-3 text-right font-bold ${Number(c.estimated_net_profit_after_ads_mxn || 0) >= 0 ? 'text-emerald-700' : 'text-rose-700'}">${fmtMoney(c.estimated_net_profit_after_ads_mxn)}</td>
        <td class="py-3 px-3 text-[11px]"><div class="font-bold">${escapeHtml(c.performance_status)}</div><div class="text-[10px] text-slate-500">${comp.available ? `Δ ROAS: ${comp.roas_delta ?? 'N/D'}` : 'Sin periodo ant.'}</div></td>
      </tr>
    `;
  }).join('');
}

function renderProducts(container) {
  const tbody = container.querySelector('#ads-prod-tbody');
  if (!tbody) return;
  if (!adsProducts.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="py-6 text-center text-slate-400">Sin detalle por producto anunciado.</td></tr>';
    return;
  }
  tbody.innerHTML = adsProducts.map((p) => `
    <tr class="hover:bg-slate-50/80">
      <td class="py-2.5 px-4"><div class="font-bold text-slate-900">${escapeHtml(p.title || p.meli_item_id)}</div><div class="text-[10px] font-mono text-slate-500">${escapeHtml(p.meli_item_id)}</div></td>
      <td class="py-2.5 px-3 text-right font-semibold">${fmtMoney(p.ad_spend)}</td>
      <td class="py-2.5 px-3 text-right font-bold text-emerald-700">${fmtMoney(p.attributed_revenue)} (${p.attributed_units ?? 'N/D'})</td>
      <td class="py-2.5 px-3 text-right">${fmtNum(p.roas, 'x')} / ${fmtNum(p.acos_pct, '%')}</td>
      <td class="py-2.5 px-3 text-right">${fmtNum(p.break_even_acos_pct, '%')}</td>
      <td class="py-2.5 px-3 font-bold">${escapeHtml(p.efficiency_tag)}</td>
    </tr>
  `).join('');
}

function bindEvents(container) {
  container.querySelector('#ads-account-select')?.addEventListener('change', () => loadData(container));
  const getTargetAcct = () => container.querySelector('#ads-account-select')?.value || (adsAccounts[0]?.id || '');

  container.querySelector('#ads-btn-analyze')?.addEventListener('click', async () => {
    const acct = getTargetAcct();
    if (!acct) return showToast('Conecta una cuenta MeLi primero.', 'warning');
    try {
      const res = await api.post(`/growth/ads/accounts/${acct}/analyze`, { days: 30 });
      const banner = container.querySelector('#ads-permission-banner');
      if (!res.permission_available && banner) {
        banner.classList.remove('hidden');
        banner.textContent = `Product Ads no disponible/autorizado para esta cuenta: ${res.reason}`;
      } else if (banner) {
        banner.classList.add('hidden');
      }
      showToast(`Análisis completado (${res.campaigns_analyzed} campañas, ${res.recommendations_generated} recomendaciones).`, 'success');
      await loadData(container);
    } catch (err) {
      showToast(err.message || 'Error consultando Product Ads', 'error');
    }
  });

  container.querySelector('#ads-btn-save-guard')?.addEventListener('click', async () => {
    const acct = getTargetAcct();
    if (!acct) return showToast('Selecciona una cuenta primero.', 'warning');
    try {
      await api.put(`/growth/ads/accounts/${acct}/guardrails`, {
        max_daily_budget_mxn: Number(container.querySelector('#ads-g-daily')?.value || 3000),
        max_monthly_budget_mxn: Number(container.querySelector('#ads-g-monthly')?.value || 90000),
        max_campaign_budget_mxn: Number(container.querySelector('#ads-g-camp')?.value || 1500),
        max_target_acos_pct: Number(container.querySelector('#ads-g-acos')?.value || 25),
        min_acceptable_roas: Number(container.querySelector('#ads-g-roas')?.value || 4),
      });
      showToast('Límites de inversión guardados.', 'success');
    } catch (err) {
      showToast(err.message || 'Error guardando límites', 'error');
    }
  });

  container.querySelector('#ads-btn-sim')?.addEventListener('click', async () => {
    const acct = getTargetAcct();
    if (!acct) return showToast('Selecciona una cuenta primero.', 'warning');
    try {
      const sim = await api.post(`/growth/ads/accounts/${acct}/simulate`, {
        daily_budget_mxn: Number(container.querySelector('#ads-sim-daily')?.value || 500),
        days: Number(container.querySelector('#ads-sim-days')?.value || 30),
      });
      const resEl = container.querySelector('#ads-sim-result');
      if (resEl) {
        resEl.innerHTML = `Inversión proyectada: <strong>${fmtMoney(sim.projected_spend_mxn)}</strong> · Ventas atrib. est.: <strong>${fmtMoney(sim.estimated_attributed_revenue_mxn)}</strong> · Clics est.: <strong>${sim.estimated_clicks ?? 'N/D'}</strong> · Utilidad neta post-Ads: <strong>${fmtMoney(sim.estimated_net_profit_after_ads_mxn)}</strong><br/>${sim.within_limits ? '<span class="text-emerald-700 font-bold">Dentro de límites configurados.</span>' : `<span class="text-rose-700 font-bold">${escapeHtml(sim.limit_violations.join('; '))}</span>`}`;
      }
    } catch (err) {
      showToast(err.message || 'Error simulando inversión', 'error');
    }
  });
}
