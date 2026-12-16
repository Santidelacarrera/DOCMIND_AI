# Informe Final de Auditoría y Preparación Comercial — DOCMIND AI 1.0

Fecha de auditoría final: **2026-12-16** · Rama auditada: `feat/docmind-1.0-enterprise` (partiendo de `main` @ `a39a697`)

---

## 1. Resumen ejecutivo del estado de DOCMIND AI

DOCMIND AI ha pasado de una base con módulos aislados y discrepancias de contrato a una plataforma SaaS multiempresa coherente en arquitectura, seguridad base, interfaz web, agente documental con verificación de citas, multimodalidad por turnos, gestión comercial y documentación técnica actualizada.

Al mismo tiempo, **no está validado aún para operación comercial en producción abierta** porque las pruebas ejecutadas en esta máquina corrieron sin servicios externos de pago ni demonio Docker activo: la suite local valida el comportamiento de backend y frontend con SQLite, dobles en memoria (`FakeRedis`, `FakeOCR`, `HashingEmbedder`, `LLM_PROVIDER=mock`, `AUDIO_PROVIDER=mock`, `BILLING_PROVIDER=sandbox`, Qdrant `:memory:`), análisis estático y compilación de producción Next.js.

**Veredicto honesto de madurez:**
- **Desarrollo local y pruebas automatizadas offline:** sólido y reproducible (**738 passed, 82 skipped, 0 failed**, cobertura **85,26 %**, `ruff`/`mypy`/`bandit`/`pip-audit`/`npm audit` limpios, build frontend de **22 rutas** limpio y **0** discrepancias OpenAPI ↔ Frontend).
- **Entorno staging remoto y validación real con clientes piloto:** **bloqueado hasta ejecución externa** (requiere infraestructura gestionada PostgreSQL 17 + RLS activado, Redis TLS, Qdrant servidor, S3 + KMS, ClamAV daemon, SMTP, credenciales LLM/audio de pago, documentos reales anonimizados, pasarelas reales con `BILLING_LIVE_ENABLED=false -> true` cuando se autorice y revisión legal en Chile).

---

## 2. Resultado de la auditoría punto por punto del PROMPT MAESTRO

Clasificación estricta utilizada:
- **COMPLETADO Y VERIFICADO:** implementado en código y comprobado con pruebas automatizadas o evaluación funcional reproducible tras los últimos cambios.
- **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL:** existe la implementación y pasó pruebas unitarias/mocks o compilación, pero requiere infraestructura real, binarios externos, credenciales comerciales o revisión profesional externa para darlo por validado en producción.
- **PARCIALMENTE IMPLEMENTADO:** funciona una parte del alcance y quedan capacidades secundarias desactivadas o diferidas explícitamente.
- **PENDIENTE:** no implementado aún.

