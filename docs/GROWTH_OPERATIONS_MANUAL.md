# Manual Técnico de Instalación, Configuración, Operación, Respaldo y Recuperación — MELI GROWTH AI

> Complemento modular del ERP Mercado Libre México (`src/growth/`). No reemplaza ni elimina funcionalidades del ERP base.

---

## Entregable 4 — Manual de Instalación

### 4.1 Entorno Local (Windows / Desarrollo PC)
1. **Prerrequisitos**:
   - Python `3.11+` (`3.13` verificado en `.venv`).
   - Ollama instalado localmente (`ollama.exe` / servicio en `http://127.0.0.1:11434`).
   - PostgreSQL 16 y Redis 7 (nativos o mediante Docker Desktop con `docker-compose.dev.yml`).
2. **Instalación de dependencias**:
   ```powershell
   uv sync   # o python -m pip install -e .
   ```
3. **Descarga de modelos locales en Ollama**:
   ```powershell
   ollama pull llama3.2
   ollama pull qwen2.5:7b
   ollama pull nomic-embed-text
   ```
4. **Migraciones de base de datos** (sin destruir datos previos):
   ```powershell
   Copy-Item .env.example .env
   .venv\Scripts\python.exe -m alembic upgrade head
   ```
5. **Arranque local**:
   ```powershell
   .venv\Scripts\uvicorn.exe src.main:app --host 0.0.0.0 --port 8000 --reload
   ```

### 4.2 Entorno de Pruebas (Testing Aislado)
- Usa SQLite asíncrono aislado por prueba (`tmp_path`) y transportes HTTP controlados (`httpx.MockTransport`) sin tocar la BD productiva ni mutar cuentas reales de Mercado Libre.
- Ejecución recomendada:
  ```powershell
  .venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/growth/ tests/test_health.py tests/test_config.py -v
  ```

