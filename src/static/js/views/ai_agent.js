/**
 * Vista de AI AGENT (Ollama Local) - MELI GROWTH AI.
 * Orquesta los 6 agentes especializados, configuración admin de modelos,
 * evaluación de disponibilidad, consumo de tokens, RAG local y aprobación humana.
 */

import { api } from '../api.js?v=fix20-20261128';
import { icons } from '../icons.js?v=fix20-20261128';
import { escapeHtml } from '../security.js?v=fix20-20261128';
import { showToast } from '../components/toast.js?v=fix20-20261128';

const AGENT_LABELS = {
  analysis_agent: '1. Agente de Análisis (Ventas/Margen/Stock)',
  listings_agent: '2. Agente de Publicaciones',
  pricing_agent: '3. Agente de Precios',
  opportunities_agent: '4. Agente de Oportunidades',
  advertising_agent: '5. Agente de Publicidad',
  agent_coordinator: '6. Coordinador de Agentes',
};

const REC_STATUS_META = {
  pending_approval: { label: 'Pendiente Aprobación', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  approved: { label: 'Aprobada (Manual)', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  rejected: { label: 'Rechazada', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
};

let currentAccounts = [];
let currentHealth = null;
let currentConfig = null;
let currentRecommendations = [];
let currentReports = [];
let currentConsumption = null;

export async function renderAiAgent(container) {
  container.innerHTML = `
    <div class="space-y-6 animate-fade-in">
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 border-b border-slate-200 pb-4">
        <div>
          <h1 class="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
            ${icons.ai_agent('w-6 h-6 text-indigo-600')} AI Agent Hub · Ollama Local
          </h1>
          <p class="text-sm text-slate-500 mt-1">
            Coordinador de 6 agentes para Mercado Libre México. Cálculos 100% en Python, interpretación local sin enviar datos a terceros ni ejecutar cambios sin aprobación humana.
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <span id="ollama-health-pill" class="px-3 py-1.5 rounded-full text-xs font-semibold border bg-slate-100 text-slate-700">
            Ollama: verificando...
          </span>
          <button id="btn-check-ollama" class="px-3 py-2 text-xs font-semibold bg-white border border-slate-300 rounded-xl hover:bg-slate-50">
            Evaluar Disponibilidad
          </button>
          <button id="btn-toggle-admin-cfg" class="px-3 py-2 text-xs font-semibold bg-slate-900 text-white rounded-xl hover:bg-slate-800">
            Configuración Admin
          </button>
        </div>
      </div>

      <!-- Panel Admin de Ollama (oculto por defecto) -->
      <div id="ai-agent-admin-panel" class="hidden bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-4">
        <div class="flex items-center justify-between">
          <h2 class="text-sm font-bold text-slate-800">Configuración de Ollama Local (Solo Administrador)</h2>
          <span class="text-[11px] text-slate-500">Bloquea URLs públicas externas por privacidad</span>
        </div>
        <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
          <label class="block">
            <span class="font-semibold text-slate-700">URL Ollama Local / LAN Híbrida</span>
            <input id="cfg-ollama-url" type="text" class="mt-1 w-full rounded-lg border-slate-300 border px-3 py-2" placeholder="http://127.0.0.1:11434" />
          </label>
          <label class="block">
            <span class="font-semibold text-slate-700">Modelo Primario</span>
            <input id="cfg-primary-model" type="text" class="mt-1 w-full rounded-lg border-slate-300 border px-3 py-2" placeholder="llama3.2" />
          </label>
          <label class="block">
            <span class="font-semibold text-slate-700">Modelo de Respaldo</span>
            <input id="cfg-fallback-model" type="text" class="mt-1 w-full rounded-lg border-slate-300 border px-3 py-2" placeholder="qwen2.5:7b" />
          </label>
          <label class="block">
            <span class="font-semibold text-slate-700">Modelo Embeddings (RAG)</span>
            <input id="cfg-embedding-model" type="text" class="mt-1 w-full rounded-lg border-slate-300 border px-3 py-2" placeholder="nomic-embed-text" />
          </label>
          <label class="block">
            <span class="font-semibold text-slate-700">Timeout por Agente (seg)</span>
            <input id="cfg-timeout-sec" type="number" min="1" max="120" step="1" class="mt-1 w-full rounded-lg border-slate-300 border px-3 py-2" value="20" />
          </label>
          <label class="flex items-center gap-2 mt-5 font-semibold text-slate-700">
            <input id="cfg-enable-rag" type="checkbox" checked class="rounded border-slate-300" /> Habilitar RAG + Embeddings Locales
          </label>
        </div>
        <div class="flex justify-end">
          <button id="btn-save-admin-cfg" class="px-4 py-2 text-xs font-bold bg-indigo-600 text-white rounded-xl hover:bg-indigo-700">
            Guardar Configuración
          </button>
        </div>
      </div>

      <!-- Lanzador de Coordinación Multi-Agente -->
      <div class="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-4">
        <div class="grid grid-cols-1 md:grid-cols-4 gap-3 text-xs">
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Cuenta Mercado Libre</label>
            <select id="agent-account-select" class="w-full rounded-xl border border-slate-300 px-3 py-2">
              <option value="">Todas las cuentas de la empresa</option>
            </select>
          </div>
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Enfoque de Agentes</label>
            <select id="agent-focus-select" class="w-full rounded-xl border border-slate-300 px-3 py-2">
              <option value="all">Todos (6 Agentes + Coordinador)</option>
              <option value="analysis">Análisis (Ventas/Margen/Stock)</option>
              <option value="listings">Publicaciones</option>
              <option value="pricing">Precios</option>
              <option value="opportunities">Oportunidades</option>
              <option value="advertising">Publicidad</option>
            </select>
          </div>
          <div class="md:col-span-2">
            <label class="block font-semibold text-slate-700 mb-1">Objetivo Comercial (Protegido vs Prompt Injection)</label>
            <div class="flex gap-2">
              <input id="agent-objective-input" type="text" class="flex-1 rounded-xl border border-slate-300 px-3 py-2" placeholder="Ej. Priorizar rentabilidad neta y proteger SKUs con bajo inventario" />
              <button id="btn-run-agents" class="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white font-bold rounded-xl shadow-sm shrink-0">
                Ejecutar Coordinador
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- KPIs de Consumo y Seguridad -->
      <div id="agent-kpi-grid" class="grid grid-cols-2 lg:grid-cols-4 gap-4"></div>

      <!-- Recomendaciones Priorizadas con Aprobación Humana -->
      <div class="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-3">
        <div class="flex items-center justify-between">
          <h2 class="text-base font-bold text-slate-900">Recomendaciones Priorizadas (Aprobación Humana Requerida)</h2>
          <span class="text-xs text-slate-500">Ninguna acción se ejecuta directamente en Mercado Libre</span>
        </div>
        <div id="agent-recommendations-list" class="space-y-3 text-xs text-slate-600">
          Cargando recomendaciones...
        </div>
      </div>

      <!-- Reportes de los 6 Agentes -->
      <div class="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-3">
        <h2 class="text-base font-bold text-slate-900">Diagnóstico por Agente Especializado</h2>
        <div id="agent-reports-grid" class="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs"></div>
      </div>
    </div>
  `;

  document.getElementById('btn-toggle-admin-cfg')?.addEventListener('click', () => {
    document.getElementById('ai-agent-admin-panel')?.classList.toggle('hidden');
  });
  document.getElementById('btn-check-ollama')?.addEventListener('click', () => refreshHealth(true));
  document.getElementById('btn-save-admin-cfg')?.addEventListener('click', saveAdminConfig);
  document.getElementById('btn-run-agents')?.addEventListener('click', runCoordinator);

  await loadInitialData();
}

async function loadInitialData() {
  try {
    const [accountsRes, recsRes, consRes, runsRes] = await Promise.all([
      api.get('/meli-accounts').catch(() => []),
      api.get('/growth/ai-agent/recommendations').catch(() => []),
      api.get('/growth/ai-agent/consumption').catch(() => null),
      api.get('/growth/ai-agent/runs?limit=1').catch(() => []),
    ]);

    currentAccounts = Array.isArray(accountsRes) ? accountsRes : (accountsRes.items || []);
    const sel = document.getElementById('agent-account-select');
    if (sel) {
      sel.innerHTML = '<option value="">Todas las cuentas de la empresa</option>' + currentAccounts.map(
        a => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.nickname || a.meli_user_id)}</option>`
      ).join('');
    }

    currentRecommendations = Array.isArray(recsRes) ? recsRes : [];
    currentConsumption = consRes;

    if (Array.isArray(runsRes) && runsRes.length > 0) {
      const detail = await api.get(`/growth/ai-agent/runs/${runsRes[0].id}`).catch(() => null);
      if (detail) {
        currentReports = detail.reports || [];
        if (detail.recommendations?.length) currentRecommendations = detail.recommendations;
      }
    }

    try {
      currentConfig = await api.get('/growth/ai-agent/config');
      populateConfigForm(currentConfig);
    } catch {
      // Usuarios sin settings:read no ven configuración administrativa
    }

    await refreshHealth(false);
    renderKpis();
    renderRecommendations();
    renderReports();
  } catch (err) {
    showToast(`Error cargando AI Agent: ${err.message}`, 'error');
  }
}

function populateConfigForm(cfg) {
  if (!cfg) return;
  const setVal = (id, v) => { const el = document.getElementById(id); if (el && v !== undefined && v !== null) el.value = v; };
  setVal('cfg-ollama-url', cfg.ollama_base_url);
  setVal('cfg-primary-model', cfg.primary_model);
  setVal('cfg-fallback-model', cfg.fallback_model);
  setVal('cfg-embedding-model', cfg.embedding_model);
  setVal('cfg-timeout-sec', cfg.timeout_seconds);
  const ragEl = document.getElementById('cfg-enable-rag');
  if (ragEl) ragEl.checked = Boolean(cfg.enable_rag);
}

async function refreshHealth(notify = false) {
  try {
    currentHealth = await api.get('/growth/ai-agent/health');
    const pill = document.getElementById('ollama-health-pill');
    if (pill && currentHealth) {
      const online = currentHealth.status === 'online';
      pill.className = `px-3 py-1.5 rounded-full text-xs font-semibold border ${
        online ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-amber-50 text-amber-800 border-amber-200'
      }`;
      pill.textContent = `Ollama: ${currentHealth.status} (${currentHealth.configured_model} · ${currentHealth.latency_ms} ms)`;
    }
    if (notify) showToast(`Estado Ollama: ${currentHealth.status}`, currentHealth.status === 'online' ? 'success' : 'warning');
  } catch (err) {
    if (notify) showToast(err.message, 'error');
  }
}

async function saveAdminConfig() {
  try {
    const payload = {
      ollama_base_url: document.getElementById('cfg-ollama-url')?.value.trim(),
      primary_model: document.getElementById('cfg-primary-model')?.value.trim(),
      fallback_model: document.getElementById('cfg-fallback-model')?.value.trim(),
      embedding_model: document.getElementById('cfg-embedding-model')?.value.trim(),
      timeout_seconds: Number(document.getElementById('cfg-timeout-sec')?.value || 20),
      enable_rag: Boolean(document.getElementById('cfg-enable-rag')?.checked),
    };
    currentConfig = await api.put('/growth/ai-agent/config', payload);
    showToast('Configuración de Ollama guardada correctamente.', 'success');
    await refreshHealth(false);
  } catch (err) {
    showToast(`No se pudo guardar config: ${err.message}`, 'error');
  }
}

async function runCoordinator() {
  const btn = document.getElementById('btn-run-agents');
  if (btn) { btn.disabled = true; btn.textContent = 'Analizando...'; }
  try {
    const acct = document.getElementById('agent-account-select')?.value || null;
    const focus = document.getElementById('agent-focus-select')?.value || 'all';
    const objective = document.getElementById('agent-objective-input')?.value.trim() || null;

    const res = await api.post('/growth/ai-agent/analyze', {
      meli_account_id: acct || null,
      focus_area: focus,
      user_objective: objective,
      auto_detect_opportunities: true,
    });
    currentReports = res.reports || [];
    currentRecommendations = res.recommendations || [];
    currentConsumption = await api.get('/growth/ai-agent/consumption').catch(() => currentConsumption);
    renderKpis();
    renderRecommendations();
    renderReports();
    showToast(`Coordinador completado (${currentRecommendations.length} recomendaciones priorizadas).`, 'success');
  } catch (err) {
    showToast(`Bloqueo o error al ejecutar agentes: ${err.message}`, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Ejecutar Coordinador'; }
  }
}

function renderKpis() {
  const grid = document.getElementById('agent-kpi-grid');
  if (!grid) return;
  const c = currentConsumption || {};
  grid.innerHTML = `
    <div class="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
      <div class="text-xs text-slate-500">Inferencias Registradas</div>
      <div class="text-xl font-bold text-slate-900 mt-1">${Number(c.total_inferences || 0)}</div>
    </div>
    <div class="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
      <div class="text-xs text-slate-500">Consumo Total Tokens</div>
      <div class="text-xl font-bold text-indigo-700 mt-1">${Number(c.total_tokens || 0).toLocaleString('es-MX')}</div>
    </div>
    <div class="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
      <div class="text-xs text-slate-500">Latencia Promedio</div>
      <div class="text-xl font-bold text-slate-900 mt-1">${Number(c.avg_latency_ms || 0)} ms</div>
    </div>
    <div class="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
      <div class="text-xs text-slate-500">Bloqueos Seguridad</div>
      <div class="text-xl font-bold text-rose-700 mt-1">${Number(c.security_blocks_recent || 0)}</div>
    </div>
  `;
}

function renderRecommendations() {
  const box = document.getElementById('agent-recommendations-list');
  if (!box) return;
  if (!currentRecommendations.length) {
    box.innerHTML = '<div class="text-slate-400 py-4 text-center">Ejecuta el coordinador para generar recomendaciones priorizadas.</div>';
    return;
  }

  box.innerHTML = currentRecommendations.map(rec => {
    const st = REC_STATUS_META[rec.status] || { label: rec.status, cls: 'bg-slate-100 text-slate-700 border-slate-200' };
    const isPending = rec.status === 'pending_approval';
    return `
      <div class="border border-slate-200 rounded-xl p-4 space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="px-2 py-0.5 rounded-md bg-indigo-600 text-white font-bold">#${rec.priority_rank} (${Number(rec.priority_score).toFixed(1)} pts)</span>
            <span class="font-bold text-slate-900">${escapeHtml(rec.title)}</span>
          </div>
          <span class="px-2.5 py-0.5 rounded-full border font-semibold ${st.cls}">${escapeHtml(st.label)}</span>
        </div>
        <p class="text-slate-700"><strong>Acción propuesta:</strong> ${escapeHtml(rec.proposed_action)}</p>
        <p class="text-slate-600"><strong>Razonamiento:</strong> ${escapeHtml(rec.reasoning_summary)}</p>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-2 bg-slate-50 rounded-lg p-2.5 text-[11px]">
          <div><strong>Evidencia (Python):</strong> <code>${escapeHtml(JSON.stringify(rec.evidence))}</code></div>
          <div><strong>Impacto estimado & Confianza:</strong> <code>${escapeHtml(JSON.stringify(rec.estimated_impact))}</code> · Confianza ${escapeHtml(rec.confidence_label)} (${(Number(rec.confidence_level) * 100).toFixed(0)}%)</div>
        </div>
        ${isPending ? `
          <div class="flex items-center gap-2 pt-1">
            <button data-rec-decide="${escapeHtml(rec.id)}" data-decision="approve" class="px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-700">Aprobar para Revisión</button>
            <button data-rec-decide="${escapeHtml(rec.id)}" data-decision="reject" class="px-3 py-1.5 rounded-lg bg-rose-600 text-white font-semibold hover:bg-rose-700">Rechazar</button>
          </div>` : ''}
      </div>
    `;
  }).join('');

  box.querySelectorAll('[data-rec-decide]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const id = btn.getAttribute('data-rec-decide');
      const decision = btn.getAttribute('data-decision');
      try {
        await api.post(`/growth/ai-agent/recommendations/${id}/decision`, { decision });
        showToast(`Recomendación ${decision === 'approve' ? 'aprobada' : 'rechazada'}.`, 'success');
        await loadInitialData();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  });
}

function renderReports() {
  const grid = document.getElementById('agent-reports-grid');
  if (!grid) return;
  if (!currentReports.length) {
    grid.innerHTML = '<div class="text-slate-400 col-span-2 py-4 text-center">Sin reportes recientes de subagentes.</div>';
    return;
  }
  grid.innerHTML = currentReports.map(rep => `
    <div class="border border-slate-200 rounded-xl p-4 space-y-2">
      <div class="flex items-center justify-between">
        <span class="font-bold text-slate-900">${escapeHtml(AGENT_LABELS[rep.agent_role] || rep.agent_role)}</span>
        <span class="text-[11px] px-2 py-0.5 rounded bg-slate-100 text-slate-700">${escapeHtml(rep.provider_used)} · ${escapeHtml(rep.model_used)}</span>
      </div>
      <p class="text-slate-700">${escapeHtml(rep.ai_interpretation || '')}</p>
      <p class="text-slate-500 text-[11px]">${escapeHtml(rep.decision_explanation || '')}</p>
      <div class="text-[11px] text-slate-400">Latencia: ${rep.latency_ms} ms · Tokens: ${rep.tokens_used} · Confianza: ${(Number(rep.confidence_level) * 100).toFixed(0)}%</div>
    </div>
  `).join('');
}