| # | Requisito del PROMPT MAESTRO | Estado final | Qué se encontró / Archivos involucrados | Pruebas ejecutadas y resultado | Qué falta para cerrarlo |
|---|---|---|---|---|---|
| 1 | **Fase A:** Auditoría, rama independiente, línea base y deuda técnica | **COMPLETADO Y VERIFICADO** | Rama `feat/docmind-1.0-enterprise`, [`MASTER_IMPLEMENTATION_PLAN.md`](MASTER_IMPLEMENTATION_PLAN.md), corrección de `mypy` en `privacy.py` y stubs en [`conftest.py`](../backend/tests/conftest.py) | `pytest`, `ruff`, `mypy`, `bandit` verdes tras cierre final | Merge controlado a `main` tras revisión del propietario |
| 2 | **UX/UI Sistema de diseño y rediseño `es-CL` (25 vistas / 22 rutas App Router)** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | Sistema *Archival Precision* en [`styles.css`](../frontend/app/styles.css), [`ui.tsx`](../frontend/app/components/ui.tsx), [`format.ts`](../frontend/app/lib/format.ts) (CLP/RUT/fechas `es-CL`) y **22 rutas** incluyendo `/dashboard`, `/documents`, `/documents/[id]`, `/assistant`, `/review`, `/projects`, `/audit`, `/settings`, `/billing`, `/forgot-password`, etc. | `npm run lint`, `npm run typecheck`, `npm run build` (**22/22 rutas**, exit 0); contrato API 100 % validado | Reejecutar `npm run test:e2e` (Playwright) contra Docker Compose levantado en entorno con Docker activo |
| 3 | **Dashboard principal con métricas reales** | **COMPLETADO Y VERIFICADO** | `GET /api/v1/dashboard/summary` en [`admin.py`](../backend/app/routers/admin.py) y [`dashboard/page.tsx`](../frontend/app/dashboard/page.tsx) (conteos SQL, serie diaria 14 días, gasto IA MTD, cuotas reales) | Cubierto por `test_product_enhancements.py` y compilado en `next build` | Medir rendimiento de consultas con decenas de miles de filas en PostgreSQL real |
| 4 | **Visor documental mejorado** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`documents/[id]/page.tsx`](../frontend/app/documents/%5Bid%5D/page.tsx): vista partida, paginación, búsqueda de texto, resaltado `<mark>`, pestañas Campos/Entidades/Resumen/Versiones, salto por URL `?page=` | Tipado y build Next.js OK; descarga/campos probados en API | Word (`.docx`) no tiene previsualización visual nativa (se lee texto extraído y se descarga original); falta E2E visual en vivo |
| 5 | **DocMind Assistant: recuperación híbrida, citas por afirmación, abstención y contradicciones** | **COMPLETADO Y VERIFICADO** | [`backend/app/agent/orchestrator.py`](../backend/app/agent/orchestrator.py), [`rag/`](../backend/app/rag/), [`routers/assistant.py`](../backend/app/routers/assistant.py): citas con `document_id`, `document`, `document_version`, `document_url`, `page`, `chunk_index`, `excerpt`; detección de contradicciones y abstención | `test_docmind_assistant.py` (5/5 OK) + `app.evaluation.rag` base (`0,95` recall@5, `1,0` abstención, `0` fugas) y extendido híbrido generativo (`1,0` en cita/abstención/conflictos, `0` fugas, `0` inyecciones) | Calibrar y medir con `LLM_PROVIDER=vertex`/`openai` real y documentos reales anonimizados |
| 6 | **DocMind Assistant: 10 herramientas internas y confirmaciones humanas** | **COMPLETADO Y VERIFICADO** | [`agent/tools.py`](../backend/app/agent/tools.py) (solo ORM, sin SQL libre), `AgentPendingAction` (`0015`) para acciones destructivas, SSE streaming y cancelación (`AbortController`) en `/assistant` | Probado en `test_docmind_assistant.py` (herramientas de montos/estado, SSE stream, confirmación/replay `409`) | — |
| 7 | **Memoria conversacional segura y aislamiento por turno** | **COMPLETADO Y VERIFICADO** | [`conversations.py`](../backend/app/conversations.py) (AES-256-GCM + HKDF), revalidación de permisos en cada turno (`orchestrator.py`) y redacción al borrar documentos fuente | Probado en `test_docmind_assistant.py` (turno 2 tras eliminar `doc1` se abstiene limpiamente) y `test_conversations` | Validar bajo `TEST_RLS_ENFORCED=1` en PostgreSQL 17 real |
| 8 | **Defensas del agente contra prompt injection** | **COMPLETADO Y VERIFICADO** | `detect_prompt_injection`, bloqueo de `propose_delete` ante patrones de inyección en `orchestrator.py`, exclusión de chunks inyectados (`rag/safety.py`) y redacción de secretos en salida | Probado en `test_docmind_assistant.py` y `app.evaluation.rag` (`injection_documents_used=0`) | Ampliar pruebas adversarias con un LLM real externo habilitado |
| 9 | **Multimodalidad: voz por turnos (STT/TTS), adjuntos y retención cero** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`multimodal/audio.py`](../backend/app/multimodal/audio.py), [`routers/multimodal.py`](../backend/app/routers/multimodal.py), UI en `/assistant` (micrófono, transcripción editable, TTS con volumen/pausa/interrupción, adjuntos PDF/Word/imagen); magic bytes y límites; `voice_audio_retained=False` | `test_multimodal_assistant.py` con `MockAudioAdapter` OK; `OpenAIAudioAdapter` falla cerrado sin API key | Probar `OpenAIAudioAdapter` contra Whisper/TTS real con clave autorizada; validar captura de audio real en navegadores |
| 10 | **Voz bidireccional en tiempo real (WebRTC / WebSocket)** | **PARCIALMENTE IMPLEMENTADO** | Desactivada deliberadamente tras feature flag `FEATURE_REALTIME_VOICE_ENABLED=false` (priorizado modo por turnos fiable para v1.0; diferido a v1.1) | Validación de flag desactivado en pruebas multimodales | Diseñar e implementar pasarela WebRTC/WebSocket en DOCMIND AI 1.1 si los pilotos la demandan |
| 11 | **Control de costos e IA por organización/modelo/audio** | **COMPLETADO Y VERIFICADO** | [`agent/cost.py`](../backend/app/agent/cost.py), `AiUsageEvent` (`0015`), presupuesto `AI_MONTHLY_BUDGET_USD` (`402 AI_BUDGET_EXCEEDED`), tarifas configurables `AI_PRICING_JSON` | Probado en `test_docmind_assistant.py` y `test_multimodal_assistant.py` | Ajustar tarifas vigentes al contratar proveedor LLM/audio real |
| 12 | **Gestión documental (multiformato, versiones, duplicados, papelera, retención)** | **COMPLETADO Y VERIFICADO** | [`formats.py`](../backend/app/ingestion/formats.py), [`documents.py`](../backend/app/routers/documents.py) (`include_deleted`, `restore`, `versions`), [`retention.py`](../backend/app/retention.py) | `test_multiformat_ingestion.py`, `test_product_enhancements.py`, `test_retention.py` en verde | — |
| 13 | **OCR y extracción chilena (RUT, DTE, tablas, confianza por palabra)** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`ocr.py`](../backend/app/ocr.py), [`rut.py`](../backend/app/rut.py) (módulo 11), `dte_cl`, `OCR_WORD_REVIEW_THRESHOLD=0.60` | Probado con `FakeOCR` en `pytest` local (`82 skipped` incluyen pruebas de OCR real por ausencia de `tesseract`/`pdftoppm` en Windows) | Ejecutar pruebas de OCR real en contenedor Linux / CI y medir con facturas reales anonimizadas |
| 14 | **Revisión humana, esquemas JSON versionados e inteligencia documental** | **COMPLETADO Y VERIFICADO** | [`schemas.py`](../backend/app/routers/schemas.py), [`intelligence.py`](../backend/app/intelligence.py), [`review/page.tsx`](../frontend/app/review/page.tsx), [`intelligence/page.tsx`](../frontend/app/intelligence/page.tsx) | `test_intelligence_and_saas.py`, `test_review_workflow.py`, `test_mandatory_review.py` en verde | — |
| 15 | **Seguridad empresarial: Argon2id, JWT/versionado, CSRF, TOTP MFA, password reset** | **COMPLETADO Y VERIFICADO** | [`security.py`](../backend/app/security.py), [`mfa.py`](../backend/app/mfa.py), [`routers/auth.py`](../backend/app/routers/auth.py), `PasswordResetToken` (`0015`) | `test_enterprise_security.py`, `test_csrf.py` y suite completa en verde | Evaluación externa / pentesting antes de salida pública |
| 16 | **Aislamiento multiempresa + RLS en PostgreSQL** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`rls.py`](../backend/app/rls.py) y migraciones `0009`..`0015`, filtro `tenant_id`/`project_id` previo en Qdrant, aislamiento API | Probado en SQLite local y matriz de autorización (`107` rutas); `TEST_RLS_ENFORCED=1` omitido localmente sin PostgreSQL 17 | Ejecutar job `backend-postgres-rls` en CI y validar sobre staging PostgreSQL 17 real como rol `docmind_app` |
| 17 | **Protección de archivos y ClamAV** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | Magic bytes, zip-bomb, bloqueo de macros/JS, fallo cerrado `ANTIVIRUS_PROVIDER=clamav` en staging/prod ([`validation.py`](../backend/app/validation.py), [`antivirus.py`](../backend/app/antivirus.py)) | Unitarias (`test_ingestion.py`, `test_hardening_audit.py`) pasan; `test_clamav_refuses_the_eicar_pattern...` omitida sin daemon local | Levantar servicio `clamav` real en staging y verificar escaneo EICAR en vivo |
| 18 | **Cifrado en reposo S3 + KMS, SMTP TLS y backups cifrados** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`storage.py`](../backend/app/storage.py) (S3/KMS), [`notifications.py`](../backend/app/notifications.py) (SMTP), [`pg_backup.sh`](../deploy/backup/pg_backup.sh) | Probado localmente con `LocalStorageProvider`, `moto`/`Fake` y validación previa; pruebas live omitidas sin cuentas | Provisionar bucket privado + KMS + SMTP real + validar restauración en servidor staging |
| 19 | **CI/CD hardening (ruff, mypy, bandit, pip-audit, npm audit, CodeQL)** | **COMPLETADO Y VERIFICADO** | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml), `codeql.yml` | Localmente: `ruff`, `mypy`, `bandit`, `pip-audit`, `npm audit --omit=dev`, `eslint`, `tsc`, `next build` todos `exit 0` | Verificar ejecución del pipeline completo en GitHub Actions tras push de la rama |
| 20 | **Privacidad y cumplimiento legal Chile (Ley 19.628 / 21.719 / 21.855 -> 15 oct 2027)** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`routers/privacy.py`](../backend/app/routers/privacy.py), [`PRIVACY.md`](PRIVACY.md), [`PRIVACY_COMPLIANCE_CL_21719.md`](PRIVACY_COMPLIANCE_CL_21719.md), [`TERMS_OF_SERVICE_DRAFT_CL.md`](TERMS_OF_SERVICE_DRAFT_CL.md), [`DPA_TEMPLATE_CL_21719.md`](DPA_TEMPLATE_CL_21719.md), [`BREACH_RESPONSE_PLAYBOOK_CL_21719.md`](BREACH_RESPONSE_PLAYBOOK_CL_21719.md), [`SUBPROCESSORS.md`](SUBPROCESSORS.md) | `test_privacy_ley21719.py` valida `effective_date="2027-10-15"` y `legal_certification=False` | Revisión formal obligatoria por abogado chileno y definición de titularidad comercial en `LICENSE` |
| 21 | **Facturación SaaS, planes y pasarelas (Stripe / Mercado Pago / Transbank / Sandbox)** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`plans.py`](../backend/app/plans.py), [`billing_providers.py`](../backend/app/billing_providers.py), [`routers/billing.py`](../backend/app/routers/billing.py), [`billing/page.tsx`](../frontend/app/billing/page.tsx) | Probado en `sandbox` y mocks HTTP (`402 QUOTA_EXCEEDED`, dunning, HMAC webhooks, idempotencia); cobros reales desactivados (`BILLING_LIVE_ENABLED=false`) | Aprobar tarifas finales y configurar cuentas comerciales Stripe / Mercado Pago / Transbank en staging |
| 22 | **Operación, carga (`10/50/100`), Prometheus y pilotos (3 organizaciones)** | **IMPLEMENTADO, PENDIENTE DE VALIDACIÓN REAL** | [`staging_smoke.py`](../backend/scripts/staging_smoke.py) (`--acceptance`), [`load_smoke.py`](../backend/scripts/load_smoke.py), [`ask_load_smoke.py`](../backend/scripts/ask_load_smoke.py), [`alerts.yml`](../deploy/prometheus/alerts.yml), [`OPERATIONS.md`](OPERATIONS.md), [`PILOT.md`](PILOT.md) | Scripts sin errores `ruff`, alertas sintácticamente en repo; **no ejecutados aún contra servidor staging vivo** | Desplegar staging real, ejecutar `--acceptance`, `--profile 10/50/100`, validar Alertmanager y firmar acuerdos para los 3 pilotos |
| 23 | **SSO empresarial OIDC / SAML** | **PENDIENTE** (diferido con fundamento a v1.1) | Evaluado y planificado en [`DOCMIND_ROADMAP.md`](DOCMIND_ROADMAP.md) para planes Business/Enterprise tras validación de pilotos | — | Implementar adaptador OIDC (Google Workspace / Microsoft Entra ID) en DOCMIND AI 1.1 |

