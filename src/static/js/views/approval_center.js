/**
 * Vista de APPROVAL CENTER (MELI GROWTH AI).
 * Bandeja centralizada de autorizaciones comerciales con comparación Antes vs Después,
 * impacto financiero, nivel de riesgo, expiración, historial de decisiones,
 * ejecución verificada contra Mercado Libre y recuperación/rollback.
 */

import { api } from '../api.js?v=fix20-20261128';
import { icons } from '../icons.js?v=fix20-20261128';
import { escapeHtml } from '../security.js?v=fix20-20261128';
import { showToast } from '../components/toast.js?v=fix20-20261128';

const STATUS_BADGES = {
  pending: { label: 'Pendiente', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  approved: { label: 'Autorizada', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
  rejected: { label: 'Rechazada', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
  expired: { label: 'Expirada', cls: 'bg-slate-200 text-slate-700 border-slate-300' },
  executed: { label: 'Ejecutada y Verificada', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  execution_failed: { label: 'Falló Ejecución', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
  recovered: { label: 'Revertida', cls: 'bg-violet-100 text-violet-800 border-violet-200' },
};

let proposalsList = [];
let selectedDetail = null;
let decisionHistory = [];

export async function renderApprovalCenter(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 border-b border-slate-200 pb-4">
        <div>
          <h1 class="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            ${icons.approval_center('w-6 h-6 text-emerald-600')} Approval Center · Control de Autorizaciones
          </h1>
          <p class="text-sm text-slate-500 mt-1">
            Control centralizado de las 10 acciones comerciales críticas. Exige autorización registrada en backend, revalidación en vivo, hash de versión e idempotencia.
          </p>
        </div>
        <div class="flex flex-wrap gap-2 text-xs">
          <select id="ac-filter-status" class="rounded-xl border border-slate-300 px-3 py-2">
            <option value="">Todos los estados</option>
            <option value="pending">Pendientes</option>
            <option value="approved">Autorizadas</option>
            <option value="executed">Ejecutadas</option>
            <option value="rejected">Rechazadas</option>
            <option value="expired">Expiradas</option>
            <option value="recovered">Revertidas</option>
          </select>
          <select id="ac-filter-action" class="rounded-xl border border-slate-300 px-3 py-2">
            <option value="">Todas las acciones (10)</option>
            <option value="price_update">1. Modificar precios</option>
            <option value="listing_update">2. Modificar publicaciones</option>
            <option value="photos_update">3. Cambiar fotografías</option>
            <option value="promotion_activate">4. Activar promociones</option>
            <option value="promotion_deactivate">5. Desactivar promociones</option>
            <option value="ad_campaign_update">6. Modificar campañas Ads</option>
            <option value="ad_budget_update">7. Modificar presupuestos</option>
            <option value="inventory_operation">8. Operación de inventario</option>
            <option value="purchase_recommendation">9. Recomendación de compra</option>
            <option value="meli_account_action">10. Acción sobre cuenta MeLi</option>
          </select>
          <button id="ac-refresh-btn" class="px-3.5 py-2 bg-slate-900 text-white font-semibold rounded-xl hover:bg-slate-800">
            Actualizar Bandeja
          </button>
        </div>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <!-- Bandeja de Propuestas -->
        <div class="lg:col-span-6 bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
          <h2 class="text-sm font-bold text-slate-900">Bandeja de Propuestas</h2>
          <div id="ac-proposals-list" class="space-y-2.5 text-xs">Cargando bandeja...</div>
        </div>

        <!-- Detalle y Comparación Antes vs Después -->
        <div class="lg:col-span-6 bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
          <h2 class="text-sm font-bold text-slate-900">Detalle, Antes vs Después y Ejecución Segura</h2>
          <div id="ac-proposal-detail" class="text-xs text-slate-500">
            Selecciona una propuesta de la bandeja para inspeccionar evidencia, impacto financiero, expiración e historial.
          </div>
        </div>
      </div>

      <!-- Historial Global de Decisiones -->
      <div class="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-3">
        <h2 class="text-sm font-bold text-slate-900">Historial Inmutable de Decisiones y Responsables</h2>
        <div id="ac-decisions-log" class="overflow-x-auto text-xs">Cargando historial...</div>
      </div>
    </div>
  `;

  document.getElementById('ac-filter-status')?.addEventListener('change', loadTray);
  document.getElementById('ac-filter-action')?.addEventListener('change', loadTray);
  document.getElementById('ac-refresh-btn')?.addEventListener('click', loadTray);

  await loadTray();
}

async function loadTray() {
  try {
    const st = document.getElementById('ac-filter-status')?.value || '';
    const act = document.getElementById('ac-filter-action')?.value || '';
    const qs = new URLSearchParams();
    if (st) qs.set('status', st);
    if (act) qs.set('action_type', act);

    const [props, decs] = await Promise.all([
      api.get(`/growth/approvals/proposals?${qs.toString()}`),
      api.get('/growth/approvals/decisions?limit=25').catch(() => []),
    ]);
    proposalsList = Array.isArray(props) ? props : [];
    decisionHistory = Array.isArray(decs) ? decs : [];
    renderProposalsList();
    renderDecisionsHistory();
    if (proposalsList.length && !selectedDetail) {
      await openProposalDetail(proposalsList[0].id);
    }
  } catch (err) {
    showToast(`Error cargando Approval Center: ${err.message}`, 'error');
  }
}

function renderProposalsList() {
  const el = document.getElementById('ac-proposals-list');
  if (!el) return;
  if (!proposalsList.length) {
    el.innerHTML = '<div class="text-slate-400 py-6 text-center">No hay propuestas en la bandeja con los filtros actuales.</div>';
    return;
  }
  el.innerHTML = proposalsList.map(p => {
    const badge = STATUS_BADGES[p.status] || { label: p.status, cls: 'bg-slate-100 text-slate-700' };
    return `
      <div data-ac-id="${escapeHtml(p.id)}" class="cursor-pointer border border-slate-200 hover:border-indigo-400 rounded-xl p-3 space-y-1 transition-all">
        <div class="flex items-center justify-between gap-2">
          <span class="font-bold text-slate-900">${escapeHtml(p.title)}</span>
          <span class="px-2 py-0.5 rounded-full border text-[11px] font-semibold ${badge.cls}">${escapeHtml(badge.label)}</span>
        </div>
        <div class="text-slate-500 flex flex-wrap gap-2">
          <span>Acción: <strong>${escapeHtml(p.action_type)}</strong></span>
          <span>Riesgo: <strong>${escapeHtml(p.risk_level)}</strong></span>
          <span>Expira: ${new Date(p.expires_at).toLocaleString('es-MX')}</span>
        </div>
      </div>
    `;
  }).join('');

  el.querySelectorAll('[data-ac-id]').forEach(card => {
    card.addEventListener('click', () => openProposalDetail(card.getAttribute('data-ac-id')));
  });
}

async function openProposalDetail(id) {
  try {
    selectedDetail = await api.get(`/growth/approvals/proposals/${id}`);
    renderDetail();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function renderDetail() {
  const box = document.getElementById('ac-proposal-detail');
  if (!box || !selectedDetail?.proposal) return;
  const p = selectedDetail.proposal;
  const badge = STATUS_BADGES[p.status] || { label: p.status, cls: 'bg-slate-100 text-slate-700' };
  const effectiveAfter = p.modified_after_state || p.after_state;
  const canDecide = p.status === 'pending' || p.status === 'approved';
  const canExecute = p.status === 'approved';
  const canRecover = p.status === 'executed' || p.status === 'execution_failed';

  box.innerHTML = `
    <div class="space-y-3">
      <div class="flex items-center justify-between">
        <span class="font-bold text-sm text-slate-900">${escapeHtml(p.title)}</span>
        <span class="px-2.5 py-0.5 rounded-full border font-semibold ${badge.cls}">${escapeHtml(badge.label)}</span>
      </div>
      <p class="text-slate-600">${escapeHtml(p.summary || '')}</p>
      <div class="grid grid-cols-2 gap-2 bg-slate-50 rounded-xl p-3 text-[11px]">
        <div><strong>Impacto Financiero Est.:</strong> ${p.estimated_financial_impact_mxn ?? 'N/D'} MXN</div>
        <div><strong>Riesgo:</strong> ${escapeHtml(p.risk_level)} (${escapeHtml(p.risk_reason || '')})</div>
        <div><strong>Versión Hash:</strong> <code>${escapeHtml(p.data_version_hash.slice(0, 14))}...</code></div>
        <div><strong>Autorizado por:</strong> ${escapeHtml(p.authorized_by_email || 'Sin autorización backend')}</div>
      </div>

      <div class="grid grid-cols-2 gap-3">
        <div class="border border-slate-200 rounded-xl p-3 bg-rose-50/40">
          <div class="font-bold text-slate-700 mb-1">ANTES (Estado Original)</div>
          <pre class="text-[11px] whitespace-pre-wrap">${escapeHtml(JSON.stringify(p.before_state, null, 2))}</pre>
        </div>
        <div class="border border-slate-200 rounded-xl p-3 bg-emerald-50/40">
          <div class="font-bold text-slate-700 mb-1">DESPUÉS (Propuesta Efectiva)</div>
          <pre class="text-[11px] whitespace-pre-wrap">${escapeHtml(JSON.stringify(effectiveAfter, null, 2))}</pre>
        </div>
      </div>

      ${canDecide ? `
        <div class="space-y-2 border-t border-slate-200 pt-3">
          <textarea id="ac-modify-json" rows="2" class="w-full rounded-lg border border-slate-300 p-2 font-mono text-[11px]">${escapeHtml(JSON.stringify(effectiveAfter))}</textarea>
          <div class="flex flex-wrap gap-2">
            <button id="ac-btn-approve" class="px-3 py-1.5 bg-blue-600 text-white font-semibold rounded-lg hover:bg-blue-700">Aprobar</button>
            <button id="ac-btn-modify" class="px-3 py-1.5 bg-amber-600 text-white font-semibold rounded-lg hover:bg-amber-700">Modificar</button>
            <button id="ac-btn-reject" class="px-3 py-1.5 bg-rose-600 text-white font-semibold rounded-lg hover:bg-rose-700">Rechazar</button>
          </div>
        </div>` : ''}

      <div class="flex flex-wrap gap-2 pt-2 border-t border-slate-200">
        ${canExecute ? `<button id="ac-btn-execute" class="px-4 py-2 bg-emerald-600 text-white font-bold rounded-xl hover:bg-emerald-700">Validar y Ejecutar</button>` : ''}
        ${canRecover ? `<button id="ac-btn-recover" class="px-4 py-2 bg-violet-600 text-white font-bold rounded-xl hover:bg-violet-700">Revertir (Recuperación)</button>` : ''}
      </div>
    </div>
  `;

  document.getElementById('ac-btn-approve')?.addEventListener('click', () => handleDecision(p.id, 'approve'));
  document.getElementById('ac-btn-reject')?.addEventListener('click', () => handleDecision(p.id, 'reject'));
  document.getElementById('ac-btn-modify')?.addEventListener('click', () => {
    try {
      const mod = JSON.parse(document.getElementById('ac-modify-json').value);
      handleDecision(p.id, 'modify', mod);
    } catch {
      showToast('JSON inválido al modificar valores.', 'error');
    }
  });
  document.getElementById('ac-btn-execute')?.addEventListener('click', () => handleExecute(p.id, p.data_version_hash));
  document.getElementById('ac-btn-recover')?.addEventListener('click', () => handleRecover(p.id));
}

async function handleDecision(id, decision, modified_after_state = null) {
  try {
    await api.post(`/growth/approvals/proposals/${id}/decide`, {
      decision,
      modified_after_state,
      reason: `Decisión ${decision} desde Approval Center UI`,
    });
    showToast(`Propuesta marcada como ${decision}.`, 'success');
    await openProposalDetail(id);
    await loadTray();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function handleExecute(id, hash) {
  try {
    await api.post(`/growth/approvals/proposals/${id}/execute`, {
      confirm_execution: true,
      expected_data_version_hash: hash,
    });
    showToast('Acción ejecutada y verificada correctamente.', 'success');
    await openProposalDetail(id);
    await loadTray();
  } catch (err) {
    showToast(`Bloqueo/error en ejecución: ${err.message}`, 'error');
  }
}

async function handleRecover(id) {
  try {
    await api.post(`/growth/approvals/proposals/${id}/recover`, {
      reason: 'Reversión solicitada desde Approval Center UI',
    });
    showToast('Estado anterior restaurado correctamente.', 'success');
    await openProposalDetail(id);
    await loadTray();
  } catch (err) {
    showToast(`Error en recuperación: ${err.message}`, 'error');
  }
}

function renderDecisionsHistory() {
  const el = document.getElementById('ac-decisions-log');
  if (!el) return;
  if (!decisionHistory.length) {
    el.innerHTML = '<div class="text-slate-400">Sin decisiones registradas aún.</div>';
    return;
  }
  el.innerHTML = `
    <table class="min-w-full divide-y divide-slate-200">
      <thead><tr class="text-left text-slate-500"><th class="py-2 pr-3">Fecha</th><th class="pr-3">Acción</th><th class="pr-3">Decisión</th><th class="pr-3">Responsable</th><th class="pr-3">Rol</th><th>Nota</th></tr></thead>
      <tbody class="divide-y divide-slate-100">
        ${decisionHistory.map(d => `
          <tr>
            <td class="py-1.5 pr-3">${new Date(d.decided_at).toLocaleString('es-MX')}</td>
            <td class="pr-3 font-medium">${escapeHtml(d.action_type)}</td>
            <td class="pr-3">${escapeHtml(d.decision)}</td>
            <td class="pr-3">${escapeHtml(d.actor_email)}</td>
            <td class="pr-3">${escapeHtml(d.actor_role)}</td>
            <td>${escapeHtml(d.reason || '')}</td>
          </tr>
        `).join('')}
      </tbody>
    </table>
  `;
}
