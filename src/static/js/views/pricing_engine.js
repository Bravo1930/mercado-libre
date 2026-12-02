/**
 * Vista de PRICING ENGINE (MELI GROWTH AI) — Precios Rentables, Controles y Autorización Explícita.
 * Simulador de escenarios, reglas por SKU, preparación, autorización humana y envío controlado a MeLi.
 */

import { api } from '../api.js?v=fix21-20261201';
import { icons } from '../icons.js?v=fix21-20261201';
import { escapeHtml } from '../security.js?v=fix21-20261201';
import { showToast } from '../components/toast.js?v=fix21-20261201';
import { openModal, closeModal } from '../components/modal.js?v=fix21-20261201';

const STATUS_BADGES = {
  recommended: { label: 'Recomendado', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
  pending_authorization: { label: 'Pendiente Autorización', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  authorized: { label: 'Autorizado (Listo Enviar)', cls: 'bg-indigo-100 text-indigo-800 border-indigo-200' },
  applied: { label: 'Aplicado en MeLi', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  blocked_loss_risk: { label: 'Bloqueado (Pérdida/Margen)', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
  skipped_cooldown: { label: 'Omitido (Cooldown/Ruido)', cls: 'bg-slate-100 text-slate-700 border-slate-200' },
  rejected: { label: 'Rechazado', cls: 'bg-rose-50 text-rose-700 border-rose-200' },
  execution_failed: { label: 'Error al Enviar', cls: 'bg-rose-100 text-rose-900 border-rose-300' },
};

let peAccounts = [];
let peProposals = [];

function fmtMoney(v) {
  if (v === null || v === undefined || v === '') return '<span class="text-slate-400">N/D</span>';
  const n = Number(v);
  if (Number.isNaN(n)) return '<span class="text-slate-400">N/D</span>';
  return `$${n.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtPct(v) {
  if (v === null || v === undefined || v === '') return 'N/D';
  const n = Number(v);
  return Number.isNaN(n) ? 'N/D' : `${n.toFixed(2)}%`;
}

export async function renderPricingEngine(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <!-- Encabezado -->
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h1 class="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            ${icons.pricing_engine('w-6 h-6 text-emerald-600')} Pricing Engine · Rentabilidad & Controles
          </h1>
          <p class="text-sm text-slate-500 mt-1">
            Cálculos deterministas de costo total, utilidad neta, precios mínimo/objetivo, simulador de escenarios y autorización humana antes de enviar a Mercado Libre.
          </p>
        </div>
        <button id="pe-btn-evaluate" class="btn-primary text-xs font-bold px-4 py-2 flex items-center gap-1.5 shadow-sm">
          ${icons.refresh('w-4 h-4')} Evaluar Precios (Sin Enviar a MeLi)
        </button>
      </div>

      <!-- Aviso de Autorización -->
      <div class="p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-900 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <strong>Flujo seguro de autorización:</strong> El motor recomienda y prepara cambios validando margen mínimo, variación máxima, límite de descuento y cooldown. Solo un usuario autorizado puede aprobar y confirmar el envío a Mercado Libre.
        </div>
        <span class="shrink-0 px-2.5 py-1 rounded-full bg-white border border-emerald-200 font-bold text-[11px] text-emerald-800">Sin envío automático</span>
      </div>

      <!-- Filtros -->
      <div class="card p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
        <div>
          <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Cuenta MeLi</label>
          <select id="pe-filter-account" class="input-field text-xs">
            <option value="">Todas las cuentas</option>
          </select>
        </div>
        <div>
          <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Estado</label>
          <select id="pe-filter-status" class="input-field text-xs">
            <option value="">Todos</option>
            <option value="recommended">Recomendado</option>
            <option value="pending_authorization">Pendiente Autorización</option>
            <option value="authorized">Autorizado</option>
            <option value="blocked_loss_risk">Bloqueado (Pérdida/Margen)</option>
            <option value="skipped_cooldown">Omitido (Cooldown)</option>
            <option value="applied">Aplicado en MeLi</option>
          </select>
        </div>
        <div>
          <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Buscar SKU / MLM</label>
          <input id="pe-filter-search" type="text" placeholder="Ej. MLM o SKU" class="input-field text-xs" />
        </div>
        <div class="flex flex-col gap-1.5 text-xs text-slate-700 font-medium">
          <label class="inline-flex items-center gap-1.5 cursor-pointer">
            <input id="pe-filter-low-margin" type="checkbox" class="rounded border-slate-300" /> Margen insuficiente
          </label>
          <label class="inline-flex items-center gap-1.5 cursor-pointer">
            <input id="pe-filter-uncomp" type="checkbox" class="rounded border-slate-300" /> No competitivo
          </label>
        </div>
        <div class="flex justify-end">
          <button id="pe-btn-apply" class="px-4 py-2 text-xs font-bold text-white bg-slate-800 hover:bg-slate-900 rounded-lg">Filtrar</button>
        </div>
      </div>

      <!-- Tabla de Propuestas -->
      <div class="card overflow-hidden">
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="bg-slate-50 border-b border-slate-200 text-[11px] font-bold uppercase text-slate-500">
                <th class="py-3 px-4">Publicación / Rotación</th>
                <th class="py-3 px-3 text-right">Precio Actual</th>
                <th class="py-3 px-3 text-right">Costo Total</th>
                <th class="py-3 px-3 text-right">Utilidad / Margen</th>
                <th class="py-3 px-3 text-right">Piso / Objetivo</th>
                <th class="py-3 px-3 text-right">Propuesta</th>
                <th class="py-3 px-3">Estado & Controles</th>
                <th class="py-3 px-4 text-right">Acciones</th>
              </tr>
            </thead>
            <tbody id="pe-tbody" class="divide-y divide-slate-100 text-xs">
              <tr><td colspan="8" class="py-8 text-center text-slate-400">Cargando propuestas...</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  await loadAccounts(container);
  await loadProposals(container);
  bindEvents(container);
}

async function loadAccounts(container) {
  try {
    peAccounts = await api.get('/growth/competitive/accounts');
    const sel = container.querySelector('#pe-filter-account');
    if (sel && Array.isArray(peAccounts)) {
      peAccounts.forEach((a) => {
        const opt = document.createElement('option');
        opt.value = a.id;
        opt.textContent = `${a.nickname} (${a.site_id})`;
        sel.appendChild(opt);
      });
    }
  } catch (err) {
    console.warn('No se pudieron cargar cuentas MeLi:', err);
  }
}

async function loadProposals(container) {
  const params = {};
  const acct = container.querySelector('#pe-filter-account')?.value;
  const st = container.querySelector('#pe-filter-status')?.value;
  const search = container.querySelector('#pe-filter-search')?.value?.trim();
  if (acct) params.account_id = acct;
  if (st) params.approval_status = st;
  if (search) params.search = search;
  if (container.querySelector('#pe-filter-low-margin')?.checked) params.insufficient_margin = true;
  if (container.querySelector('#pe-filter-uncomp')?.checked) params.is_uncompetitive = true;

  try {
    peProposals = await api.get('/growth/pricing/proposals', params);
    renderTable(container);
  } catch (err) {
    showToast(err.message || 'Error al cargar propuestas de precios', 'error');
  }
}

function renderTable(container) {
  const tbody = container.querySelector('#pe-tbody');
  if (!tbody) return;
  if (!peProposals.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="py-10 text-center text-slate-400">Sin evaluaciones registradas. Presiona <strong>Evaluar Precios</strong>.</td></tr>';
    return;
  }

  tbody.innerHTML = peProposals.map((p) => {
    const stMeta = STATUS_BADGES[p.approval_status] || STATUS_BADGES.recommended;
    const displayTarget = p.prepared_price || p.recommended_price;

    return `
      <tr class="hover:bg-slate-50/80 transition-smooth">
        <td class="py-3 px-4 max-w-xs">
          <div class="font-bold text-slate-900 truncate" title="${escapeHtml(p.title)}">${escapeHtml(p.title)}</div>
          <div class="text-[10px] font-mono text-slate-500 mt-0.5">
            ${escapeHtml(p.meli_item_id)} ${p.seller_sku ? `· SKU: ${escapeHtml(p.seller_sku)}` : ''}
          </div>
          <div class="text-[10px] text-slate-500">
            Stock: <strong>${Number(p.available_quantity)}</strong> · Ventas 30d: <strong>${p.units_sold_30d !== null ? Number(p.units_sold_30d) : 'N/D'}</strong>
          </div>
        </td>
        <td class="py-3 px-3 text-right">
          <div class="font-bold text-slate-900">${fmtMoney(p.current_price)}</div>
          ${Number(p.active_discount_pct || 0) > 0 ? `<div class="text-[10px] text-amber-700">-${fmtPct(p.active_discount_pct)} promo</div>` : ''}
        </td>
        <td class="py-3 px-3 text-right">
          <div class="font-semibold text-slate-800">${fmtMoney(p.total_unit_cost)}</div>
          <div class="text-[10px] text-slate-400">COGS: ${fmtMoney(p.acquisition_cost)}</div>
        </td>
        <td class="py-3 px-3 text-right">
          <div class="font-bold ${Number(p.current_net_profit || 0) > 0 ? 'text-emerald-700' : 'text-rose-700'}">${fmtMoney(p.current_net_profit)}</div>
          <div class="text-[10px] text-slate-500">${fmtPct(p.current_margin_pct)}</div>
        </td>
        <td class="py-3 px-3 text-right">
          <div class="text-[11px] font-semibold text-slate-700">Mín: ${fmtMoney(p.min_profitable_price)}</div>
          <div class="text-[10px] text-slate-500">Obj: ${fmtMoney(p.target_price)}</div>
        </td>
        <td class="py-3 px-3 text-right">
          <div class="font-extrabold text-blue-700">${fmtMoney(displayTarget)}</div>
          <div class="text-[10px] text-slate-500">${p.recommended_margin_pct !== null ? `Margen: ${fmtPct(p.recommended_margin_pct)}` : ''}</div>
        </td>
        <td class="py-3 px-3">
          <span class="inline-flex px-2 py-0.5 rounded-full border text-[10px] font-bold ${stMeta.cls}">${escapeHtml(stMeta.label)}</span>
          <div class="text-[10px] text-slate-500 mt-1">
            ${p.insufficient_margin ? '<span class="text-rose-700 font-semibold">Margen insuf.</span> ' : ''}
            ${p.is_uncompetitive ? '<span class="text-amber-700 font-semibold">No comp.</span>' : ''}
          </div>
        </td>
        <td class="py-3 px-4 text-right">
          <button data-prop-id="${escapeHtml(p.id)}" class="btn-pe-manage px-2.5 py-1.5 text-[11px] font-bold text-indigo-700 bg-indigo-50 hover:bg-indigo-100 rounded-lg">
            Simular / Autorizar
          </button>
        </td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('.btn-pe-manage').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-prop-id');
      const prop = peProposals.find((x) => x.id === id);
      if (prop) openProposalModal(container, prop);
    });
  });
}

