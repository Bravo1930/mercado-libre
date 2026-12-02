/* ERP BUILD: fix21-20261201 (src/core/build.py) — si este marcador NO aparece
   al descargar /static/js/app.js, el proceso en vivo sirve código viejo. */
/**
 * Aplicación SPA Principal del ERP Mercado Libre México
 * Enrutador Hash, Guards de Autenticación, Disposición Responsiva y Coordinación de Vistas.
 */

import { state } from './state.js?v=fix21-20261201';
import { api } from './api.js?v=fix21-20261201';
import { showToast } from './components/toast.js?v=fix21-20261201';
import { renderHeader } from './components/header.js?v=fix21-20261201';
import { renderSidebar } from './components/sidebar.js?v=fix21-20261201';
import { initSearchModal } from './components/search_modal.js?v=fix21-20261201';

// Vistas
import { renderLogin } from './views/login.js?v=fix21-20261201';
import { renderDashboard } from './views/dashboard.js?v=fix21-20261201';
import { renderGrowthDashboard } from './views/growth_dashboard.js?v=fix21-20261201';
import { renderOrders } from './views/orders.js?v=fix21-20261201';
import { renderProducts } from './views/products.js?v=fix21-20261201';
import { renderInventory } from './views/inventory.js?v=fix21-20261201';
import { renderWarehouses } from './views/warehouses.js?v=fix21-20261201';
import { renderLabels } from './views/labels.js?v=fix21-20261201';
import { renderShipments } from './views/shipments.js?v=fix21-20261201';
import { renderPromotions } from './views/promotions.js?v=fix21-20261201';
import { renderPricing } from './views/pricing.js?v=fix21-20261201';
import { renderCompetitiveIntelligence } from './views/competitive_intelligence.js?v=fix21-20261201';
import { renderListingOptimizer } from './views/listing_optimizer.js?v=fix21-20261201';
import { renderPricingEngine } from './views/pricing_engine.js?v=fix21-20261201';
import { renderSalesOpportunities } from './views/sales_opportunities.js?v=fix21-20261201';
import { renderAdvertisingAnalytics } from './views/advertising_analytics.js?v=fix21-20261201';
import { renderAiAgent } from './views/ai_agent.js?v=fix21-20261201';
import { renderApprovalCenter } from './views/approval_center.js?v=fix21-20261201';
import { renderFinances } from './views/finances.js?v=fix21-20261201';
import { renderPurchases } from './views/purchases.js?v=fix21-20261201';
import { renderSuppliers } from './views/suppliers.js?v=fix21-20261201';
import { renderTabular } from './views/tabular.js?v=fix21-20261201';
import { renderReports } from './views/reports.js?v=fix21-20261201';
import { renderAI } from './views/ai.js?v=fix21-20261201';
import { renderAutomations } from './views/automations.js?v=fix21-20261201';
import { renderIntegrations } from './views/integrations.js?v=fix21-20261201';
import { renderSecurity } from './views/security.js?v=fix21-20261201';
import { renderSaaSAdmin } from './views/saas_admin.js?v=fix21-20261201';
import { renderSettings } from './views/settings.js?v=fix21-20261201';
import { renderProfile } from './views/profile.js?v=fix21-20261201';

const routes = {
  login: renderLogin,
  dashboard: renderDashboard,
  growth_dashboard: renderGrowthDashboard,
  orders: renderOrders,
  products: renderProducts,
  inventory: renderInventory,
  warehouses: renderWarehouses,
  labels: renderLabels,
  shipments: renderShipments,
  promotions: renderPromotions,
  pricing: renderPricing,
  competitive: renderCompetitiveIntelligence,
  optimizer: renderListingOptimizer,
  pricing_engine: renderPricingEngine,
  opportunities: renderSalesOpportunities,
  ads_analytics: renderAdvertisingAnalytics,
  ai_agent: renderAiAgent,
  approval_center: renderApprovalCenter,
  finances: renderFinances,
  purchases: renderPurchases,
  suppliers: renderSuppliers,
  tabular: renderTabular,
  reports: renderReports,
  ai: renderAI,
  automations: renderAutomations,
  integrations: renderIntegrations,
  security: renderSecurity,
  saas: renderSaaSAdmin,
  settings: renderSettings,
  profile: renderProfile,
};

// Fix 21: el JS cargado trae su BUILD_ID embebido; si el proceso sirve un
// build distinto (proceso viejo en el puerto, caché), se avisa arriba.
// Debe coincidir con src/core/build.py BUILD_ID (el test fix21 lo exige).
const APP_BUILD_ID = "fix21-20261201";

async function initApp() {
  initSearchModal();

  // Escuchar cambios de estado para actualizar vistas si cambia la empresa activa
  state.subscribe((prop, val) => {
    if (prop === 'currentCompany') {
      const route = getRouteFromHash();
      if (route !== 'login') {
        loadView(route);
      }
    }
  });

  // Validar sesión contra el backend
  if (state.token) {
    try {
      const meData = await api.get('/auth/me');
      if (meData.user) state.user = meData.user;
      if (meData.companies) {
        state.companies = meData.companies;
        if (!state.currentCompany && meData.companies.length > 0) {
          state.currentCompany = meData.companies[0];
        }
      }
    } catch (err) {
      console.warn('Sesión no válida o expirada en backend:', err);
      state.clearAuth();
    }
  }

  // Fix 21: avisar si el backend sirve un build distinto al JS cargado.
  // Si /health falla, silencio: no es un error del usuario.
  checkServedBuildVersion();

  // Escuchar cambios en la URL (Hash routing)
  window.addEventListener('hashchange', handleRouting);
  handleRouting();
}