---

## 3. Cambios y correcciones realizados (incluyendo hallazgos del PROMPT FINAL)

Además del trabajo acumulado de las Fases A–H, la auditoría final del código detectó y corrigió los siguientes problemas reales:

1. **Bug de contrato API en facturación ([`frontend/app/billing/page.tsx`](../frontend/app/billing/page.tsx)):**
   - El endpoint `GET /api/v1/billing/providers` exige `organization_id` como parámetro query requerido, pero la UI lo llamaba sin dicho parámetro (`422` en ejecución real). Corregido a `/api/v1/billing/providers?organization_id=${orgId}`, dejando **0 discrepancias** en las 115 llamadas del frontend contra las 100 rutas `/api/v1/*` del esquema OpenAPI.
2. **Enriquecimiento obligatorio de citas y endurecimiento del agente ([`backend/app/agent/orchestrator.py`](../backend/app/agent/orchestrator.py)):**
   - Añadido `document_version` (consultado por lote en `DocumentVersion` con filtro estricto de organización) y `document_url` (`/documents/{id}?page={page}`) en cada cita devuelta por `DocMind Assistant`.
   - Bloqueada la activación de `propose_delete` (`AgentPendingAction`) cuando `detect_prompt_injection(question)` detecta patrones maliciosos.
   - Endurecida la compuerta de verificación en modo `generative`: usa `cfg.ask_generation_threshold` y no anexa texto generado sin afirmaciones verificadas.
   - Corregido el conflicto de inferencia de tipos en `mypy` (`ver_rows`).
