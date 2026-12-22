# Pruebas

Qué se prueba, cómo ejecutarlo y qué no se omite en CI. Resultados de referencia del 2026-11-10.

| Capa | Comando (desde `backend/` salvo indicación) | Qué cubre |
|---|---|---|
| Estático | `ruff check .` · `mypy app` · `bandit -r app -ll` | Estilo, tipos estrictos, seguridad |
| Backend | `pytest --cov=app` | API, autenticación, aislamiento multi-tenant ruta a ruta, subidas, worker, reintentos, exportaciones, RAG, RUT, OCR por palabra. SQLite y dobles en memoria |
| Backend en PostgreSQL | `TEST_DATABASE_URL=postgresql+psycopg://… pytest` | Lo mismo con bloqueos de fila reales y las **políticas RLS** (`tests/test_rls_policies.py`, solo PostgreSQL) |
| Backend con RLS forzado | `TEST_DATABASE_URL=… TEST_RLS_ENFORCED=1 pytest` (el usuario de la URL debe poder crear roles) | La suite completa con la app conectada como `docmind_app`: cada consulta pasa por las políticas (`tests/test_rls_phase3.py`) |
| Alertas | `promtool check rules alerts.yml` · `promtool test rules alerts_test.yml` (en `deploy/prometheus/`) | Sintaxis y disparo de las reglas (incl. latencia de procesamiento y costo) |
| DocMind Assistant y costos | `pytest tests/test_docmind_assistant.py` | 10 herramientas ORM, citas reales, abstención, SSE, confirmaciones humanas y presupuesto USD |
| Multimodalidad (voz y adjuntos) | `pytest tests/test_multimodal_assistant.py` | Validación binaria de audio, retención cero, TTS sobre turno verificado, adjuntos chat y flag tiempo real |
| Producto y analítica | `pytest tests/test_product_enhancements.py` | `/dashboard/summary` SQL 14 días, papelera `include_deleted` + restauración e historial de versiones |
| Seguridad empresarial | `pytest tests/test_enterprise_security.py` | Recuperación de contraseña, revocación de sesiones, cambio de clave y MFA TOTP |
| Cola real | `pytest tests/test_celery_redis.py` | Celery + Redis reales; requiere `redis-server` |
| Calidad de extracción | `python -m app.evaluation --min-f1 0.89` | P/R/F1 por campo (incluye documentos chilenos), CER del OCR, atribución de errores |
| Calidad RAG | `python -m app.evaluation.rag --corpus extended --retrieval hybrid --answer-mode generative --min-citation-accuracy 1.0 --min-abstention-accuracy 1.0` | Recall@k, MRR, NDCG, exactitud de citas, fidelidad, abstención y 0 fugas cross-tenant |
| Calidad RAG semántica | `EMBEDDING_CACHE_DIR=… python -m app.evaluation.rag --embedder local --min-recall-at-5 1.0 --min-citation-accuracy 1.0 --min-abstention-accuracy 1.0` (y con `--corpus extended --retrieval hybrid`) | El embedder de producción (`EMBEDDING_MODEL`) sobre las mismas preguntas, paráfrasis incluidas; en CI el modelo se descarga una vez con `scripts/fetch_models.py` y queda en caché |
| Demo | `python -m app.ingestion.demo` | 10/10 citas correctas, sin red |
| Frontend (`frontend/`) | `npm run lint` · `npm run typecheck` · `npm run build` · `npm audit --omit=dev` | ESLint 9, TypeScript estricto, 22 rutas App Router |
| Unitarios del frontend (`frontend/`) | `npm run test:unit` | Formateadores es-CL, validación de RUT y cliente de API (CSRF, cookies, cabeceras, rutas que salen del host), con el runner de Node y sin dependencias nuevas. Necesita Node 22.18 o posterior (o 23.6+), que quita los tipos de TypeScript sin flags; CI usa Node 24 y la imagen Node 25 (`engines` en `package.json`; `engine-strict=true` en `frontend/.npmrc` hace que `npm ci` falle con otra versión) |
| Navegador (`frontend/`) | `npm run test:e2e` con el stack levantado | Flujos E2E en `es-CL` y viewport móvil `375px` |
| Aceptación en staging | `python backend/scripts/staging_smoke.py --base-url … --acceptance` | Ciclo 2 organizaciones (registro, carga, revisión, asistente, citas, borrado y aislamiento) |
| Perfiles de carga | `python backend/scripts/load_smoke.py --profile 10|50|100` y `ask_load_smoke.py --profile 10|50|100` | Medición de p50/p95 bajo 10, 50 y 100 hilos concurrentes |

## Configuración de arranque

`tests/test_env_example.py` carga el `.env.example` publicado: el quick start de Docker y el job e2e arrancan de él. Un valor que la configuración no acepte haría salir el contenedor de la API al arrancar (pasó en el PR #69).

## Lo que no se omite en CI

Las pruebas que necesitan `tesseract`, `pdftoppm` o `redis-server` se omiten **en local** si faltan, pero **nunca con `CI=true`** (`tests/_tools.py`): allí la falta de la herramienta hace fallar la ejecución.

## Compuertas de CI (`.github/workflows/ci.yml`)

Backend (SQLite + cobertura ≥ 75 %), backend en PostgreSQL 17, backend en PostgreSQL 17 como `docmind_app` (RLS), compuerta de extracción, compuerta RAG, bandit, pip-audit, frontend (lint, tipos, build, npm audit), reglas de alerta (promtool), build de Docker, e2e Playwright contra el stack Compose, CodeQL.

## Últimos resultados

| Prueba | Resultado |
|---|---|
| Backend SQLite (Windows, Python 3.12) | ver el PR de esta rama |
| RLS en PostgreSQL 17, como rol sin privilegios | 47/47 |
| Evaluación RAG, embedder multilingüe | 28/28 correctas, abstención 1,0, 0 fugas |
| Evaluación de extracción (Tesseract 5.5) | micro F1 93,0 %, captura de errores 100 %, 0 errores silenciosos |
| Playwright contra el stack | 8/8 |