async function checkServedBuildVersion() {
  try {
    const health = await api.get("/health");
    const served = health && health.build_id;
    if (served && served !== APP_BUILD_ID) {
      showVersionBanner(served);
    }
  } catch (err) {
    console.warn("No se pudo verificar la versión del ERP:", err);
  }
}

function showVersionBanner(servedBuildId) {
  if (document.getElementById("erp-version-banner")) return;
  const banner = document.createElement("div");
  banner.id = "erp-version-banner";
  banner.className = "sticky top-0 z-50 flex items-center justify-center gap-3 bg-amber-100 border-b border-amber-300 text-amber-900 px-4 py-2 text-sm font-semibold";
  banner.innerHTML = `
    <span>Hay una versión nueva del ERP: recarga la página</span>
    <button id="erp-version-reload" class="px-3 py-1 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-bold">Recargar</button>
  `;
  document.body.prepend(banner);
  document.getElementById("erp-version-reload")?.addEventListener("click", () => window.location.reload());
}

function getRouteFromHash() {
  const hash = window.location.hash.replace('#', '').trim();
  return hash || (state.token ? 'dashboard' : 'login');
}

function handleRouting() {
  let route = getRouteFromHash();

  // Guard de autenticación
  if (!state.token && route !== 'login') {
    window.location.hash = '#login';
    return;
  }

  if (state.token && route === 'login') {
    window.location.hash = '#dashboard';
    return;
  }

  state.currentRoute = route;
  loadView(route);
}

// Fix 21: si la vista falla al montar (sync o async), mostrar toast + panel
// de error en el contenedor en vez de dejar el spinner "Cargando módulo..."
// pegado (ese era el síntoma del fix 19/20 en vivo).
function showViewError(container, route, err) {
  console.error(`Error al cargar la vista "${route}":`, err);
  showToast("No se pudo cargar el módulo: " + (err.message || err), "error");
  container.innerHTML = `
    <div class="p-6 bg-red-50 border border-red-200 rounded-xl text-sm text-red-900">
      <p class="font-bold mb-1">No se pudo cargar este módulo.</p>
      <p class="text-xs">${err.message || err}</p>
      <p class="text-xs mt-2 text-red-700">Recarga la página; si el error persiste, avisa al administrador.</p>
    </div>
  `;
}

function safeRender(renderViewFn, container, route) {
  try {
    const result = renderViewFn(container);
    if (result && typeof result.catch === "function") {
      result.catch((err) => showViewError(container, route, err));
    }
  } catch (err) {
    showViewError(container, route, err);
  }
}

function loadView(route) {
  const appRoot = document.getElementById('app-root');
  if (!appRoot) return;

  const renderViewFn = routes[route] || renderDashboard;

  if (route === 'login') {
    appRoot.innerHTML = '<div id="login-container"></div>';
    const container = document.getElementById('login-container');
    safeRender(renderViewFn, container, route);
    return;
  }

  // Layout Autenticado: Sidebar + Header + Main Container
  let layoutContainer = document.getElementById('authenticated-layout');
  if (!layoutContainer) {
    appRoot.innerHTML = `
      <div id="authenticated-layout" class="min-h-screen flex bg-slate-50 text-slate-800 antialiased font-sans">
        <!-- Sidebar Navigation -->
        <aside id="sidebar-container" class="transition-all duration-200 z-30"></aside>

        <!-- Main Column -->
        <div class="flex-1 flex flex-col min-w-0 overflow-hidden">
          <!-- Header -->
          <header id="header-container" class="sticky top-0 z-20"></header>

          <!-- Main Scrollable Area -->
          <main class="flex-1 overflow-y-auto p-4 sm:p-6 lg:p-8">
            <div id="main-view-container" class="max-w-7xl mx-auto pb-12"></div>
          </main>
        </div>
      </div>
    `;

    // renderSidebar() y renderHeader() NO aceptan un contenedor: crean el
    // elemento y lo DEVUELVEN. Pasarles el contenedor como argumento no hace
    // nada y el valor de retorno se descartaba, así que el menú lateral y el
    // encabezado nunca se pintaban (el bug desde el commit 3f677a9: sin menú
    // no se podía navegar a #products y el botón "Nuevo Producto" era
    // inalcanzable). Se sustituyen los contenedores vacíos por los elementos.
    document.getElementById('sidebar-container').replaceWith(renderSidebar());
    document.getElementById('header-container').replaceWith(renderHeader());
  }

  const viewContainer = document.getElementById('main-view-container');
  if (viewContainer) {
    viewContainer.innerHTML = `
      <div class="flex items-center justify-center p-12 text-slate-400">
        <svg class="animate-spin h-6 w-6 mr-3 text-blue-600" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24">
          <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
          <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path>
        </svg>
        <span>Cargando módulo...</span>
      </div>
    `;
    safeRender(renderViewFn, viewContainer, route);
  }
}

// Inicializar la aplicación cuando el DOM esté listo
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initApp);
} else {
  initApp();
}