3. **Visualización de versión y URL en citas ([`frontend/app/assistant/page.tsx`](../frontend/app/assistant/page.tsx)):**
   - Actualizado el tipo `Citation` y el renderizado para mostrar `· v{document_version}` y navegar mediante `document_url`.
4. **Cobertura de pruebas del asistente ampliada ([`backend/tests/test_docmind_assistant.py`](../backend/tests/test_docmind_assistant.py)):**
   - Añadida verificación de `document_version` y `document_url`, prueba de neutralización de prompt injection, detección de contradicciones entre dos documentos en la misma organización y revalidación de permisos entre turnos tras eliminar un documento citado.
5. **Paridad completa de `.env.example` con `Settings`:**
   - Añadidas las 15 variables configurables opcionales que faltaban como referencia comentada (`ASK_CONTEXT_CHARS`, `ASK_GENERATION_MAX_TOKENS`, `ASK_GENERATION_THRESHOLD`, `CONVERSATION_MEMORY_TURNS`, `EMBEDDING_CACHE_DIR`, `GEMINI_BASE_URL`, `INGEST_CHUNK_CHARS`, `INGEST_CHUNK_OVERLAP`, `INGEST_REJECT_ACTIVE_CONTENT`, `METRICS_TOKEN`, `PII_TERMS_FILE`, `QDRANT_TIMEOUT_SECONDS`, `RERANK_CANDIDATES`, `RERANK_TIMEOUT_SECONDS`, `RETRIEVAL_RRF_K`).