async function openProposalModal(container, p) {
  let history = [];
  try {
    history = await api.get(`/growth/pricing/accounts/${p.meli_account_id}/listings/${encodeURIComponent(p.meli_item_id)}/history`);
  } catch {
    history = [];
  }

  const defaultCandidate = p.prepared_price || p.recommended_price || p.current_price;
  const scenarios = p.scenarios || [];
  const missing = p.missing_data_notices || [];
  const blocked = (p.control_checks && p.control_checks.blocked_reasons) || [];
  const skipped = (p.control_checks && p.control_checks.skipped_reasons) || [];

  const html = `
    <div class="space-y-4 text-xs text-slate-700 max-h-[78vh] overflow-y-auto pr-1">
      <div class="p-3 rounded-xl bg-slate-50 border border-slate-200 flex flex-wrap justify-between gap-2">
        <div>
          <div class="font-bold text-sm text-slate-900">${escapeHtml(p.title)}</div>
          <div class="font-mono text-[11px] text-slate-500">${escapeHtml(p.meli_item_id)} · Precio actual: ${fmtMoney(p.current_price)}</div>
        </div>
        <div class="text-right">
          <div>Comisión (${escapeHtml(p.commission_source)}): <strong>${fmtMoney(p.commission_amount)}</strong></div>
          <div>Logística (${escapeHtml(p.logistic_source)}): <strong>${fmtMoney(p.logistic_cost)}</strong> · Impuestos: <strong>${fmtMoney(p.applicable_tax_amount)}</strong></div>
        </div>
      </div>

      ${missing.length ? `
        <div class="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-900">
          <strong>Datos reales faltantes:</strong> ${missing.map(escapeHtml).join(' | ')}
        </div>
      ` : ''}

      ${(blocked.length || skipped.length) ? `
        <div class="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-900">
          <strong>Controles activados:</strong> ${[...blocked, ...skipped].map(escapeHtml).join(' | ')}
        </div>
      ` : ''}

      <!-- Simulador y Reglas de Control -->
      <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div class="p-3.5 rounded-xl border border-slate-200 space-y-2.5">
          <h4 class="font-bold text-slate-900">Simulador Interactivo y Preparación</h4>
          <div class="grid grid-cols-2 gap-2">
            <div>
              <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Precio Candidato (MXN)</label>
              <input id="pe-sim-price" type="number" step="0.50" value="${Number(defaultCandidate)}" class="input-field text-xs font-bold" />
            </div>
            <div>
              <label class="block text-[10px] font-bold text-slate-500 uppercase mb-1">Descuento (%)</label>
              <input id="pe-sim-disc" type="number" step="0.5" value="${Number(p.active_discount_pct || 0)}" class="input-field text-xs" />
            </div>
          </div>
          <div id="pe-sim-output" class="p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-[11px] text-slate-600">
            Presiona Simular para calcular utilidad neta, margen y validación de controles.
          </div>
          <div class="flex flex-wrap gap-2">
            <button id="pe-btn-sim" type="button" class="px-3 py-1.5 rounded-lg bg-slate-800 text-white font-bold text-[11px]">Simular Escenario</button>
            <button id="pe-btn-prepare" type="button" class="px-3 py-1.5 rounded-lg bg-blue-600 text-white font-bold text-[11px]">Preparar Cambio</button>
          </div>
        </div>

        <div class="p-3.5 rounded-xl border border-slate-200 space-y-2">
          <h4 class="font-bold text-slate-900">Reglas de Control por SKU</h4>
          <div class="grid grid-cols-3 gap-2">
            <div>
              <label class="block text-[10px] text-slate-500">Margen Mín %</label>
              <input id="pe-rule-min" type="number" step="0.5" value="10" class="input-field text-xs" />
            </div>
            <div>
              <label class="block text-[10px] text-slate-500">Margen Obj %</label>
              <input id="pe-rule-target" type="number" step="0.5" value="20" class="input-field text-xs" />
            </div>
            <div>
              <label class="block text-[10px] text-slate-500">Var Máx ±%</label>
              <input id="pe-rule-var" type="number" step="1" value="15" class="input-field text-xs" />
            </div>
            <div>
              <label class="block text-[10px] text-slate-500">Desc Máx %</label>
              <input id="pe-rule-disc" type="number" step="1" value="20" class="input-field text-xs" />
            </div>
            <div>
              <label class="block text-[10px] text-slate-500">Cooldown (h)</label>
              <input id="pe-rule-cool" type="number" step="1" value="24" class="input-field text-xs" />
            </div>
            <div>
              <label class="block text-[10px] text-slate-500">Costo Adic $</label>
              <input id="pe-rule-add" type="number" step="1" value="${Number(p.additional_costs || 0)}" class="input-field text-xs" />
            </div>
          </div>
          <button id="pe-btn-save-rule" type="button" class="px-3 py-1.5 rounded-lg bg-indigo-50 text-indigo-700 border border-indigo-200 font-bold text-[11px]">
            Guardar Regla y Re-evaluar
          </button>
        </div>
      </div>

      <!-- Escenarios Precalculados -->
      ${scenarios.length ? `
        <div>
          <h4 class="font-bold text-slate-900 mb-1">Escenarios Comparativos</h4>
          <div class="border border-slate-200 rounded-lg overflow-hidden">
            <table class="w-full text-left text-[11px]">
              <thead class="bg-slate-50 border-b border-slate-200">
                <tr>
                  <th class="p-2">Escenario</th>
                  <th class="p-2 text-right">Precio</th>
                  <th class="p-2 text-right">Costo Total</th>
                  <th class="p-2 text-right">Utilidad</th>
                  <th class="p-2 text-right">Margen %</th>
                  <th class="p-2">Controles</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-100">
                ${scenarios.map((s) => `
                  <tr>
                    <td class="p-2 font-medium">${escapeHtml(s.label)}</td>
                    <td class="p-2 text-right font-bold">${fmtMoney(s.list_price)}</td>
                    <td class="p-2 text-right">${fmtMoney(s.total_unit_cost)}</td>
                    <td class="p-2 text-right ${s.net_profit > 0 ? 'text-emerald-700' : 'text-rose-700'}">${fmtMoney(s.net_profit)}</td>
                    <td class="p-2 text-right">${fmtPct(s.net_margin_pct)}</td>
                    <td class="p-2">${s.allowed_by_controls ? '<span class="text-emerald-700 font-bold">Permitido</span>' : `<span class="text-rose-700">${escapeHtml((s.blocked_reasons || []).join('; '))}</span>`}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </div>
      ` : ''}

      <!-- Autorización y Envío Explícito -->
      <div class="p-3.5 rounded-xl bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap gap-2">
          <button id="pe-btn-reject" type="button" class="px-3 py-1.5 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 font-bold text-[11px]">Rechazar</button>
          <button id="pe-btn-authorize" type="button" class="px-3 py-1.5 rounded-lg bg-indigo-600 text-white font-bold text-[11px]">Autorizar Cambio</button>
        </div>
        <button id="pe-btn-execute" type="button" ${p.approval_status === 'authorized' ? '' : 'disabled'} class="px-3.5 py-1.5 rounded-lg font-bold text-[11px] ${p.approval_status === 'authorized' ? 'bg-emerald-600 text-white hover:bg-emerald-700' : 'bg-slate-200 text-slate-400 cursor-not-allowed'}">
          Enviar a Mercado Libre (Requiere Autorización)
        </button>
      </div>

      <!-- Historial de Precios -->
      <div>
        <h4 class="font-bold text-slate-900 mb-1">Historial de Precios (${history.length})</h4>
        <div class="border border-slate-200 rounded-lg overflow-hidden">
          <table class="w-full text-left text-[11px]">
            <thead class="bg-slate-50 border-b border-slate-200">
              <tr><th class="p-2">Fecha</th><th class="p-2">Evento</th><th class="p-2 text-right">Anterior</th><th class="p-2 text-right">Nuevo</th><th class="p-2 text-right">Margen %</th></tr>
            </thead>
            <tbody class="divide-y divide-slate-100">
              ${history.map((h) => `
                <tr>
                  <td class="p-2 font-mono">${escapeHtml(new Date(h.recorded_at).toLocaleString('es-MX'))}</td>
                  <td class="p-2 font-bold">${escapeHtml(h.event_type)}</td>
                  <td class="p-2 text-right">${fmtMoney(h.previous_price)}</td>
                  <td class="p-2 text-right font-bold">${fmtMoney(h.new_price)}</td>
                  <td class="p-2 text-right">${fmtPct(h.net_margin_pct)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  openModal({ title: `Pricing Engine · ${p.meli_item_id}`, content: html, size: 'xl' });

  const modalRoot = document.getElementById('modal-root');
  modalRoot?.querySelector('#pe-btn-sim')?.addEventListener('click', async () => {
    const candidate_price = Number(modalRoot.querySelector('#pe-sim-price')?.value || 0);
    const discount_pct = Number(modalRoot.querySelector('#pe-sim-disc')?.value || 0);
    const outEl = modalRoot.querySelector('#pe-sim-output');
    try {
      const s = await api.post(`/growth/pricing/proposals/${p.id}/simulate`, { candidate_price, discount_pct });
      if (outEl) {
        outEl.innerHTML = `Efectivo: <strong>${fmtMoney(s.effective_price)}</strong> · Costo total: <strong>${fmtMoney(s.total_unit_cost)}</strong> · Utilidad: <strong class="${s.net_profit > 0 ? 'text-emerald-700' : 'text-rose-700'}">${fmtMoney(s.net_profit)} (${fmtPct(s.net_margin_pct)})</strong><br/>${s.controls.blocked_reasons.length ? `<span class="text-rose-700">${escapeHtml(s.controls.blocked_reasons.join('; '))}</span>` : '<span class="text-emerald-700 font-bold">Cumple controles de rentabilidad.</span>'}`;
      }
    } catch (err) {
      showToast(err.message || 'No se pudo simular escenario', 'error');
    }
  });

  modalRoot?.querySelector('#pe-btn-prepare')?.addEventListener('click', async () => {
    const prepared_price = Number(modalRoot.querySelector('#pe-sim-price')?.value || 0);
    const discount_pct = Number(modalRoot.querySelector('#pe-sim-disc')?.value || 0);
    try {
      await api.post(`/growth/pricing/proposals/${p.id}/prepare`, { prepared_price, discount_pct });
      showToast('Cambio preparado y en espera de autorización.', 'success');
      closeModal();
      await loadProposals(container);
    } catch (err) {
      showToast(err.message || 'Bloqueado por controles de seguridad', 'error');
    }
  });

  modalRoot?.querySelector('#pe-btn-save-rule')?.addEventListener('click', async () => {
    const ruleBody = {
      seller_sku: p.seller_sku,
      min_margin_pct: Number(modalRoot.querySelector('#pe-rule-min')?.value || 10),
      target_margin_pct: Number(modalRoot.querySelector('#pe-rule-target')?.value || 20),
      max_price_variation_pct: Number(modalRoot.querySelector('#pe-rule-var')?.value || 15),
      max_discount_pct: Number(modalRoot.querySelector('#pe-rule-disc')?.value || 20),
      cooldown_hours: Number(modalRoot.querySelector('#pe-rule-cool')?.value || 24),
      additional_unit_cost: Number(modalRoot.querySelector('#pe-rule-add')?.value || 0),
    };
    try {
      await api.put(`/growth/pricing/accounts/${p.meli_account_id}/rules/${encodeURIComponent(p.meli_item_id)}`, ruleBody);
      await api.post(`/growth/pricing/accounts/${p.meli_account_id}/evaluate`, { item_ids: [p.meli_item_id] });
      showToast('Regla SKU guardada y precio re-evaluado.', 'success');
      closeModal();
      await loadProposals(container);
    } catch (err) {
      showToast(err.message || 'Error guardando regla SKU', 'error');
    }
  });

  modalRoot?.querySelector('#pe-btn-authorize')?.addEventListener('click', async () => {
    try {
      await api.post(`/growth/pricing/proposals/${p.id}/authorize`, { action: 'authorize' });
      showToast('Cambio autorizado por usuario. Ya puede enviarse explícitamente a MeLi.', 'success');
      closeModal();
      await loadProposals(container);
    } catch (err) {
      showToast(err.message || 'No se pudo autorizar', 'error');
    }
  });

  modalRoot?.querySelector('#pe-btn-reject')?.addEventListener('click', async () => {
    try {
      await api.post(`/growth/pricing/proposals/${p.id}/authorize`, { action: 'reject' });
      showToast('Propuesta rechazada.', 'info');
      closeModal();
      await loadProposals(container);
    } catch (err) {
      showToast(err.message || 'Error rechazando propuesta', 'error');
    }
  });

  modalRoot?.querySelector('#pe-btn-execute')?.addEventListener('click', async () => {
    try {
      await api.post(`/growth/pricing/proposals/${p.id}/execute`, { confirm_send_to_meli: true });
      showToast('Cambio enviado a Mercado Libre con autorización registrada.', 'success');
      closeModal();
      await loadProposals(container);
    } catch (err) {
      showToast(err.message || 'Error enviando cambio a MeLi', 'error');
    }
  });
}

function bindEvents(container) {
  container.querySelector('#pe-btn-apply')?.addEventListener('click', () => loadProposals(container));
  container.querySelector('#pe-btn-evaluate')?.addEventListener('click', async () => {
    let target = container.querySelector('#pe-filter-account')?.value;
    if (!target && peAccounts.length > 0) target = peAccounts[0].id;
    if (!target) {
      showToast('Conecta una cuenta de Mercado Libre primero.', 'warning');
      return;
    }
    try {
      showToast('Calculando márgenes y precios objetivo...', 'info');
      const res = await api.post(`/growth/pricing/accounts/${target}/evaluate`, {});
      showToast(`Evaluación lista: ${res.listings_evaluated} publicación(es). Envios a MeLi: 0.`, 'success');
      await loadProposals(container);
    } catch (err) {
      showToast(err.message || 'Error evaluando precios', 'error');
    }
  });
}
