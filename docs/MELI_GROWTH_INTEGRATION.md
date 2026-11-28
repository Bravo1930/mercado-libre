# Integración Oficial MELI GROWTH AI con Mercado Libre México (MLM)

Esta guía documenta la configuración, permisos, seguridad y ejecución en **modo de pruebas y lectura** del módulo oficial de integración bajo `src/growth/integrations/meli/`.

## 1. Principios de Seguridad y Solo Lectura

- **Modo estricto de solo lectura:** `GrowthMeliAPIClient` solo admite solicitudes `GET`. Cualquier intento de invocación `POST`, `PUT`, `PATCH` o `DELETE` lanza `MeliReadOnlyViolationError` (`403`).
- **Sin modificaciones comerciales:** El módulo no altera publicaciones, descripciones, precios, inventario ni promociones en Mercado Libre.
- **Sin scraping ni datos simulados:** Si una cuenta o aplicación carece de permisos (`403` / `404` en Product Ads, Fulfillment Stock o Visitas), el módulo registra `can_read_<recurso> = false` y marca el cursor como `skipped_no_permission` sin fabricar métricas.
- **Tokens cifrados:** Los `access_token` y `refresh_token` se cifran en reposo con Fernet (`TOKEN_ENCRYPTION_KEY`) dentro de `meli_accounts` y nunca se escriben en logs ni respuestas HTTP.
- **Rotación atómica de `refresh_token`:** El `refresh_token` de Mercado Libre es de un solo uso; la renovación usa lock distribuido en Redis (`acquire_distributed_lock`) con doble verificación para evitar colisiones entre workers.
- **IDs de 64 bits y UTC:** Todos los identificadores numéricos de Mercado Libre usan `BigInteger` y todas las marcas temporales se normalizan a UTC con zona horaria.

## 2. Configuración en Mercado Libre Developers (MLM)

1. Ingresa al **DevCenter de Mercado Libre México** (`https://developers.mercadolibre.com.mx/`).
2. Crea o selecciona tu aplicación (App ID y Client Secret).
3. Configura **Redirect URI** apuntando a tu callback backend (por ejemplo: `https://tu-dominio.com/api/v1/growth/meli/oauth/callback` o en túnel local HTTPS para pruebas).
4. Habilita los **Scopes** necesarios:
   - `read`: lectura de usuario, publicaciones, precios, órdenes e inventario.
   - `offline_access`: indispensable para recibir `refresh_token` y renovar sesiones automáticamente.
   - `advertising/product_ads` *(opcional)*: requerido únicamente si deseas consultar campañas y métricas de Product Ads.
5. Configura **Notificaciones (Webhooks)** apuntando a:
   - URL: `https://tu-dominio.com/api/v1/growth/meli/webhooks/meli`
   - Tópicos sugeridos: `orders_v2`, `items`, `price_suggestion`, `stock-locations`, `payments`, `shipments`, `questions`.

## 3. Variables de Entorno Requeridas (`.env`)

No modifiques secretos en el repositorio; configura en tu archivo `.env` local o variables del servidor:

```env
ENVIRONMENT=development
MELI_APP_ID=<tu_app_id_numérico>
MELI_CLIENT_SECRET=<tu_client_secret>
MELI_REDIRECT_URI=https://tu-dominio.com/api/v1/growth/meli/oauth/callback
MELI_WEBHOOK_URL=https://tu-dominio.com/api/v1/growth/meli/webhooks/meli
MELI_API_BASE_URL=https://api.mercadolibre.com
MELI_AUTH_URL=https://auth.mercadolibre.com.mx
MELI_SITE_ID=MLM

# Seguridad (obligatorio generar claves fuertes en producción)
JWT_SECRET_KEY=<clave_hmac_larga_aleatoria>
TOKEN_ENCRYPTION_KEY=<clave_fernet_url_safe_base64>
```

## 4. Endpoints Principales (`/api/v1/growth/meli`)

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `/oauth/authorize-url` | Genera URL OAuth 2.0 para MLM con `state` firmado HMAC (anti-CSRF). |
| `GET` | `/oauth/callback` | Intercambia `code` por tokens, consulta `/users/me` y almacena credenciales cifradas. |
| `POST` | `/oauth/refresh/{account_id}` | Renueva manualmente el token rotando el `refresh_token` bajo lock. |
| `GET` | `/accounts/{account_id}/capabilities` | Sondea permisos reales (`seller`, `items`, `prices`, `orders`, `inventory`, `fulfillment`, `visits`, `promotions`, `ads`). |
| `GET` | `/accounts/{account_id}/seller` | Consulta perfil y reputación guardados del vendedor. |
| `GET` | `/accounts/{account_id}/listings` | Lista snapshots de publicaciones sincronizadas. |
| `GET` | `/accounts/{account_id}/orders` | Lista snapshots de órdenes con IDs de 64 bits. |
| `GET` | `/accounts/{account_id}/promotions` | Lista promociones leídas en modo solo lectura. |
| `GET` | `/accounts/{account_id}/ads` | Lista campañas/métricas de Product Ads cuando la cuenta tiene permisos. |
| `POST` | `/accounts/{account_id}/sync` | Ejecuta sincronización incremental con cursor y control de duplicados. |
| `GET` | `/accounts/{account_id}/sync/status` | Consulta el estado y watermark de cada recurso. |
| `GET` | `/accounts/{account_id}/errors` | Muestra errores y reintentos registrados sin exponer secretos. |
| `POST` | `/webhooks/meli` | Recepción rápida HTTP 200, validación `x-signature` (`id:<data.id>;request-id:<x-request-id>;ts:<ts>;`), idempotencia y cola asíncrona. |
| `POST` | `/webhooks/recover` | Reprocesa eventos fallidos/pendientes y ejecuta reconciliación incremental para notificaciones perdidas. |

## 5. Ejecución de Pruebas de Integración (Sin afectar BD real)

Las pruebas usan SQLite temporal aislado y transporte HTTP simulado (`httpx.MockTransport`), sin tocar la base local ni hacer llamadas reales no autorizadas:

```powershell
.venv\Scripts\python.exe -m pytest tests/growth/test_meli_official_integration.py -v
```