6. **Entorno hermético de pruebas sin bloqueos Redis ([`backend/tests/conftest.py`](../backend/tests/conftest.py)):**
   - Añadidos stubs para `worker.index_document.delay` y `worker.process_vector_deletions.delay` (faltaban junto a `process_document.delay` y `dispatch_webhooks.delay`), eliminando esperas de ~100 s por operación cuando las pruebas activan Qdrant en memoria sin Redis local (`test_intelligence_and_saas.py` pasó de 116,29 s a 6,04 s).
7. **Seguridad de dependencias frontend (`frontend/package-lock.json`):**
   - Ejecutado `npm audit fix`, resolviendo `GHSA-rfgr-cjwv-66j6` (`sharp -> semver`) a **0 vulnerabilidades**.
8. **Reescritura completa de [`README.md`](../README.md) y actualización documental:**
   - Nuevo `README.md` redactado desde cero cubriendo los 17 puntos exigidos, y actualizados [`ENVIRONMENT.md`](ENVIRONMENT.md), [`KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md), [`architecture.md`](architecture.md), [`INSTALLATION.md`](INSTALLATION.md), [`DOCMIND_IMPLEMENTATION_STATUS.md`](DOCMIND_IMPLEMENTATION_STATUS.md), [`DOCMIND_TECHNICAL_DEBT.md`](DOCMIND_TECHNICAL_DEBT.md) e [`INDEX.md`](INDEX.md).

---

## 4. Pruebas ejecutadas y resultados reales observados

Todas las comprobaciones listadas aquí se ejecutaron directamente en esta sesión sobre la versión final del código (después de los últimos cambios):

| Verificación | Comando exacto | Resultado observado | Alcance / Observaciones |
|---|---|---|---|
| Suite backend completa | `pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75 -q` | **738 passed, 82 skipped, 0 failed** (841,48 s) · Cobertura **85,26 %** (11.053 sentencias) | Ejecutada en Windows 11 / Python 3.12.10 con SQLite y dobles en memoria; excluye `test_docker_integration.py`. Las 82 omitidas corresponden a PostgreSQL live / RLS (`TEST_DATABASE_URL`), Redis server (`test_celery_redis.py`), Tesseract/Poppler (`tests/test_ocr*.py`), `test_live_services.py` y `fastembed`/`spacy` opcionales |
| Linting backend | `ruff check . tests` | **0 errores** (`exit 0`) | Todo `backend/app` y `backend/tests` |
| Tipado estático backend | `mypy app` | **0 errores en 91 archivos** (`exit 0`) | Todo el paquete `app` |
| SAST backend | `bandit -r app -ll -q` | **0 hallazgos** (`exit 0`) | Reglas medium/high sobre `backend/app` |
| Vulnerabilidades Python | `pip-audit` | **No known vulnerabilities found** (`exit 0`) | Dependencias instaladas en `backend/.venv` |
| Matriz de autorización | `python scripts/authorization_matrix.py` | **107 rutas** inventariadas (`exit 0`) | Regenera [`AUTHORIZATION_MATRIX.md`](AUTHORIZATION_MATRIX.md) |
| RAG evaluación base | `python -m app.evaluation.rag --min-recall-at-5 0.95 --min-citation-accuracy 0.85 --min-abstention-accuracy 1.0` | **exit 0** (`recall@5=0.95`, `mrr=0.9167`, `fact_accuracy=0.85`, `citation_accuracy=0.85`, `faithfulness=1.0`, `abstention_accuracy=1.0`, `cross_tenant_leaks=0`, `p50=4.3 ms`) | 28 preguntas sintéticas con `hashing-256` y modo `extractive`; las 3 fallas medidas fueron paráfrasis léxicas esperadas con hashing |
| RAG evaluación extendida | `python -m app.evaluation.rag --corpus extended --retrieval hybrid --answer-mode generative --min-citation-accuracy 1.0 --min-abstention-accuracy 1.0` | **exit 0** (`recall@1=1.0`, `recall@5=1.0`, `mrr=1.0`, `ndcg@5=1.0`, `fact_accuracy=1.0`, `citation_accuracy=1.0`, `faithfulness=1.0`, `abstention_accuracy=1.0`, `cross_tenant_leaks=0`, `conflict_detection=1.0`, `injection_documents_used=0`, `p50=8.6 ms`) | 12 preguntas sintéticas en modo híbrido + generador offline-extractive (0 fallas) |
| Contrato API ↔ UI y `.env.example` | Validación OpenAPI (`app.main.app`) + `Settings` | `BACKEND_API_ROUTES=100`, `FRONTEND_API_CALLS=115`, `MISMATCHED_API_CALLS=0`, `CONTRACT_ISSUES=0`, `MISSING_IN_ENV_EXAMPLE=0` | `test_env_example.py` 2/2 passed |
| Frontend lint / tipos / build | `npm run lint`, `npm run typecheck`, `npm run build` | **0 errores** · **22/22 rutas** App Router compiladas (`exit 0`) | Next.js 16.4.6 (Turbopack) |
| Vulnerabilidades Node.js | `npm audit --omit=dev` (tras `npm audit fix`) | **0 vulnerabilidades** (`exit 0`) | Dependencias de producción |
| Sintaxis Docker Compose | `docker compose config -q` | **exit 0** | Validado sobre `docker-compose.yml` (sin demonio Docker en ejecución en esta máquina) |

### Pruebas NO ejecutables en este entorno local (pendientes de entorno con Docker / CI / servicios reales)
- **`backend-postgres` y `backend-postgres-rls` (`TEST_RLS_ENFORCED=1`):** omitidas por ausencia de servidor PostgreSQL 17 local.
- **`test_celery_redis.py` y pruebas reales de OCR (`tesseract` / `pdftoppm`):** omitidas en Windows local sin esos binarios.
- **`test_docker_integration.py`, `playwright` E2E en vivo contra Compose, `staging_smoke.py --acceptance` y `load_smoke.py --profile 10/50/100`:** no ejecutados en esta sesión porque el demonio de Docker Desktop no estaba iniciado (`docker info` devolvió error de conexión al pipe).
- **Llamadas reales a LLM de pago, OpenAI STT/TTS, S3+KMS, ClamAV daemon, SMTP y Stripe/Mercado Pago/Transbank en vivo:** no ejecutadas (sin credenciales comerciales ni autorización de gasto).

---

## 5. Problemas detectados que no pudieron solucionarse localmente

1. **Imposibilidad de verificar contenedores e infraestructura real sin demonio Docker activo:** el daemon Docker en esta estación devolvió error de conexión al named pipe; en consecuencia, ni Docker Compose completo ni PostgreSQL 17 con `RLS_ENFORCED=true` ni ClamAV ni Playwright contra el stack pudieron correr en vivo hoy sobre los commits finales de la rama.
2. **Evaluación sobre documentos reales y modelos semánticos/generativos en vivo:** la evaluación RAG y de extracción sigue apoyándose en corpus sintéticos y generador/embedder offline porque no existen documentos reales anonimizados autorizados ni credenciales activas de Vertex AI/OpenAI en esta máquina.
3. **Validación jurídica externa:** no es posible certificar legalmente desde código ni documentación la suficiencia contractual ante la legislación chilena vigente; todos los textos jurídicos quedan marcados explícitamente como borradores sujetos a abogado.

---

## 6. Funcionalidades que necesitan servicios o credenciales externas

| Funcionalidad | Variables clave requeridas | Adaptador actual por defecto |
|---|---|---|
| Generación LLM en producción (con privacidad contractual para datos reales) | `LLM_PROVIDER=vertex`, `VERTEX_PROJECT`, `VERTEX_LOCATION`, ADC (`GOOGLE_APPLICATION_CREDENTIALS`) o `LLM_PROVIDER=openai` + `OPENAI_API_KEY` | `LLM_PROVIDER=mock` |
| Embeddings semánticos locales air-gapped o API externa | `EMBEDDING_PROVIDER=local` + artefactos verificados (`fetch_models.py`) o `openai` + `EMBEDDING_ALLOW_EXTERNAL=true` | `EMBEDDING_PROVIDER=hashing` (prohibido en staging/prod) |
| Voz STT (Whisper) y síntesis TTS reales | `AUDIO_PROVIDER=openai`, `OPENAI_API_KEY`, `FEATURE_VOICE_ENABLED=true` | `AUDIO_PROVIDER=mock` |
| Almacenamiento cifrado de objetos | `STORAGE_PROVIDER=s3`, `S3_BUCKET`, `S3_REGION`, `S3_KMS_KEY_ID`, credenciales S3 en runtime | `STORAGE_PROVIDER=local` |
| Antivirus de carga en staging/producción | `ANTIVIRUS_PROVIDER=clamav`, `CLAMAV_HOST`, `CLAMAV_PORT` | `ANTIVIRUS_PROVIDER=disabled` |
| Invitaciones y recuperación de contraseña por correo real | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | Registro en consola si `SMTP_HOST` está vacío |
| Cobros reales y suscripciones recurrentes | `BILLING_PROVIDER=stripe\|mercadopago\|transbank`, `BILLING_LIVE_ENABLED=true`, `BILLING_WEBHOOK_SECRET`, claves de pasarela | `BILLING_PROVIDER=sandbox`, `BILLING_LIVE_ENABLED=false` |
| Trazas y notificaciones de alerta | `OTEL_EXPORTER_OTLP_ENDPOINT`, destinatarios en `deploy/prometheus/alertmanager.yml` | Deshabilitado si está vacío |

---

## 7. Riesgos técnicos y de seguridad pendientes

1. **Riesgo de activación prematura sin staging RLS + ClamAV:** aunque `settings().validate_runtime_configuration` bloquea configuraciones inseguras (`ENVIRONMENT=staging|production` rechaza `hashing`, `local` storage, ClamAV deshabilitado o `JWT_SECRET` débil), desplegar sin ejecutar antes `backend-postgres-rls` y `staging_smoke.py --acceptance` dejaría sin evidencia en vivo el comportamiento de `docmind_app` bajo migración `0015`.
2. **Evaluación con falsas abstenciones en embedder léxico (`15 %` en paráfrasis base):** aceptable como comportamiento seguro (`false_abstention_rate=0.15` vs `cross_tenant_leaks=0`), pero en producción debe desplegarse `EMBEDDING_PROVIDER=local` (`paraphrase-multilingual-MiniLM-L12-v2`) y re-calibrar con documentos reales.
3. **Exposición de `/metrics` si `METRICS_TOKEN` está vacío en redes abiertas:** debe acompañarse de `METRICS_TOKEN` y regla de ingress restringida a Prometheus.
4. **Exposición jurídica sin revisión profesional:** usar comercialmente `PRIVACY.md`, `TERMS_OF_SERVICE_DRAFT_CL.md`, `DPA_TEMPLATE_CL_21719.md` o `LICENSE` antes de revisión por un abogado en Chile conlleva riesgo regulatorio ante la Ley N° 19.628 vigente y la transición a la Ley N° 21.719 / Ley N° 21.855 (15 de octubre de 2027).

---

## 8. Estado de la documentación y del `README.md`

- [`README.md`](../README.md): completamente reescrito en español profesional con los **17 apartados obligatorios** verificados contra el código actual (`100` rutas OpenAPI `/api/v1/*`, `107` inventariadas, `22` rutas frontend, `.env.example`, comandos reales y limitaciones explícitas).
- [`docs/ENVIRONMENT.md`](ENVIRONMENT.md), [`docs/KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md), [`docs/architecture.md`](architecture.md), [`docs/INSTALLATION.md`](INSTALLATION.md), [`docs/DOCMIND_IMPLEMENTATION_STATUS.md`](DOCMIND_IMPLEMENTATION_STATUS.md), [`docs/DOCMIND_TECHNICAL_DEBT.md`](DOCMIND_TECHNICAL_DEBT.md) y [`docs/INDEX.md`](INDEX.md): actualizados a fecha **2026-12-16** eliminando duplicidades y desfaces detectados.
- Documentación operativa, de arquitectura del agente, multimodalidad, comercial y marco legal chileno coherente con el estado real del software.

---

## 9. Evaluación de preparación para producción

| Nivel de entorno | Estado | Justificación basada en evidencia |
|---|---|---|
| **Local / Pruebas automatizadas** | **LISTO** | 738 pruebas unitarias/API/seguridad en verde, cobertura 85,26 %, análisis estático/dependencias sin errores ni vulnerabilidades, build Next.js limpio (22 rutas) |
| **Pruebas con servicios simulados (`mock`, `sandbox`, `hashing`)** | **LISTO** | Todos los adaptadores desacoplados verificados end-to-end en entorno hermético |
| **Staging remoto** | **PENDIENTE DE EJECUCIÓN** | Código, Compose overlay prod, `alerts.yml`, `pg_backup.sh` y `staging_smoke.py --acceptance` listos; falta aprovisionar infraestructura, correr CI completo (incluidos PostgreSQL + RLS + Playwright) y validar en vivo |
| **Producción comercial (clientes con cobro y datos reales)** | **NO LISTO AÚN** | Requiere cerrar primero staging real, evaluación con documentos reales anonimizados y Vertex AI, revisión legal en Chile de ToS/DPA/Privacidad/Licencia, pruebas de respaldo/restauración reales en destino y aprobación expresa de pasarela comercial |

---

## 10. Lista priorizada de tareas pendientes para comercializar DOCMIND AI

### P0 — Bloqueantes antes de cualquier cliente real o piloto con datos reales
1. Ejecutar push de `feat/docmind-1.0-enterprise` y validar en GitHub Actions todos los jobs (`backend`, `backend-postgres`, `backend-postgres-rls`, `frontend`, `docker`, `e2e`, `CodeQL`).
2. Aprovisionar entorno **staging independiente** (PostgreSQL 17 gestionado con roles `docmind_app`/`docmind_system`, Redis TLS, Qdrant, S3 + KMS, ClamAV, SMTP TLS y dominio HTTPS).
3. Ejecutar en staging: `python backend/scripts/staging_smoke.py --base-url <STAGING> --acceptance`, prueba real de backup/restauración cifrada (`pg_backup.sh` + `reconcile.py`) y perfiles de carga (`--profile 10/50/100`).
4. Obtener revisión y aprobación formal de un **abogado chileno** para Política de Privacidad, Términos de Servicio, DPA, Playbook de incidentes y titularidad comercial en `LICENSE`.

### P1 — Indispensables para los 3 pilotos comerciales ([`PILOT.md`](PILOT.md))
5. Configurar proveedor LLM empresarial (`LLM_PROVIDER=vertex` con DPA Google Cloud) y `EMBEDDING_PROVIDER=local` (`paraphrase-multilingual-MiniLM-L12-v2` con manifiesto SHA-256).
6. Evaluar precisión de extracción y citas RAG sobre un lote inicial de **30–50 documentos reales anonimizados** con autorización escrita del cliente piloto.
7. Configurar receptores reales en Alertmanager y validar disparo de `DocMindProcessingLatencyHigh` y alertas de presupuesto IA (`AI_MONTHLY_BUDGET_USD`).
8. Definir presupuestos y tarifas definitivas en CLP/UF/USD y validar cuentas reales de Stripe / Mercado Pago / Transbank en modo sandbox-staging antes de activar `BILLING_LIVE_ENABLED=true`.

### P2 — Hoja de ruta DOCMIND AI 1.1 (tras validar los 3 pilotos)
9. Implementar SSO empresarial (OIDC/SAML para Google Workspace y Microsoft Entra ID).
10. Evaluar activación de voz bidireccional en tiempo real (`FEATURE_REALTIME_VOICE_ENABLED`) y conectores contables/tributarios chilenos según demanda validada en pilotos.