### 4.3 Servidor Híbrido PC + Servidor 24/7 (Docker Compose + HTTPS Caddy)
1. En el servidor 24/7 ejecutar PostgreSQL 16, Redis 7, `api` (FastAPI), `worker` (`src.workers.tasks`), `caddy` (TLS automático Let's Encrypt) y `prometheus` mediante `docker-compose.yml`.
2. **Conectividad híbrida hacia Ollama**:
   - Si Ollama corre en la misma máquina física del servidor Linux/Windows: usar `OLLAMA_BASE_URL=http://host.docker.internal:11434` (`extra_hosts: host.docker.internal:host-gateway` ya configurado en `docker-compose.yml`).
   - Si Ollama corre en la PC dedicada de IA conectada por VPN privada / WireGuard / LAN segura: configurar `OLLAMA_BASE_URL=http://10.x.x.x:11434` o `http://192.168.x.x:11434`. El validador `strict_local_only=True` bloquea automáticamente URLs públicas externas para impedir fuga de datos confidenciales.

---

## Entregable 5 — Manual de Configuración (Variables de Entorno)

Todas las variables están documentadas en [.env.example](file:///C:/Users/Asus/ventas%20mercado/.env.example) y validadas al arranque en [config.py](file:///C:/Users/Asus/ventas%20mercado/src/core/config.py):

| Variable | Uso | Requerido en Producción |
|---|---|---|
| `ENVIRONMENT` | `development`, `testing`, `production` | Sí (`production`) |
| `JWT_SECRET_KEY` | Firma JWT de sesiones y `state` OAuth HMAC | Sí (>= 32 chars, sin prefijos `dev_`/`mock_`) |
| `TOKEN_ENCRYPTION_KEY` | Clave Fernet AES para tokens OAuth MeLi y respaldos | Sí (clave Fernet única generada) |
| `INTERNAL_API_KEY` | Autenticación interna de workers/cron | Sí (sin valores `dev_`/`default`) |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Conexión PostgreSQL 16 + Alembic | Sí (`POSTGRES_PASSWORD` robusto) |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_TIMEOUT_SECONDS` | Pool asíncrono SQLAlchemy | Recomendado (`20` / `10` / `30`) |
| `REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD`, `REDIS_DB` | Colas de webhooks (`meli_webhooks_queue`, `growth_meli_webhooks_queue`) y rate-limit | Sí |
| `MELI_APP_ID`, `MELI_CLIENT_SECRET` | Credenciales oficiales Mercado Libre Developers MX + firma `x-signature` | Sí (reales, nunca `dev_`) |
| `MELI_REDIRECT_URI` | Callback OAuth 2.0 oficial | Sí (`https://...` obligatorio en prod) |
| `MELI_WEBHOOK_URL` | Endpoint webhooks MeLi (`/api/v1/webhooks/meli` y `/api/v1/growth/meli/webhooks`) | Sí (`https://...`) |
| `MELI_SITE_ID` | Sitio oficial (`MLM`) | Sí (`MLM`) |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_EMBEDDING_MODEL` | Proveedor local/híbrido de IA y RAG (`llama3.2`, `nomic-embed-text`) | Sí en AI Agent |
| `DOMAIN_NAME`, `ACME_EMAIL` | Dominio HTTPS y certificados TLS en `Caddyfile` | Sí en Caddy |
| `LOG_LEVEL`, `LOG_FORMAT` | Nivel y formato (`json` en producción) | Recomendado (`INFO`, `json`) |

---

## Entregable 6 — Manual de Operación

1. **Conexión de cuenta Mercado Libre México**:
   - Abrir `#integrations` -> iniciar flujo OAuth 2.0 oficial (`GET /api/v1/growth/meli/oauth/authorize`).
   - El sistema verifica scopes disponibles (ventas, publicaciones, precios, visitas, publicidad Product Ads) sin asumir permisos inexistentes.
2. **Sincronización y Webhooks**:
   - Webhooks entrantes se responden en `<500ms` con HTTP `200`, se persisten en `growth_meli_webhook_events` y se encolan en Redis `growth_meli_webhooks_queue`.
   - El worker (`python -m src.workers.tasks`) procesa ambas colas y ejecuta barridos periódicos de recuperación para eventos fallidos/pendientes.
3. **Flujo comercial seguro (Nunca automático)**:
   - Revisar rendimiento consolidado en **Growth Control** (`#growth_dashboard`).
   - Ejecutar análisis en **Inteligencia Comp.**, **Listing Optimizer**, **Pricing Engine**, **Oportunidades de Venta**, **Advertising Analytics** y **AI Agent (Ollama)**.
   - Enviar propuestas a **Approval Center** (`#approval_center`): inspeccionar comparación **Antes vs Después**, riesgo, impacto financiero y expiración -> **Aprobar** (o Modificar/Rechazar) -> **Validar y Ejecutar** -> verificar resultado post-ejecución.
4. **Monitoreo y Logs**:
   - Salud: `GET /api/v1/health` y `GET /api/v1/growth/ai-agent/health`.
   - Métricas Prometheus: `GET /metrics` (latencias HTTP, gauges PostgreSQL/Redis).
   - Consumo Ollama y bloqueos de seguridad: `GET /api/v1/growth/ai-agent/consumption`.

---

## Entregable 7 — Procedimiento de Respaldo

1. **Respaldo completo PostgreSQL 16 (CLI / Cron)**:
   - Ejecutar [scripts/backup.sh](file:///C:/Users/Asus/ventas%20mercado/scripts/backup.sh): genera volcado comprimido `backups/meli_erp_backup_YYYYMMDD_HHMMSS.sql.gz` con retención de 14 días.
2. **Respaldo lógico cifrado AES/Fernet desde aplicación**:
   - `BackupService.create_encrypted_backup()` incluye tablas ERP + todas las tablas críticas de `MELI GROWTH AI` (`growth_meli_*`, `growth_pricing_*`, `growth_approval_*`, `growth_ai_agent_*`, `growth_ads_*`, `growth_sales_opportunities`), calcula `SHA-256` y cifra con `TOKEN_ENCRYPTION_KEY`.
   - Verificación obligatoria tras respaldar: `BackupService.verify_backup_integrity(backup_id)`.

---

## Entregable 8 — Procedimiento de Recuperación y Reversión

### 8.1 Reversión de una operación comercial en Mercado Libre / ERP
- Desde **Approval Center** (`#approval_center`), hacer clic en **Revertir (Recuperación)** (`POST /api/v1/growth/approvals/proposals/{id}/recover`).
- Restaura automáticamente el `rollback_payload` (`before_state`) en Mercado Libre (o cancela la Orden de Compra borrador en ERP) dejando registro en `growth_approval_execution_logs` y `growth_approval_decisions`.
- Adicionalmente, ante discrepancia en la verificación post-ejecución (`mismatch`), el sistema dispara auto-recuperación automática si `auto_recover_on_mismatch=True`.

### 8.2 Reversión de migraciones Alembic (sin pérdida de datos)
```powershell
# Retroceder una o varias revisiones de Growth sin afectar tablas core del ERP:
.venv\Scripts\python.exe -m alembic downgrade 20261128_0008
# O retroceder todas las tablas Growth preservando ERP intacto:
.venv\Scripts\python.exe -m alembic downgrade base   # SOLO si es entorno nuevo de pruebas
```

### 8.3 Restauración ante desastre de PostgreSQL
- Seguir [scripts/restore.sh](file:///C:/Users/Asus/ventas%20mercado/scripts/restore.sh) o [scripts/disaster_recovery.sh](file:///C:/Users/Asus/ventas%20mercado/scripts/disaster_recovery.sh) / [scripts/disaster_recovery.ps1](file:///C:/Users/Asus/ventas%20mercado/scripts/disaster_recovery.ps1) usando el último `.sql.gz` verificado.
