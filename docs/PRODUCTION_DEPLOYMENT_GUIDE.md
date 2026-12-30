# Guía de Despliegue en Staging y Producción

> **Estado:** Archivos [`docker-compose.yml`](../docker-compose.yml), [`docker-compose.prod.yml`](../docker-compose.prod.yml), validaciones de entorno en [`backend/app/core.py`](../backend/app/core.py) y aprovisionamiento offline de modelos en [`backend/scripts/fetch_models.py`](../backend/scripts/fetch_models.py) **COMPLETADOS Y VERIFICADOS**.

---

## 1. Controles de arranque en `staging` y `production` (`core.py`)

El sistema falla de forma explícita e inmediata al arrancar (`ValueError`) si detecta cualquier configuración insegura fuera de `development`/`test`:

- `JWT_SECRET` ausente o con menos de 32 caracteres.
- `COOKIE_SECURE` distinto de `true`.
- `CORS_ORIGINS` vacío o con orígenes que no empiecen por `https://`.
- `FRONTEND_BASE_URL` que no empiece por `https://`.
- `ANTIVIRUS_PROVIDER=disabled`.
- `STORAGE_PROVIDER=local` (exige `s3` con `S3_BUCKET`, `S3_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`).
- `SMTP_HOST` vacío.
- `QDRANT_URL` sin `https://` o sin `QDRANT_API_KEY`.
- **`EMBEDDING_PROVIDER=hashing` prohibido tajantemente en staging y producción** (`ValueError: EMBEDDING_PROVIDER=hashing is for development only`).
- `RLS_ENFORCED=true` sin `DATABASE_SYSTEM_URL`.
- `BILLING_LIVE_ENABLED=true` con `BILLING_PROVIDER=sandbox` o sin el secreto de webhooks (`MERCADOPAGO_WEBHOOK_SECRET` o `BILLING_WEBHOOK_SECRET`) y la credencial del proveedor activo.

---

## 2. Aprovisionamiento verificable de modelos locales (`/opt/models/`)

En producción los contenedores `api` y `worker` montan el volumen `models` en `/opt/models` en modo **solo lectura (`:ro`)** y ejecutan con `EMBEDDING_LOCAL_FILES_ONLY=true`.

Antes de levantar los servicios, aprovisionar y verificar los modelos ONNX con [`backend/scripts/fetch_models.py`](../backend/scripts/fetch_models.py):

```bash
# 1. Descargar modelos, limpiar temporales, verificar espacio >= 500 MB, probar carga offline y generar models_manifest.json (SHA-256)
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
  -e EMBEDDING_LOCAL_FILES_ONLY=false \
  -v docmind_models:/opt/models:rw \
  api python scripts/fetch_models.py --min-free-mb 500

# 2. Verificar en cualquier momento el manifiesto SHA-256 sin tocar la red
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
  api python scripts/fetch_models.py --verify-only
```

Los dos pasos comprueban los archivos del modelo contra `backend/models.lock.json`. Además, la API y el worker vuelven a comprobar el modelo de embeddings la primera vez que lo cargan en cada proceso, según `MODEL_LOCK_POLICY`: `warn` (por defecto) deja un error en el log si no coincide, `enforce` no carga el embedder y `off` no comprueba. Cuando `--verify-only` pase en el entorno, conviene poner `MODEL_LOCK_POLICY=enforce`. La comprobación mira la carpeta `EMBEDDING_CACHE_DIR` o, si no está definida, la que usaría fastembed (`FASTEMBED_CACHE_PATH` o `fastembed_cache` en la carpeta temporal del sistema). Un `models.lock.json` que no se puede leer cuenta como no coincidente: con `warn` el embedder carga igual y queda el error en el log. Con `EMBEDDING_LOCAL_FILES_ONLY=false` y la caché vacía, el modelo se descarga primero y se comprueba justo después; con `enforce`, si lo descargado no coincide, el embedder no queda disponible. Los archivos que no coinciden quedan en disco (no se borran desde un proceso que comparte la caché) y el error dice qué carpeta borrar antes de volver a correr `scripts/fetch_models.py`. Con `EMBEDDING_LOCAL_FILES_ONLY=false` y una revisión vieja ya en la caché, la comprobación corre antes de cargar y `enforce` falla aunque una descarga lo arreglaría: borra esa carpeta y reinicia, o corre `fetch_models.py`.

---

## 3. Gestión y rotación de `CONVERSATION_ENCRYPTION_KEY`

Las conversaciones (`/api/v1/conversations`) se cifran por turno con **AES-256-GCM** y clave derivada por organización mediante **HKDF-SHA256** ([`backend/app/conversations.py`](../backend/app/conversations.py)).

### Generación inicial
```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### Rotación planificada sin pérdida de historial (`CONVERSATION_PREVIOUS_ENCRYPTION_KEY`)
1. Generar una nueva clave primaria y mover la clave anterior a `CONVERSATION_PREVIOUS_ENCRYPTION_KEY`:
   ```env
   CONVERSATION_ENCRYPTION_KEY=<nueva-clave>
   CONVERSATION_PREVCRYPTION_KEY_LEGACY=... # usar CONVERSATION_PREVIOUS_ENCRYPTION_KEY=<clave-anterior>
   ```
2. Mientras `CONVERSATION_PREVIOUS_ENCRYPTION_KEY` esté definida:
   - Todo turno nuevo se cifra con `CONVERSATION_ENCRYPTION_KEY`.
   - `open_turn()` intenta abrir primero con la clave actual y, si recibe `InvalidTag`, abre con `CONVERSATION_PREVIOUS_ENCRYPTION_KEY`.
3. Para recifrar los turnos históricos en base de datos y retirar la clave antigua, usar `conversations.reencrypt_turn(organization_id, conversation_id, seq, role, payload)` en una ventana de mantenimiento y luego vaciar `CONVERSATION_PREVIOUS_ENCRYPTION_KEY`.

---

## 4. Secuencia paso a paso de despliegue en Staging / Producción

```bash
# Paso 1: Crear roles RLS en PostgreSQL (una sola vez como superusuario)
psql "$ADMIN_DATABASE_URL" -f docs/rls/roles.sql

# Paso 2: Aprovisionar y verificar modelos ONNX en el volumen compartido
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
  -e EMBEDDING_LOCAL_FILES_ONLY=false \
  -v docmind_models:/opt/models:rw \
  api python scripts/fetch_models.py

# Paso 3: Levantar stack de producción (ejecuta migraciones 0001..0012 automáticamente)
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile backup --profile observability up -d --build --wait

# Paso 4: Ejecutar prueba de humo de ciclo completo contra staging
cd backend
python scripts/staging_smoke.py --base-url https://staging.tu-dominio.cl --lifecycle
```
