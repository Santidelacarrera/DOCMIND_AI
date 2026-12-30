# Instalación (DOCMIND AI 1.0)

Probado localmente en Windows 11 + Python 3.12.10 + Node.js 24, y diseñado para ejecutarse con Docker Compose en Linux (CI). El stack de desarrollo funciona con adaptadores locales sin cuentas ni cobros externos.

## Opción A — Stack completo con Docker (recomendada)

Requisitos: Docker Engine con Compose v2, al menos 4 GB de RAM libres, puertos 3000 y 8000 libres.

```bash
git clone https://github.com/Santidelacarrera/DOCMIND_AI.git
cd DOCMIND_AI
cp .env.example .env
docker compose up --build --wait
```

Levanta `db` (PostgreSQL 17), `redis`, `qdrant`, `api` (al arrancar aplica todas las migraciones pendientes de `backend/alembic/versions`; 26 al 2026-12-30), `worker`, `scheduler` (Celery beat) y `web`.

La imagen del backend lee escaneados en español e inglés (`OCR_LANGUAGES=spa+eng`). Si vienes de una versión anterior, cambia `OCR_LANGUAGES=eng` por `spa+eng` en tu `.env` y vuelve a construir con `docker compose build`.

Comprobación de extremo a extremo (dos organizaciones, subida, procesamiento, extracción, exportación, aislamiento, consulta con cita en DocMind Assistant y eliminación):

```bash
pip install httpx
python backend/scripts/staging_smoke.py --base-url http://localhost:8000 --acceptance
```

Debe terminar sin errores. Después: <http://localhost:3000>, crear cuenta (contraseña ≥ 12 caracteres), crear un proyecto, subir documentos, revisar campos y consultar en **Asistente** (`/assistant`).

Opcional, observabilidad: `docker compose --profile observability up -d` (Prometheus :9090, Grafana :3001, OTel collector :4318).

## Opción B — Solo backend, sin Docker

Requisitos: Python 3.12. Opcional: `tesseract-ocr`, `tesseract-ocr-spa` y `poppler-utils` (PDF escaneados; para leer en español, `OCR_LANGUAGES=spa+eng`, porque sin la variable se usa solo inglés), `redis-server` (pruebas de cola).

```bash
cd backend
python -m venv .venv && . .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
alembic upgrade head
pytest --ignore=tests/test_docker_integration.py -q  # SQLite y dobles en memoria
python -m app.ingestion.demo                         # demo offline: 10/10 citas correctas
```

## Opción C — Frontend en local contra la API

```bash
cd frontend
npm ci
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

## Modelos de embeddings

Por defecto el stack usa `EMBEDDING_PROVIDER=hashing` (léxico, sin descargas). Para respuestas semánticas en español:

```bash
pip install -e '.[embeddings]'
# en .env: EMBEDDING_PROVIDER=local, EMBEDDING_LOCAL_FILES_ONLY=false la primera vez (descarga ~120 MB)
```

El modelo por defecto es `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. Cambiar de modelo sobre un índice existente se rechaza (`EMBEDDING_MODEL_MISMATCH`): reindexar o mantener el modelo anterior. Ver [ENVIRONMENT.md](ENVIRONMENT.md).

## Producción

Con `docker-compose.prod.yml` las migraciones las aplica el servicio `migrate`, no `api`, y el antivirus lo pone el servicio `clamav`. No uses `docker-compose.yml` tal cual: ver [DEPLOYMENT.md](DEPLOYMENT.md), [STAGING.md](STAGING.md) y [PRODUCTION_CHECKLIST.md](PRODUCTION_CHECKLIST.md).
