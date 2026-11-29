/* ERP BUILD: fix20-20261128 (src/core/build.py) — si este marcador NO aparece
   al descargar /static/js/app.js, el proceso en vivo sirve código viejo. */
/**
 * Aplicación SPA Principal del ERP Mercado Libre México
 * Enrutador Hash, Guards de Autenticación, Disposición Responsiva y Coordinación de Vistas.
 */

import { state } from './state.js?v=fix20-20261128';
import { api } from './api.js?v=fix20-20261128';
import { renderHeader } from './components/header.js?v=fix20-20261128';
import { renderSidebar } from './components/sidebar.js?v=fix20-20261128';
import { initSearchModal } from './components/search_modal.js?v=fix20-20261128';

// Vistas
import { renderLogin } from './views/login.js?v=fix20-20261128';
import { renderDashboard } from './views/dashboard.js?v=fix20-20261128';
import { renderGrowthDashboard } from './views/growth_dashboard.js?v=fix20-20261128';
import { renderOrders } from './views/orders.js?v=fix20-20261128';
import { renderProducts } from './views/products.js?v=fix20-20261128';
import { renderInventory } from './views/inventory.js?v=fix20-20261128';
import { renderWarehouses } from './views/warehouses.js?v=fix20-20261128';
import { renderLabels } from './views/labels.js?v=fix20-20261128';
import { renderShipments } from './views/shipments.js?v=fix20-20261128';
import { renderPromotions } from './views/promotions.js?v=fix20-20261128';
import { renderPricing } from './views/pricing.js?v=fix20-20261128';
import { renderCompetitiveIntelligence } from './views/competitive_intelligence.js?v=fix20-20261128';
import { renderListingOptimizer } from './views/listing_optimizer.js?v=fix20-20261128';
import { renderPricingEngine } from './views/pricing_engine.js?v=fix20-20261128';
import { renderSalesOpportunities } from './views/sales_opportunities.js?v=fix20-20261128';
import { renderAdvertisingAnalytics } from './views/advertising_analytics.js?v=fix20-20261128';
import { renderAiAgent } from './views/ai_agent.js?v=fix20-20261128';
import { renderApprovalCenter } from './views/approval_center.js?v=fix20-20261128';
import { renderFinances } from './views/finances.js?v=fix20-20261128';
import { renderPurchases } from './views/purchases.js?v=fix20-20261128';
import { renderSuppliers } from './views/suppliers.js?v=fix20-20261128';
import { renderTabular } from './views/tabular.js?v=fix20-20261128';
import { renderReports } from './views/reports.js?v=fix20-20261128';
import { renderAI } from './views/ai.js?v=fix20-20261128';
import { renderAutomations } from './views/automations.js?v=fix20-20261128';
import { renderIntegrations } from './views/integrations.js?v=fix20-20261128';
import { renderSecurity } from './views/security.js?v=fix20-20261128';
import { renderSaaSAdmin } from './views/saas_admin.js?v=fix20-20261128';
import { renderSettings } from './views/settings.js?v=fix20-20261128';
import { renderProfile } from './views/profile.js?v=fix20-20261128';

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

  // Escuchar cambios en la URL (Hash routing)
  window.addEventListener('hashchange', handleRouting);
  handleRouting();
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

function loadView(route) {
  const appRoot = document.getElementById('app-root');
  if (!appRoot) return;

  const renderViewFn = routes[route] || renderDashboard;

  if (route === 'login') {
    appRoot.innerHTML = '<div id="login-container"></div>';
    const container = document.getElementById('login-container');
    renderViewFn(container);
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
    renderViewFn(viewContainer);
  }
}

// Inicializar la aplicación cuando el DOM esté listo
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initApp);
} else {
  initApp();
}
