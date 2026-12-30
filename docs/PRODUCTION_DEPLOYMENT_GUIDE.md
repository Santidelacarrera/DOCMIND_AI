# Guía de Despliegue en Staging y Producción

> **Estado:** los archivos de Compose, las validaciones de arranque de [`backend/app/core.py`](../backend/app/core.py) y [`backend/scripts/fetch_models.py`](../backend/scripts/fetch_models.py) están en el repositorio. El CI valida la sintaxis de [`docker-compose.yml`](../docker-compose.yml) con [`docker-compose.prod.yml`](../docker-compose.prod.yml), construye las imágenes y levanta el stack de desarrollo. **Pendiente:** el stack de producción completo no se ha levantado todavía (ver [DEPLOYMENT.md](DEPLOYMENT.md), «No verificado»). Lo que falta para salir, y quién lo hace, está en [PRODUCTION_CHECKLIST.md](PRODUCTION_CHECKLIST.md).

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
- `QDRANT_URL` sin `https://` o sin `QDRANT_API_KEY`. El servicio `qdrant` incluido en Compose habla http, así que no sirve para staging ni producción: usa un Qdrant gestionado, o uno propio detrás de TLS y con clave. Con `QDRANT_URL` vacío el sistema arranca sin índice vectorial y `/ask` responde 503.
- **`EMBEDDING_PROVIDER=hashing` prohibido tajantemente en staging y producción** (`ValueError: EMBEDDING_PROVIDER=hashing is for development only`).
- `RLS_ENFORCED=true` sin `DATABASE_SYSTEM_URL`.
- `BILLING_LIVE_ENABLED=true` con `BILLING_PROVIDER=sandbox` o sin el secreto de webhooks (`MERCADOPAGO_WEBHOOK_SECRET` o `BILLING_WEBHOOK_SECRET`) y la credencial del proveedor activo.

---

## 2. Aprovisionamiento verificable de modelos locales (`/opt/models/`)

En producción los contenedores `api` y `worker` montan el volumen `models` en `/opt/models` en modo **solo lectura (`:ro`)** y ejecutan con `EMBEDDING_LOCAL_FILES_ONLY=true`.

El overlay necesita Docker Compose 2.24.4 o posterior (`docker compose version`): usa `!override` para que producción ejecute el código de la imagen y no la carpeta `./backend` del servidor.

Antes de levantar los servicios, aprovisionar y verificar los modelos ONNX con [`backend/scripts/fetch_models.py`](../backend/scripts/fetch_models.py):

```bash
# 1. Descargar modelos, limpiar temporales, verificar espacio >= 500 MB, probar carga offline y generar models_manifest.json (SHA-256)
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
  -e EMBEDDING_LOCAL_FILES_ONLY=false \
  -v docmind_models:/opt/models:rw \
  --no-deps api python scripts/fetch_models.py --min-free-mb 500

# 2. Verificar en cualquier momento el manifiesto SHA-256 sin tocar la red
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
  --no-deps api python scripts/fetch_models.py --verify-only
```

`--no-deps` evita que el comando arranque la base, el antivirus y las migraciones. `docmind_models` es el volumen `models` con el nombre del proyecto de Compose delante: vale para un proyecto llamado `docmind`. Compose usa por defecto el nombre de la carpeta, así que comprueba el tuyo con `docker volume ls`, o fija `COMPOSE_PROJECT_NAME=docmind` en todos los comandos.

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
   CONVERSATION_PREVIOUS_ENCRYPTION_KEY=<clave-anterior>
   ```
2. Mientras `CONVERSATION_PREVIOUS_ENCRYPTION_KEY` esté definida:
   - Todo turno nuevo se cifra con `CONVERSATION_ENCRYPTION_KEY`.
   - `open_turn()` intenta abrir primero con la clave actual y, si recibe `InvalidTag`, abre con `CONVERSATION_PREVIOUS_ENCRYPTION_KEY`.
3. Para recifrar los turnos históricos en base de datos y retirar la clave antigua, usar `conversations.reencrypt_turn(organization_id, conversation_id, seq, role, payload)` en una ventana de mantenimiento y luego vaciar `CONVERSATION_PREVIOUS_ENCRYPTION_KEY`.

---

## 4. Secuencia paso a paso de despliegue en Staging / Producción

```bash
# Paso 1: Aprovisionar y verificar modelos ONNX en el volumen compartido (ver sección 2)
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
  -e EMBEDDING_LOCAL_FILES_ONLY=false \
  -v docmind_models:/opt/models:rw \
  --no-deps api python scripts/fetch_models.py

# Paso 2: Levantar el stack. El servicio `migrate` aplica antes todas las migraciones pendientes
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile backup --profile observability up -d --build --wait

# Paso 3: Ejecutar prueba de humo de ciclo completo contra staging
cd backend
python scripts/staging_smoke.py --base-url https://staging.tu-dominio.cl --lifecycle
```

Row-Level Security se activa después y aparte, con su chequeo previo: [rls/ACTIVATION_RAILWAY.md](rls/ACTIVATION_RAILWAY.md) (los roles de `rls/roles.sql` se crean con la conexión del dueño de las tablas).

### Migraciones

El servicio `migrate` corre `alembic upgrade head` una vez y termina; `api`, `worker` y `scheduler` no arrancan hasta que termina bien. Si falla, el stack no sube: mira `docker compose -f docker-compose.yml -f docker-compose.prod.yml logs migrate`. En `backend/alembic/versions` hay 26 migraciones al 2026-12-30 (`0001` a `0026`).

Con RLS activa, `DATABASE_URL` es `docmind_app`, que no puede cambiar el esquema: define `MIGRATION_DATABASE_URL` con la conexión del dueño de las tablas. Compose la entrega solo a `migrate` y la deja vacía en `api`, `worker` y `scheduler`. Sin ella, `migrate` usa `DATABASE_URL`.

### Antivirus

El servicio `clamav` (imagen oficial `clamav/clamav`, versión fija) baja las firmas la primera vez, las guarda en el volumen `clamav_data` y las actualiza a diario, así que necesita salida a internet. Necesita también 3 a 4 GB de memoria. El primer arranque tarda varios minutos, y `up --wait` espera a que esté sano. Mientras no responde, las subidas se rechazan con 503 `ANTIVIRUS_UNAVAILABLE` y el resto funciona. El overlay fija `ANTIVIRUS_PROVIDER=clamav`; para usar otro clamd, define `CLAMAV_HOST` y `CLAMAV_PORT`.

### Documentos escaneados en español

La imagen del backend trae Tesseract con español e inglés y lee con `OCR_LANGUAGES=spa+eng`. Una variable `OCR_LANGUAGES` del entorno la reemplaza: **si tu `.env` o tu plataforma ya tiene `OCR_LANGUAGES=eng`, cámbiala o bórrala**, o los escaneados se seguirán leyendo solo en inglés. Un idioma que no está instalado hace fallar el documento con `OCR_LANGUAGE_MISSING`, y el log del worker dice cuál falta.
