/**
 * Vista de LISTING OPTIMIZER (MELI GROWTH AI) — Comparador Lado a Lado:
 * PUBLICACIÓN ORIGINAL | PROPUESTA DE IA (Ollama) con aprobación, edición y rechazo.
 */

import { api } from '../api.js?v=fix21-20261201';
import { icons } from '../icons.js?v=fix21-20261201';
import { escapeHtml, sanitizeUrl } from '../security.js?v=fix21-20261201';
import { showToast } from '../components/toast.js?v=fix21-20261201';

const APPROVAL_BADGES = {
  pending_review: { label: 'Pendiente Revisión', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  approved: { label: 'Aprobada', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  approved_edited: { label: 'Editada y Aprobada', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
  rejected: { label: 'Rechazada', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
};

const QUALITY_BADGES = {
  excellent: { label: 'Excelente', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  good: { label: 'Buena', cls: 'bg-blue-50 text-blue-700 border-blue-200' },
  needs_improvement: { label: 'Mejorable', cls: 'bg-amber-50 text-amber-700 border-amber-200' },
  critical_errors: { label: 'Errores Críticos', cls: 'bg-rose-50 text-rose-700 border-rose-200' },
};

let optAccounts = [];
let optList = [];
let selectedDetail = null;

export async function renderListingOptimizer(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <!-- Encabezado -->
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h1 class="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            ${icons.optimizer('w-6 h-6 text-indigo-600')} Listing Optimizer · IA Local (Ollama)
          </h1>
          <p class="text-sm text-slate-500 mt-1">
            Auditoría de títulos, descripciones, fotografías, atributos obligatorios, compatibilidad de catálogo y editor comparativo con aprobación humana.
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button id="lo-btn-analyze" class="btn-primary text-xs font-bold px-4 py-2 flex items-center gap-1.5 shadow-sm">
            ${icons.refresh('w-4 h-4')} Analizar Publicaciones (Solo Lectura)
          </button>
        </div>
      </div>

      <!-- Reglas de Integridad -->
      <div class="p-3.5 rounded-xl bg-indigo-50 border border-indigo-200 text-xs text-indigo-900 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <strong>Sin alucinaciones ni cambios automáticos:</strong> Las propuestas de Ollama respetan políticas de Mercado Libre (&lt;=60 caracteres, sin promos/enlaces) y nunca agregan especificaciones no verificadas. Las versiones originales permanecen intactas.
        </div>
        <span class="shrink-0 px-2.5 py-1 rounded-full bg-white border border-indigo-200 font-bold text-[11px] text-indigo-800">Solo lectura en MeLi</span>
      </div>

      <!-- Filtros -->
      <div class="card p-4">
        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Cuenta MeLi</label>
            <select id="lo-filter-account" class="input-field text-xs">
              <option value="">Todas las cuentas</option>
            </select>
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Estado Aprobación</label>
            <select id="lo-filter-approval" class="input-field text-xs">
              <option value="">Todos</option>
              <option value="pending_review">Pendiente Revisión</option>
              <option value="approved">Aprobada</option>
              <option value="approved_edited">Editada y Aprobada</option>
              <option value="rejected">Rechazada</option>
            </select>
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Calidad</label>
            <select id="lo-filter-quality" class="input-field text-xs">
              <option value="">Todas</option>
              <option value="excellent">Excelente</option>
              <option value="good">Buena</option>
              <option value="needs_improvement">Mejorable</option>
              <option value="critical_errors">Errores Críticos</option>
            </select>
          </div>
          <div>
            <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Buscar MLM / Título</label>
            <input id="lo-filter-search" type="text" placeholder="Ej. MLM o producto" class="input-field text-xs" />
          </div>
          <div class="flex items-center justify-between gap-2">
            <label class="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700 cursor-pointer">
              <input id="lo-filter-errors" type="checkbox" class="rounded border-slate-300 text-indigo-600" />
              Con errores
            </label>
            <button id="lo-btn-apply" class="px-3.5 py-2 text-xs font-bold text-white bg-slate-800 hover:bg-slate-900 rounded-lg">Filtrar</button>
          </div>
        </div>
      </div>

      <!-- Layout Lista + Editor Lado a Lado -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <!-- Lista de Publicaciones Evaluadas (4 cols) -->
        <div class="lg:col-span-4 card p-4 space-y-3 max-h-[820px] overflow-y-auto">
          <div class="flex items-center justify-between border-b border-slate-100 pb-2">
            <h2 class="text-sm font-bold text-slate-900">Publicaciones Evaluadas</h2>
            <span id="lo-list-count" class="text-xs font-mono text-slate-500">0</span>
          </div>
          <div id="lo-items-list" class="space-y-2">
            <div class="py-8 text-center text-xs text-slate-400">Cargando propuestas...</div>
          </div>
        </div>

        <!-- Editor Comparativo Lado a Lado (8 cols) -->
        <div id="lo-editor-panel" class="lg:col-span-8 card p-5 space-y-5">
          <div class="py-16 text-center text-sm text-slate-400">
            Selecciona una publicación de la lista para comparar <strong>PUBLICACIÓN ORIGINAL | PROPUESTA DE IA</strong>.
          </div>
        </div>
      </div>
    </div>
  `;

  await loadAccounts(container);
  await loadOptimizations(container);
  bindTopEvents(container);
}

async function loadAccounts(container) {
  try {
    optAccounts = await api.get('/growth/competitive/accounts');
    const sel = container.querySelector('#lo-filter-account');
    if (sel && Array.isArray(optAccounts)) {
      optAccounts.forEach((a) => {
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

async function loadOptimizations(container) {
  const params = {};
  const acct = container.querySelector('#lo-filter-account')?.value;
  const approval = container.querySelector('#lo-filter-approval')?.value;
  const quality = container.querySelector('#lo-filter-quality')?.value;
  const search = container.querySelector('#lo-filter-search')?.value?.trim();
  const hasErrors = container.querySelector('#lo-filter-errors')?.checked;
  if (acct) params.account_id = acct;
  if (approval) params.approval_status = approval;
  if (quality) params.quality_classification = quality;
  if (search) params.search = search;
  if (hasErrors) params.has_errors = true;

  try {
    optList = await api.get('/growth/optimizer/optimizations', params);
    renderItemsList(container);
    if (optList.length > 0) {
      const targetId = selectedDetail && optList.some((x) => x.id === selectedDetail.id) ? selectedDetail.id : optList[0].id;
      await selectOptimization(container, targetId);
    } else {
      selectedDetail = null;
      const editor = container.querySelector('#lo-editor-panel');
      if (editor) {
        editor.innerHTML = '<div class="py-16 text-center text-sm text-slate-400">No hay optimizaciones que coincidan con los filtros.</div>';
      }
    }
  } catch (err) {
    showToast(err.message || 'Error cargando propuestas de Listing Optimizer', 'error');
  }
}

function renderItemsList(container) {
  const listEl = container.querySelector('#lo-items-list');
  const countEl = container.querySelector('#lo-list-count');
  if (countEl) countEl.textContent = String(optList.length);
  if (!listEl) return;

  if (!optList.length) {
    listEl.innerHTML = '<div class="py-6 text-center text-xs text-slate-400">Sin registros. Presiona Analizar Publicaciones.</div>';
    return;
  }

  listEl.innerHTML = optList.map((o) => {
    const appMeta = APPROVAL_BADGES[o.approval_status] || APPROVAL_BADGES.pending_review;
    const qMeta = QUALITY_BADGES[o.quality_classification] || QUALITY_BADGES.needs_improvement;
    const isSel = selectedDetail && selectedDetail.id === o.id;

    return `
      <button data-opt-id="${escapeHtml(o.id)}" class="lo-select-item w-full text-left p-3 rounded-xl border transition-smooth ${isSel ? 'bg-indigo-50/70 border-indigo-400 ring-1 ring-indigo-300' : 'bg-white border-slate-200 hover:bg-slate-50'}">
        <div class="flex items-center justify-between gap-2">
          <span class="font-mono text-[10px] font-bold text-slate-500">${escapeHtml(o.meli_item_id)} · v${Number(o.version_number)}</span>
          <span class="px-1.5 py-0.5 rounded border text-[9px] font-bold ${qMeta.cls}">${Number(o.overall_quality_score)}/100</span>
        </div>
        <div class="text-xs font-bold text-slate-900 mt-1 line-clamp-2">${escapeHtml(o.original_title)}</div>
        <div class="flex items-center justify-between gap-2 mt-2">
          <span class="px-2 py-0.5 rounded-full border text-[9px] font-bold ${appMeta.cls}">${escapeHtml(appMeta.label)}</span>
          <span class="text-[10px] text-slate-500">${(o.publication_errors || []).length} error(es)</span>
        </div>
      </button>
    `;
  }).join('');

  listEl.querySelectorAll('.lo-select-item').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = btn.getAttribute('data-opt-id');
      if (id) selectOptimization(container, id);
    });
  });
}

async function selectOptimization(container, optimizationId) {
  try {
    selectedDetail = await api.get(`/growth/optimizer/optimizations/${optimizationId}`);
    const versions = await api.get(
      `/growth/optimizer/accounts/${selectedDetail.meli_account_id}/listings/${encodeURIComponent(selectedDetail.meli_item_id)}/versions`
    );
    renderItemsList(container);
    renderComparisonEditor(container, selectedDetail, versions);
  } catch (err) {
    showToast(err.message || 'No se pudo cargar el detalle de optimización', 'error');
  }
}

function renderComparisonEditor(container, d, versions) {
  const panel = container.querySelector('#lo-editor-panel');
  if (!panel) return;

  const appMeta = APPROVAL_BADGES[d.approval_status] || APPROVAL_BADGES.pending_review;
  const activeProposedTitle = d.human_modified_title || d.proposed_primary_title;
  const activeProposedDesc = d.human_modified_description || d.proposed_description;
  const alts = d.proposed_alternative_titles || [];
  const errors = d.publication_errors || [];
  const incomplete = d.incomplete_info_flags || [];
  const attrActions = d.proposed_attribute_actions || [];
  const keywords = d.keyword_opportunities || [];
  const picRecs = (d.proposed_pictures_order && d.proposed_pictures_order.recommendations) || [];
  const suggestedIds = (d.proposed_pictures_order && d.proposed_pictures_order.suggested_order_ids) || [];
  const origPics = d.original_pictures || [];
  const picById = Object.fromEntries(origPics.map((p) => [p.id, p]));
  const orderedPics = suggestedIds.length ? suggestedIds.map((id) => picById[id]).filter(Boolean) : origPics;
  const auditLogs = d.audit_logs || [];
  const policyWarn = (d.policy_validation && d.policy_validation.warnings) || [];

  panel.innerHTML = `
    <!-- Cabecera del Comparador -->
    <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-b border-slate-200 pb-4">
      <div>
        <div class="flex items-center gap-2 flex-wrap">
          <span class="font-mono text-xs font-bold px-2 py-0.5 rounded bg-slate-100 text-slate-700">${escapeHtml(d.meli_item_id)}</span>
          <span class="px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${appMeta.cls}">${escapeHtml(appMeta.label)}</span>
          <span class="text-[11px] text-slate-500">Motor IA: <strong>${escapeHtml(d.ai_provider_used)}</strong> (${escapeHtml(d.ai_model_name)})</span>
        </div>
        <div class="text-xs text-slate-500 mt-1">
          Calidad actual: <strong class="text-slate-900">${Number(d.overall_quality_score)}/100</strong> · Catálogo: <strong>${d.original_catalog_listing ? 'En catálogo' : (d.catalog_compatibility?.ready_for_catalog ? 'Elegible/Listo' : 'Requiere atributos')}</strong> · Salud MeLi API: <strong>${d.meli_health_available ? 'Disponible' : 'No disponible/restringida'}</strong>
        </div>
      </div>
      <div class="text-right text-[11px] text-slate-500">
        Versión v${Number(d.version_number)} de ${versions.length} · ${escapeHtml(new Date(d.analyzed_at).toLocaleString('es-MX'))}
      </div>
    </div>

    ${policyWarn.length ? `
      <div class="p-3 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900">
        <strong>Guardrail Anti-Alucinación / Políticas MLM activado:</strong>
        <ul class="list-disc pl-4 mt-1">${policyWarn.map((w) => `<li>${escapeHtml(w)}</li>`).join('')}</ul>
      </div>
    ` : ''}

    <!-- COMPARADOR LADO A LADO: PUBLICACIÓN ORIGINAL | PROPUESTA DE IA -->
    <div class="grid grid-cols-1 xl:grid-cols-2 gap-4">
      <!-- COLUMNA IZQUIERDA: PUBLICACIÓN ORIGINAL -->
      <div class="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-4">
        <div class="flex items-center justify-between border-b border-slate-200 pb-2">
          <h3 class="text-xs font-extrabold uppercase tracking-wider text-slate-700">PUBLICACIÓN ORIGINAL</h3>
          <span class="text-[10px] font-semibold px-2 py-0.5 rounded bg-white border border-slate-200 text-slate-500">Intacta / Solo lectura</span>
        </div>

        <div>
          <div class="flex justify-between text-[11px] font-bold text-slate-600 mb-1">
            <span>Título Original</span>
            <span class="font-mono">${d.original_title.length}/60 chars</span>
          </div>
          <div class="p-2.5 rounded-lg bg-white border border-slate-200 text-xs font-semibold text-slate-800">${escapeHtml(d.original_title)}</div>
        </div>

        <div>
          <span class="block text-[11px] font-bold text-slate-600 mb-1">Descripción Original</span>
          <textarea readonly rows="7" class="w-full p-2.5 rounded-lg bg-white border border-slate-200 text-xs text-slate-700 resize-y">${escapeHtml(d.original_description || '(Sin descripción registrada)')}</textarea>
        </div>

        <div>
          <span class="block text-[11px] font-bold text-slate-600 mb-1">Fotografías Actuales (${origPics.length})</span>
          ${origPics.length ? `
            <div class="grid grid-cols-4 gap-2">
              ${origPics.slice(0, 8).map((p, i) => `
                <div class="p-1.5 rounded bg-white border border-slate-200 text-center">
                  <div class="text-[10px] font-bold text-slate-500">#${i + 1}</div>
                  ${p.url ? `<img src="${sanitizeUrl(p.url)}" alt="Foto ${i + 1}" class="w-full h-12 object-cover rounded mt-1" />` : '<div class="h-12 flex items-center justify-center text-[10px] text-slate-400">Sin URL</div>'}
                  <div class="text-[9px] font-mono text-slate-500 mt-1 truncate">${escapeHtml(p.max_size || p.size || 'N/D')}</div>
                </div>
              `).join('')}
            </div>
          ` : '<p class="text-[11px] text-slate-400">Sin imágenes registradas.</p>'}
        </div>
      </div>

      <!-- COLUMNA DERECHA: PROPUESTA DE IA (EDITABLE ANTES DE APROBAR) -->
      <div class="p-4 rounded-xl bg-indigo-50/40 border border-indigo-200 space-y-4">
        <div class="flex items-center justify-between border-b border-indigo-200 pb-2">
          <h3 class="text-xs font-extrabold uppercase tracking-wider text-indigo-900">PROPUESTA DE IA</h3>
          <span class="text-[10px] font-semibold px-2 py-0.5 rounded bg-white border border-indigo-200 text-indigo-700">Editable para aprobación</span>
        </div>

        <div>
          <div class="flex justify-between text-[11px] font-bold text-indigo-900 mb-1">
            <span>Título Propuesto (MLM &lt;= 60)</span>
            <span id="lo-edit-title-counter" class="font-mono">${activeProposedTitle.length}/60 chars</span>
          </div>
          <input id="lo-edit-title" type="text" maxlength="120" value="${escapeHtml(activeProposedTitle)}" class="input-field text-xs font-bold text-slate-900 bg-white" />
          ${alts.length ? `
            <div class="mt-2">
              <span class="block text-[10px] font-semibold text-slate-500 mb-1">Títulos alternativos (clic para probar):</span>
              <div class="flex flex-wrap gap-1.5">
                ${alts.map((a) => `
                  <button type="button" data-alt-title="${escapeHtml(a.title)}" class="lo-use-alt px-2 py-1 rounded-lg bg-white border border-indigo-200 hover:bg-indigo-100 text-[10px] text-indigo-900 text-left">
                    ${escapeHtml(a.title)} <span class="text-slate-400">(${Number(a.char_count || (a.title || '').length)}c)</span>
                  </button>
                `).join('')}
              </div>
            </div>
          ` : ''}
        </div>

        <div>
          <span class="block text-[11px] font-bold text-indigo-900 mb-1">Descripción Optimizada (Editable)</span>
          <textarea id="lo-edit-description" rows="7" class="w-full p-2.5 rounded-lg bg-white border border-indigo-200 text-xs text-slate-800 resize-y">${escapeHtml(activeProposedDesc)}</textarea>
        </div>

        <div>
          <span class="block text-[11px] font-bold text-indigo-900 mb-1">Orden Sugerido de Fotografías ${d.proposed_pictures_order?.reordering_recommended ? '(Reordenamiento sugerido)' : '(Orden actual óptimo)'}</span>
          ${orderedPics.length ? `
            <div class="grid grid-cols-4 gap-2 mb-2">
              ${orderedPics.slice(0, 8).map((p, i) => `
                <div class="p-1.5 rounded bg-white border border-indigo-200 text-center">
                  <div class="text-[10px] font-bold text-indigo-700">Sug. #${i + 1}</div>
                  ${p.url ? `<img src="${sanitizeUrl(p.url)}" alt="Sugerida ${i + 1}" class="w-full h-12 object-cover rounded mt-1" />` : '<div class="h-12 flex items-center justify-center text-[10px] text-slate-400">Sin URL</div>'}
                  <div class="text-[9px] font-mono text-slate-500 mt-1 truncate">${escapeHtml(p.max_size || p.size || 'N/D')}</div>
                </div>
              `).join('')}
            </div>
          ` : ''}
          ${picRecs.length ? `<ul class="list-disc pl-4 text-[11px] text-slate-700 space-y-0.5">${picRecs.map((r) => `<li>${escapeHtml(r)}</li>`).join('')}</ul>` : ''}
        </div>
      </div>
    </div>

    <!-- Diagnóstico de Atributos, Errores y Palabras Clave -->
    <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
      <div class="p-3.5 rounded-xl border border-slate-200 bg-white space-y-2">
        <h4 class="font-bold text-slate-900">Errores y Faltantes (${errors.length + incomplete.length})</h4>
        ${errors.map((e) => `<div class="p-1.5 rounded bg-rose-50 text-rose-800 text-[11px]">[${escapeHtml(e.severity)}] ${escapeHtml(e.message)}</div>`).join('')}
        ${incomplete.map((f) => `<div class="p-1.5 rounded bg-amber-50 text-amber-800 text-[11px]">${escapeHtml(f)}</div>`).join('')}
        ${!errors.length && !incomplete.length ? '<p class="text-[11px] text-emerald-700">Sin errores críticos detectados.</p>' : ''}
      </div>

      <div class="p-3.5 rounded-xl border border-slate-200 bg-white space-y-2">
        <h4 class="font-bold text-slate-900">Atributos Obligatorios / Catálogo</h4>
        ${attrActions.length ? attrActions.map((aa) => `
          <div class="text-[11px] border-b border-slate-100 pb-1">
            <strong>${escapeHtml(aa.attribute_name)}</strong> (${escapeHtml(aa.attribute_id)})<br/>
            ${aa.proposed_value ? `<span class="text-emerald-700">Verificado ERP: ${escapeHtml(aa.proposed_value)}</span>` : '<span class="text-amber-700">Sin verificar — requiere captura humana</span>'}
          </div>
        `).join('') : '<p class="text-[11px] text-emerald-700">Atributos obligatorios cubiertos.</p>'}
      </div>

      <div class="p-3.5 rounded-xl border border-slate-200 bg-white space-y-2">
        <h4 class="font-bold text-slate-900">Palabras Clave & Semántica</h4>
        <div class="flex flex-wrap gap-1">
          ${keywords.length ? keywords.map((k) => `<span class="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-[10px] font-medium">${escapeHtml(k)}</span>`).join('') : '<span class="text-[11px] text-slate-400">Sin keywords adicionales</span>'}
        </div>
        ${d.ai_semantic_analysis?.quality_evaluation?.summary ? `<p class="text-[11px] text-slate-600 pt-1">${escapeHtml(d.ai_semantic_analysis.quality_evaluation.summary)}</p>` : ''}
      </div>
    </div>

    <!-- Controles de Decisión Humana -->
    <div class="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-3">
      <div>
        <label class="block text-[11px] font-bold text-slate-600 uppercase mb-1">Notas de Revisión / Auditoría</label>
        <input id="lo-decision-notes" type="text" value="${escapeHtml(d.decision_notes || '')}" placeholder="Ej. Aprobado tras validar marca y fotos; pendiente aplicar manualmente." class="input-field text-xs bg-white" />
      </div>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="text-[11px] text-slate-500">La aprobación registra autorización en bitácora; no sobreescribe MeLi automáticamente.</span>
        <div class="flex flex-wrap items-center gap-2">
          <button id="lo-btn-reject" class="px-3.5 py-2 rounded-lg text-xs font-bold bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100">
            Rechazar
          </button>
          <button id="lo-btn-edit-approve" class="px-3.5 py-2 rounded-lg text-xs font-bold bg-blue-600 text-white hover:bg-blue-700">
            Modificar y Aprobar
          </button>
          <button id="lo-btn-approve" class="px-3.5 py-2 rounded-lg text-xs font-bold bg-emerald-600 text-white hover:bg-emerald-700">
            Aprobar Propuesta
          </button>
        </div>
      </div>
    </div>

    <!-- Bitácora de Modificaciones y Aprobaciones -->
    <div class="space-y-2">
      <h4 class="text-xs font-bold uppercase tracking-wider text-slate-600">Historial de Modificaciones y Aprobaciones (${auditLogs.length})</h4>
      <div class="border border-slate-200 rounded-lg overflow-hidden">
        <table class="w-full text-left text-[11px]">
          <thead class="bg-slate-50 border-b border-slate-200">
            <tr>
              <th class="p-2">Fecha</th>
              <th class="p-2">Evento</th>
              <th class="p-2">Transición</th>
              <th class="p-2">Notas</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100">
            ${auditLogs.map((l) => `
              <tr>
                <td class="p-2 font-mono">${escapeHtml(new Date(l.created_at).toLocaleString('es-MX'))}</td>
                <td class="p-2 font-bold">${escapeHtml(l.event_type)}</td>
                <td class="p-2">${escapeHtml(l.previous_status || '-')} → <strong>${escapeHtml(l.new_status)}</strong></td>
                <td class="p-2">${escapeHtml(l.notes || '')}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;

  // Eventos del editor comparativo
  const titleInput = panel.querySelector('#lo-edit-title');
  const titleCounter = panel.querySelector('#lo-edit-title-counter');
  titleInput?.addEventListener('input', () => {
    if (titleCounter) titleCounter.textContent = `${titleInput.value.length}/60 chars`;
  });

  panel.querySelectorAll('.lo-use-alt').forEach((btn) => {
    btn.addEventListener('click', () => {
      const val = btn.getAttribute('data-alt-title') || '';
      if (titleInput) {
        titleInput.value = val;
        if (titleCounter) titleCounter.textContent = `${val.length}/60 chars`;
      }
    });
  });

  const submitDecision = async (action) => {
    const notes = panel.querySelector('#lo-decision-notes')?.value || '';
    const body = { action, notes };
    if (action === 'edit_and_approve') {
      body.edited_title = titleInput?.value || '';
      body.edited_description = panel.querySelector('#lo-edit-description')?.value || '';
    }
    try {
      await api.post(`/growth/optimizer/optimizations/${d.id}/decision`, body);
      showToast(`Decisión '${action}' registrada en bitácora correctamente.`, 'success');
      await loadOptimizations(container);
    } catch (err) {
      showToast(err.message || 'No se pudo guardar la decisión', 'error');
    }
  };

  panel.querySelector('#lo-btn-approve')?.addEventListener('click', () => submitDecision('approve'));
  panel.querySelector('#lo-btn-edit-approve')?.addEventListener('click', () => submitDecision('edit_and_approve'));
  panel.querySelector('#lo-btn-reject')?.addEventListener('click', () => submitDecision('reject'));
}

function bindTopEvents(container) {
  container.querySelector('#lo-btn-apply')?.addEventListener('click', () => loadOptimizations(container));
  container.querySelector('#lo-btn-analyze')?.addEventListener('click', async () => {
    let targetAccount = container.querySelector('#lo-filter-account')?.value;
    if (!targetAccount && optAccounts.length > 0) targetAccount = optAccounts[0].id;
    if (!targetAccount) {
      showToast('Conecta una cuenta de Mercado Libre primero.', 'warning');
      return;
    }
    try {
      showToast('Analizando publicaciones reales con Ollama en modo lectura...', 'info');
      const res = await api.post(`/growth/optimizer/accounts/${targetAccount}/analyze`, { max_listings: 10 });
      showToast(`Análisis completado: ${res.listings_optimized} publicación(es) evaluada(s).`, 'success');
      await loadOptimizations(container);
    } catch (err) {
      showToast(err.message || 'Error al analizar publicaciones', 'error');
    }
  });
}
