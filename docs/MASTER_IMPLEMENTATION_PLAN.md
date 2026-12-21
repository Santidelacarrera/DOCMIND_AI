# DOCMIND AI 1.0 — Plan Maestro de Implementación y Auditoría

**Rama de trabajo:** `feat/docmind-1.0-enterprise` (desde `main` @ `a39a697`)  
**Fecha de inicio:** 2026-12-16  
**Propósito:** Transformar DOCMIND AI en una plataforma SaaS B2B empresarial 1.0 con identidad visual propia (*Archival Precision*, `es-CL`), agente documental multimodal verificable (**DocMind Assistant**), seguridad Zero Trust reforzada, operación reproducible y cumplimiento normativo chileno actualizado.

---

## 1. Resumen Ejecutivo de Auditoría (Fase 0 / Commit `a39a697`)

Al inspeccionar el repositorio completo (`backend/`, `frontend/`, `alembic/`, `deploy/`, `docs/`, `.github/workflows/`), se constató que el proyecto cuenta con una base técnica sólida en backend, multi-tenancy, ingesta multiformato y RAG v2, pero presenta brechas críticas para su lanzamiento comercial 1.0 en identidad/seguridad avanzada, experiencia visual y localización `es-CL`, orquestación agéntica con herramientas y control de costos, multimodalidad (voz + adjuntos en chat), analítica real del dashboard y actualización jurídica chilena (Ley N° 21.855).

### Hallazgos de Línea Base (antes de cambios)
- **Backend (`backend/.venv`, Python 3.12.10):**
  - `pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75`: **722 passed, 82 skipped, 0 failed**, cobertura **85,95 %** (9.783 sentencias). Las 82 omitidas corresponden a pruebas que requieren PostgreSQL vivo/RLS, Tesseract/Poppler en host Windows, Redis local o servicios externos opt-in.
  - `ruff check .`: limpio.
  - `bandit -r app -ll -q`: 0 hallazgos de severidad media/alta.
  - `mypy app`: **3 errores preexistentes** en `backend/app/routers/privacy.py` (líneas 231, 253, 262: `Result[...]` sin atributo `rowcount` bajo SQLAlchemy 2.1.10 + mypy 2.4.1). **Corregido en Fase A.**
  - `python -m app.evaluation.rag --corpus extended --retrieval hybrid --answer-mode generative`: `recall@5=1.0`, `mrr=1.0`, `ndcg@5=1.0`, `fact_accuracy=1.0`, `citation_accuracy=1.0`, `faithfulness=1.0`, `abstention_accuracy=1.0`, `conflict_detection=1.0`, `cross_tenant_leaks=0`, `injection_documents_used=0`.
  - `python -m app.evaluation`: en host Windows sin Tesseract/Poppler (`where.exe tesseract pdftoppm` no disponibles localmente), el runner queda bloqueado/lento en la fase OCR del corpus; en CI Linux con `tesseract-ocr` y `poppler-utils` sí corre completo.
- **Frontend (`frontend/`, Next.js 16.4.6 / React 19.3.1):**
  - `npm run lint`, `npm run typecheck`, `npm run build`: limpios (16 rutas compiladas).
  - Visualmente utiliza una plantilla oscura genérica (`styles.css`: gradiente morado `#28214b` / `#0b0a15`, fuente `Arial`), idioma inglés (`<html lang="en">`), sin sidebar profesional, sin buscador/resaltado en visor PDF, sin bandeja de revisión dedicada, sin páginas de proyectos/auditoría/configuración/recuperación de contraseña, y sin soporte regional `es-CL` (CLP, RUT, fechas locales).

---

## 2. Matriz Completa de Auditoría (Estado Real en `a39a697`)

| Funcionalidad | Archivo / Módulo | Estado Real | Pruebas Existentes | Problemas Encontrados | Riesgo | Prioridad | Solución Propuesta |
|---|---|---|---|---|---|---|---|
| Autenticación base, JWT, Argon2id, CSRF | `backend/app/security.py`, `routers/auth.py`, `main.py` | Implementado y probado | `test_api.py`, `test_cross_org_negative.py` | Falta recuperación de contraseña, cambio de contraseña, revocación explícita de todas las sesiones y MFA TOTP | Alto | **P0** | Añadir `PasswordResetToken`, endpoints `password-reset`, `change-password`, `sessions/revoke-all` y MFA TOTP RFC 6238 en `app/mfa.py` (Fase B) |
| Aislamiento multi-tenant y PostgreSQL RLS | `app/rls.py`, `project_access.py`, `alembic/versions/0009`–`0014` | Implementado (Fases 1–3) | `test_tenant_isolation.py`, `test_rls_policies.py`, `test_rls_phase3.py` | Nuevas tablas de agente/costos deben quedar cubiertas por RLS (`0015`) y matriz regenerada; `auth` router debe respetar enumeración en `test_tenant_isolation.py` | Crítico | **P0** | Incluir `TENANT_TABLES_0015` en `rls.py` + migración `0015` idempotente + regenerar `AUTHORIZATION_MATRIX.md` (Fase B) |
| Privacidad y ARCOP (Ley 19.628 / 21.719 / 21.855) | `routers/privacy.py`, `frontend/app/privacy/page.tsx`, `docs/PRIVACY_COMPLIANCE_CL_21719.md` | Implementado | `test_privacy_ley21719.py`, `privacy.spec.ts` | 1) 3 errores `mypy` `.rowcount` en `privacy.py`. 2) Documentación y API citan fecha antigua `1 de diciembre de 2026` en vez de `15 de octubre de 2027` (Ley N° 21.855). 3) Faltan `PRIVACY.md`, `TERMS_OF_SERVICE_DRAFT_CL.md`, `SUBPROCESSORS.md` | Alto | **P0/P1** | Corregir `mypy` en Fase A; actualizar marco legal Ley 21.855 y borradores revisables por abogado en Fase H |
| Ingesta multiformato, validación y antivirus | `ingestion/formats.py`, `antivirus.py`, `routers/documents.py`, `storage.py` | Implementado | `test_multiformat_ingestion.py`, `test_hardening_audit.py`, `test_antivirus.py` | Falta `include_deleted` + listado de versiones `GET /documents/{id}/versions` y carga múltiple fluida en UI; en prod ClamAV falla cerrado | Medio | **P1** | Mantener validación fail-closed y ampliar endpoints de papelera/versiones y UI multi-archivo (Fase F) |
| OCR, extracción estructurada y revisión humana | `ocr.py`, `processing.py`, `provenance.py`, `validation.py`, `worker.py` | Implementado | `test_ocr_word_confidence.py`, `test_mandatory_review.py`, `test_review_workflow.py` | Sin Tesseract en host Windows local se omiten pruebas OCR; en UI falta bandeja dedicada `/review` | Medio | **P1** | Crear página `/review` y mejorar visor `/documents/[id]` con búsqueda, salto a página y resaltado (Fase C) |
| RAG v2, memoria híbrida y citas | `ingestion/answering.py`, `app/rag/*`, `routers/ask.py`, `routers/conversations.py` | Implementado | `test_rag_v2_*.py`, `test_rag_reasoning.py`, `test_source_conflicts.py` | Funciona solo como Q&A pasivo (`/ask` y `/conversations`); faltan herramientas backend estructuradas (montos, vencimientos, estado), streaming SSE y confirmación humana | Alto | **P1** | Construir `app/agent/` (`cost.py`, `tools.py`, `orchestrator.py`) y `routers/assistant.py` con citas verificables y SSE (Fase D) |
| Multimodalidad (voz STT/TTS, adjuntos en chat, tiempo real) | No existía | Pendiente | Ninguna | No existe captura/transcripción/síntesis de voz, ni adjuntos directos en el chat del asistente, ni evaluación WebRTC/WS; `next.config.mjs` bloquea `microphone=()` | Alto | **P1** | Habilitar `microphone=(self)` y `media-src 'self' blob:`; crear `app/multimodal/audio.py`, `routers/multimodal.py` y controles de voz/adjuntos en `/assistant` (Fase E) |
| Control de costos y presupuestos de IA | `plans.py` (`ai_tokens_used`), `UsageRecord` | Parcial | `test_billing_and_granular_permissions.py` | No registra eventos granulares por operación/modelo/usuario/conversación/audio ni presupuesto mensual configurable (`AI_MONTHLY_BUDGET_USD`) | Alto | **P1** | Añadir `AiUsageEvent`, tabla configurable de precios texto/audio y `GET /api/v1/assistant/usage` (Fase B/D/E) |
| Experiencia visual (UX/UI) y localización `es-CL` | `frontend/app/*`, `frontend/components/Nav.tsx`, `frontend/app/styles.css` | Básico / Plantilla oscura | 13 specs Playwright E2E | Estética genérica oscura con gradiente morado, texto en inglés, `Arial`, sin visor con búsqueda/resaltado ni formato chileno CLP/RUT | Alto | **P1** | Rediseño completo *Archival Precision* en `es-CL`, `AppShell` sidebar, `lib/format.ts`, 18+ vistas y E2E actualizados (Fase C) |
| Inteligencia documental | `app/intelligence.py`, `routers/intelligence.py`, `frontend/app/intelligence/page.tsx` | Implementado | `test_intelligence_and_saas.py`, `intelligence.spec.ts` | Integrar con herramientas del agente y nueva UI `es-CL` | Medio | **P2** | Exponer en herramientas del agente y rediseñar `/intelligence` (Fases C y D) |
| Facturación y pasarelas SaaS | `plans.py`, `billing_providers.py`, `routers/billing.py` | Implementado (Sandbox + adaptadores HTTP) | `test_billing_and_granular_permissions.py`, `billing-and-webhooks.spec.ts` | Falta modelo de unidad económica detallado, márgenes por plan y costos de audio/IA en `COMMERCIAL_MODEL.md` | Medio | **P1** | Documentar unidad económica real y mantener `BILLING_LIVE_ENABLED=false` hasta autorización (Fase H) |
| Operación, staging, observabilidad y rendimiento | `docker-compose*.yml`, `deploy/`, `scripts/staging_smoke.py`, `scripts/*load_smoke.py` | Implementado | `test_ops_modules.py`, `test_resilience.py`, `test_retention.py` | Falta alerta de presupuesto/errores de agente, perfil de aceptación unificado `--acceptance`, perfiles 10/50/100 y runbooks RPO/RTO actualizados | Medio | **P1** | Actualizar Prometheus alerts, `staging_smoke.py --acceptance`, load profiles y docs de ops (Fase G) |
| Documentación y plan comercial de 3 pilotos | `docs/*`, `README.md` | Amplia pero dispersa / desactualizada en Ley 21.855 | — | Faltan `AI_AGENT_ARCHITECTURE.md`, `MULTIMODAL_ARCHITECTURE.md`, `MASTER_IMPLEMENTATION_PLAN.md`, `PRIVACY.md`, `TERMS_OF_SERVICE_DRAFT_CL.md`, `SUBPROCESSORS.md` y plan de 3 pilotos | Medio | **P1/P2** | Consolidar y actualizar en fases B, D, E, G y H |

---

## 3. Tablero de Progreso por Fases (A → H)

| Fase | Nombre | Estado | Commit | Fecha |
|---|---|---|---|---|
| **A** | Auditoría, rama y línea base reproducible | **COMPLETADA** | `49b023c` | 2026-12-16 |
| **B** | Seguridad empresarial y Zero Trust | **COMPLETADA** | `7d9c54b`, `a8b40c3` | 2026-12-16 |
| **C** | Rediseño completo UX/UI (`es-CL`) | **COMPLETADA** | `eee33df` | 2026-12-16 |
| **D** | DocMind Assistant (agente verificable + costos) | **COMPLETADA** | `63cc419` | 2026-12-16 |
| **E** | Multimodalidad (voz STT/TTS, adjuntos, tiempo real) | **COMPLETADA** | `a63c826` | 2026-12-16 |
| **F** | Mejoras de módulos existentes y analítica real | **COMPLETADA** | `91e9667` | 2026-12-16 |
| **G** | Operación empresarial, staging y rendimiento | **COMPLETADA** | `8a1d227` | 2026-12-16 |
| **H** | Comercialización, cumplimiento Chile y entrega | **COMPLETADA** | `176048c` (audit/docs) + cierre en vivo Compose/RLS/OCR/E2E | 2026-12-16 |

---

## 4. Cierres de Fase

### Cierre Fase A — Auditoría y Estabilización de Línea Base
1. **Archivos modificados / creados:**
   - `backend/app/routers/privacy.py` (corrección de 3 errores `mypy` en `.rowcount` con `cast(CursorResult[Any], ...)`).
   - `docs/MASTER_IMPLEMENTATION_PLAN.md` (este documento).
2. **Funcionalidades implementadas:**
   - Creación de rama de trabajo `feat/docmind-1.0-enterprise`, virtualenv aislado `backend/.venv` (`pip install -e "backend[dev]"`), instalación reproducible `frontend/node_modules` (`npm ci`) y estabilización de `mypy` en `app/routers/privacy.py`.
3. **Problemas encontrados:**
   - Python global del sistema tenía versiones incompatibles (`pypdf 7.1.0`, `fastapi 0.136.3`), resuelto usando `backend/.venv` (`pypdf 6.21.4`, `fastapi 0.168.1`).
   - `mypy 2.4.1` + `sqlalchemy 2.1.10` reportó 3 errores en `app/routers/privacy.py` sobre `Result.rowcount`.
   - `python -m app.evaluation` quedó colgado en host Windows local sin `tesseract`/`pdftoppm` instalados en el PATH (la compuerta completa de extracción OCR requiere Linux/Docker/CI con Tesseract).
4. **Pruebas ejecutadas:**
   - Frontend: `npm run lint`, `npm run typecheck`, `npm run build` (16/16 rutas).
   - Backend: `ruff check .`, `mypy app`, `bandit -r app -ll -q`, `pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75 -q`, `python -m app.evaluation.rag --corpus extended --retrieval hybrid --answer-mode generative --min-citation-accuracy 1.0 --min-abstention-accuracy 1.0`, y post-fix `pytest tests/test_privacy_ley21719.py -q`.
5. **Resultados observados:**
   - `pytest` línea base: **722 passed, 82 skipped, 0 failed**, cobertura **85,95 %**.
   - `bandit`: 0 vulnerabilidades medias/altas.
   - `app.evaluation.rag` (offline hashing + extractive generative): **1.0** en `recall@5`, `mrr`, `ndcg@5`, `fact_accuracy`, `citation_accuracy`, `faithfulness`, `abstention_accuracy` y `conflict_detection`; **0** fugas cross-tenant y **0** documentos con inyección usados (p50 49,6 ms, p95 281,3 ms).
   - `ruff check .` y `mypy app` post-fix: 0 errores en 82 archivos fuente.
   - Frontend `lint`, `typecheck`, `build`: 0 errores.
6. **Errores corregidos:**
   - Tipado de `CursorResult[Any]` en `backend/app/routers/privacy.py` líneas 231, 253, 262.
7. **Riesgos pendientes:**
   - Pruebas OCR con Tesseract real, RLS PostgreSQL en servidor real y E2E Playwright contra Compose quedan para validación con Docker/Linux o en CI (en host Windows no hay Tesseract en PATH).
8. **Evidencia verificable:**
   - Salidas directas de `backend/.venv/Scripts/pytest.exe`, `ruff.exe`, `mypy.exe`, `bandit.exe`, `app.evaluation.rag` y `npm run build` ejecutadas en esta sesión (todas probadas localmente con mocks/doubles SQLite/in-memory salvo Qdrant local en memoria).

### Cierre Fase B — Seguridad Empresarial y Zero Trust
1. **Archivos modificados / creados:**
   - `backend/app/mfa.py` (nuevo: TOTP RFC 6238 en Python puro + sellado AES-256-GCM con HKDF por usuario).
   - `backend/app/models.py` (columnas `User.mfa_enabled`, `User.mfa_secret_encrypted`; modelos `PasswordResetToken`, `AgentPendingAction`, `AiUsageEvent`).
   - `backend/app/rls.py` (`TENANT_TABLES_0015` para `agent_pending_actions` y `ai_usage_events`).
   - `backend/alembic/versions/0015_enterprise_security_agent_costs.py` (migración idempotente y reversible con RLS PostgreSQL).
   - `backend/app/routers/auth.py` (`password-reset/request`, `password-reset/confirm`, `change-password`, `sessions/revoke-all`, `mfa/setup`, `mfa/enable`, `mfa/disable`, verificación TOTP en `login`, `mfa_enabled` en `/auth/me`).
   - `backend/app/main.py` (`CSRF_EXEMPT_PATHS` para los flujos con token de recuperación de un solo uso).
   - `backend/app/core.py` y `.env.example` (settings de expiración de recuperación, feature flags de agente/voz/tiempo real, proveedor y límites de audio, presupuesto IA `AI_MONTHLY_BUDGET_USD`).
   - `backend/app/notifications.py` (`password_reset_email`).
   - `frontend/next.config.mjs` (`Permissions-Policy: microphone=(self)` y `media-src 'self' blob:` en CSP).
   - `backend/tests/test_enterprise_security.py`, `backend/tests/test_tenant_isolation.py`, `backend/scripts/authorization_matrix.py`, `docs/AUTHORIZATION_MATRIX.md` (96 rutas), `docs/SECURITY.md`, `docs/security/threat-model.md`.
2. **Funcionalidades implementadas:**
   - Recuperación de contraseña sin enumeración de cuentas (`202` constante, token hash SHA-256 de un solo uso con expiración configurable).
   - Cambio de contraseña autenticado con reemisión de sesión y revocación de tokens previos (`session_version += 1`).
   - Revocación global de sesiones (`POST /api/v1/auth/sessions/revoke-all`).
   - MFA TOTP opcional por usuario, verificado en `/login` únicamente tras validar la contraseña.
   - Base de datos y políticas RLS listas para acciones sensibles del agente (`agent_pending_actions`) y libro contable de costos IA (`ai_usage_events`).
3. **Problemas encontrados:**
   - En pruebas SQLite, las migraciones históricas (`0003`) ejecutan `ALTER TABLE alembic_version`, incompatible con SQLite; se validó `0015` mediante `stamp` + `downgrade` + `upgrade` con `batch_alter_table` y `settings.cache_clear()`.
4. **Pruebas ejecutadas:**
   - `ruff check .`, `mypy app`, `bandit -r app -ll -q`, `pytest tests/test_enterprise_security.py tests/test_tenant_isolation.py tests/test_env_example.py tests/test_config_fail_closed.py -q`, `python scripts/authorization_matrix.py`.
5. **Resultados observados:**
   - `ruff`: limpio; `mypy`: 0 errores en 83 archivos; `bandit`: 0 hallazgos; `pytest`: **33 passed, 0 failed** en 36,82 s (incluyendo roundtrip completo `0015` downgrade/upgrade y matriz de aislamiento de rutas).
6. **Errores corregidos:**
   - Añadido `batch_alter_table` en `downgrade()` de `0015` para compatibilidad con SQLite además de PostgreSQL.
7. **Riesgos pendientes:**
   - En PostgreSQL real con `TEST_RLS_ENFORCED=1` la migración `0015` queda pendiente de validarse en CI `backend-postgres-rls` (en local no hay PostgreSQL levantado).
8. **Evidencia verificable:**
   - Probado localmente con SQLite/in-memory doubles y `ConsoleEmailProvider` (sin SMTP real).

### Cierre Fase C — Rediseño Completo UX/UI (*Archival Precision*, `es-CL`)
1. **Archivos modificados / creados:**
   - Sistema visual y layout base: `frontend/app/styles.css`, `frontend/app/layout.tsx`, `frontend/lib/format.ts`, `frontend/lib/workspace.ts`, `frontend/components/Icons.tsx`, `frontend/components/ui.tsx`, `frontend/components/Nav.tsx`, `frontend/components/AppShell.tsx`.
   - Páginas públicas y autenticación: `frontend/app/page.tsx`, `frontend/app/login/page.tsx`, `frontend/app/register/page.tsx`, `frontend/app/forgot-password/page.tsx`, `frontend/app/invitations/accept/page.tsx`.
   - Páginas operativas y administrativas (`es-CL`): `dashboard/page.tsx`, `documents/page.tsx`, `documents/[id]/page.tsx`, `review/page.tsx`, `projects/page.tsx`, `schemas/page.tsx`, `intelligence/page.tsx`, `members/page.tsx`, `audit/page.tsx`, `billing/page.tsx`, `webhooks/page.tsx`, `privacy/page.tsx`, `settings/page.tsx`, `ask/page.tsx`, `conversations/page.tsx`, `assistant/page.tsx`.
   - Pruebas E2E actualizadas: 11 specs en `frontend/tests/e2e/*.spec.ts` (alineadas a `es-CL` y navegación móvil `"Navegación principal"`, manteniendo sin cambios las pruebas API de `word-upload.spec.ts`).
2. **Funcionalidades implementadas:**
   - Paleta clara editorial *Archival Precision* (`#F8F7F4` / `#FFFFFF` / Cobalt Ink `#1E40AF`), tipografía tabular para cifras y `@media (prefers-reduced-motion: reduce)`.
   - Soporte regional completo `es-CL`: CLP, referencia USD→CLP (`950`), formato/validación de RUT chileno, fechas/horas locales y traducción de estados/roles/categorías.
   - Navegación persistente con selector de organización activo, barra responsive móvil (`375px`) y cierre de sesión.
   - Visor documental partido con búsqueda de texto y resaltado `<mark>`, paginación, salto directo desde citas (`?page=N` + "Ir a evidencia"), edición conservando `original_value`, aprobación de revisión, nueva versión, vista PDF/imagen original y exportación JSON/CSV/XLSX.
   - Flujo UI de login MFA TOTP, recuperación de contraseña, configuración de MFA, revocación de sesiones, webhooks por proyecto, controles ARCOP públicos/autenticados y resumen por proyecto.
3. **Problemas encontrados:**
   - React 19 `react-hooks/set-state-in-effect` rechazó invocaciones directas síncronas dentro de `useEffect` (21 errores en primer lint), resuelto programando loaders asíncronos mediante `Promise.resolve().then(...)` y eliminando efectos redundantes en `forgot-password` e `invitations/accept`.
   - Identificados 5 flujos heredados del frontend que las specs E2E validan (`upload nueva versión`, `no encontrado en texto`, `aria-label Eliminar`, `webhooks scoped por proyecto`, `privacidad pública + confirmación doble`, `resumir proyecto`); se reincorporaron íntegramente.
4. **Pruebas ejecutadas:**
   - En `frontend/`: `npm run lint`, `npm run typecheck`, `npm run build` (22 rutas Next.js 16 App Router).
5. **Resultados observados:**
   - `eslint .`: 0 errores, 0 warnings.
   - `tsc --noEmit`: 0 errores.
   - `next build`: compilado y generado estáticamente (22/22 rutas) sin errores.
6. **Errores corregidos:**
   - Corrección de rutas relativas `../../` en `app/settings/page.tsx`.
   - Corrección de `useSearchParams()` envuelto en `<Suspense>` en `login`, `forgot-password`, `invitations/accept` y `documents/[id]`.
7. **Riesgos pendientes:**
   - La suite Playwright E2E completa (`frontend/tests/e2e/*.spec.ts`) requiere levantar backend + worker + PostgreSQL/Qdrant (validación en CI o con Compose).
8. **Evidencia verificable:**
   - Compilación, linting y typecheck verificados localmente tras el último cambio en `frontend/`.

### Cierre Fase D — DocMind Assistant Verificable y Control de Costos IA
1. **Archivos modificados / creados:**
   - `backend/pyproject.toml` (`app.agent`), `backend/app/agent/__init__.py`, `backend/app/agent/cost.py`, `backend/app/agent/tools.py`, `backend/app/agent/orchestrator.py`.
   - `backend/app/routers/assistant.py`, `backend/app/main.py`, `frontend/app/assistant/page.tsx`.
   - `docs/AI_AGENT_ARCHITECTURE.md`, `backend/tests/test_docmind_assistant.py`, `backend/tests/test_tenant_isolation.py`, `docs/AUTHORIZATION_MATRIX.md` (101 rutas).
2. **Funcionalidades implementadas:**
   - 10 herramientas ejecutadas exclusivamente en backend ORM con aislamiento previo por `organization_id` y `project_id`: búsqueda documental, búsqueda híbrida de fragmentos, campos extraídos, comparación, agregación determinista de montos/IVA, extracción de fechas/plazos, entidades, resúmenes, estado de procesamiento y propuestas de acciones sensibles con `AgentPendingAction`.
   - Orquestador antialucinaciones con verificación de citas contra IDs reales del backend, abstención natural en español (*"No encuentro información suficiente..."*), detección de contradicciones, mitigación de *prompt injection*, redacción de secretos y persistencia cifrada AES-GCM por turno.
   - Streaming SSE (`POST /api/v1/assistant/chat/stream`), confirmación humana (`POST /api/v1/assistant/confirm/{action_id}`) y contabilidad de costos por modelo/operación (`GET /api/v1/assistant/usage`) con límite mensual `AI_MONTHLY_BUDGET_USD` (`402 AI_BUDGET_EXCEEDED`).
3. **Problemas encontrados:**
   - `authorization_matrix.py` exigió llamadas `membership(...)` explícitas en cada endpoint de `routers/assistant.py`.
   - `worker._enqueue_index` y `dispatch_webhooks.delay` intentaban conectar a Redis durante la prueba local; se inyectó indexación síncrona en memoria en el fixture `qdrant_env`.
   - Columnas reales de `ExtractionField` son `page_number` y `source_text`, y `retrieve()` devuelve directamente `list[dict]`.
4. **Pruebas ejecutadas:**
   - `python backend/scripts/authorization_matrix.py`, `ruff check .`, `mypy app`, `bandit -r app -ll -q`, `pytest tests/test_docmind_assistant.py tests/test_tenant_isolation.py -q`, `frontend` `lint`/`typecheck`/`build`.
5. **Resultados observados:**
   - `authorization_matrix`: 101 rutas verificadas.
   - `ruff`, `mypy` (88 archivos), `bandit`: 0 errores/hallazgos.
   - `pytest`: **18 passed, 0 failed** (incluyendo streaming SSE, confirmación humana, abstención, agregación de montos, presupuesto IA y aislamiento entre tenants).
6. **Errores corregidos:**
   - Añadido `membership(...)` directo en `assistant_chat` y `assistant_chat_stream`; tipado de `ExtractionField`, `ClaimVerdict.supported`, `redact_leaked_secrets` y `vector_index.get_store().delete_document`.
7. **Riesgos pendientes:**
   - Proveedores LLM externos reales (OpenAI/Anthropic/Gemini/Vertex) y Redis/Qdrant distribuidos quedan validados en pruebas locales con adaptadores `mock` y `QdrantClient(":memory:")`.
8. **Evidencia verificable:**
   - Todas las comprobaciones ejecutadas después del último cambio en `backend/` y `frontend/`.

### Cierre Fase E — Agente Multimodal (Voz STT/TTS, Adjuntos y Tiempo Real)
1. **Archivos modificados / creados:**
   - `backend/pyproject.toml` (`app.multimodal`), `backend/app/multimodal/__init__.py`, `backend/app/multimodal/audio.py`.
   - `backend/app/routers/multimodal.py`, `backend/app/main.py`, `frontend/app/assistant/page.tsx`.
   - `docs/MULTIMODAL_ARCHITECTURE.md`, `backend/tests/test_multimodal_assistant.py`, `backend/tests/test_tenant_isolation.py`, `docs/AUTHORIZATION_MATRIX.md` (105 rutas).
2. **Funcionalidades implementadas:**
   - Adaptadores de audio desacoplados (`MockAudioAdapter`, `OpenAIAudioAdapter` fail-closed sin `OPENAI_API_KEY`).
   - Validación estricta de *magic bytes* (WAV, MP3, OGG, WebM, M4A), límites de peso/duración (`AUDIO_MAX_UPLOAD_BYTES`, `AUDIO_MAX_DURATION_SECONDS`) y retención cero por defecto de grabaciones.
   - Transcripción STT en memoria editable antes de enviar, síntesis TTS acotada a turnos verificados del asistente (`conversation_id` + `turn_seq`), adjuntos directos en chat delegados al pipeline seguro de ingesta/OCR y endpoint `/assistant/realtime/config` con feature flag (`FEATURE_REALTIME_VOICE_ENABLED=false`).
   - Integración UI en `/assistant` con captura `MediaRecorder`, revisión del texto transcrito, reproductor inline con control de volumen/interrupción y botón para adjuntar documentos/imágenes.
3. **Problemas encontrados:**
   - La primera imagen PNG sintética sin estructura completa de cabecera fue rechazada (`422 DOCUMENT_INVALID`) por la validación real de contenido del pipeline; se generó un PNG válido con Pillow en la prueba.
   - Ajustados `embedding_base_url` en `OpenAIAudioAdapter` y llamada a `audit()` sin argumento `metadata` inexistente.
4. **Pruebas ejecutadas:**
   - `python backend/scripts/authorization_matrix.py`, `ruff check . tests/test_multimodal_assistant.py`, `mypy app`, `bandit -r app -ll -q`, `pytest tests/test_multimodal_assistant.py tests/test_tenant_isolation.py -q`, `frontend` `lint`/`typecheck`/`build`.
5. **Resultados observados:**
   - `authorization_matrix`: 105 rutas verificadas.
   - `ruff`, `mypy` (91 archivos), `bandit`: 0 errores/hallazgos.
   - `pytest`: **18 passed, 0 failed**.
   - `frontend`: `eslint`, `tsc --noEmit` y `next build` (22 rutas) limpios.
6. **Errores corregidos:**
   - Firma de `audit()` en `routers/multimodal.py`, URL base en `audio.py` y fixture PNG real en `test_multimodal_assistant.py`.
7. **Riesgos pendientes:**
   - Captura real de micrófono en navegador, Whisper/TTS externo de OpenAI y transporte WebRTC/WebSocket en vivo quedan evaluados detrás de adaptadores y feature flag (`MockAudioAdapter` validado localmente).
8. **Evidencia verificable:**
   - Suites backend y build frontend ejecutados y aprobados tras el último cambio.

### Cierre Fase F — Mejoras de Producto y Analítica Real
1. **Archivos modificados / creados:**
   - `backend/app/routers/admin.py` (`GET /api/v1/dashboard/summary` con conteos SQL reales y serie diaria de 14 días).
   - `backend/app/routers/documents.py` (`include_deleted` restringido a administradores en `GET /api/v1/documents` y `GET /api/v1/documents/{document_id}/versions`).
   - `frontend/app/dashboard/page.tsx`, `frontend/app/documents/page.tsx`, `frontend/app/documents/[id]/page.tsx`, `frontend/app/schemas/page.tsx`, `frontend/app/members/page.tsx`.
   - `backend/tests/test_product_enhancements.py`, `docs/AUTHORIZATION_MATRIX.md` (107 rutas).
2. **Funcionalidades implementadas:**
   - Panel principal alimentado con analítica real SQL (`/dashboard/summary`): totales por estado, almacenamiento, consultas de 30 días, gasto IA acumulado en el mes (USD + ref. CLP) y gráfico SVG de barras de 14 días.
   - Papelera de reciclaje y restauración para administradores (`include_deleted=true` + botón `Restaurar`).
   - Pestaña de historial inmutable de versiones SHA-256 en el visor (`/documents/[id]`) y chips navegables de entidades/fechas/RUTs con salto de página.
   - Corrección en esquemas JSON (lectura de arreglo en `/schemas/templates`) y miembros (`Role` en mayúsculas + query param en `PATCH`).
3. **Problemas encontrados:**
   - `Role` exige valores en mayúsculas (`OWNER`, `ADMIN`, `MEMBER`, `VIEWER`) y `PATCH /api/v1/members/{user_id}` recibe `role` por query parameter.
4. **Pruebas ejecutadas:**
   - `python backend/scripts/authorization_matrix.py`, `ruff check . tests/test_product_enhancements.py`, `mypy app`, `bandit -r app -ll -q`, `pytest tests/test_product_enhancements.py tests/test_tenant_isolation.py -q`, `frontend` `lint`/`typecheck`/`build`.
5. **Resultados observados:**
   - `authorization_matrix`: 107 rutas verificadas.
   - `ruff`, `mypy` (91 archivos), `bandit`: 0 errores/hallazgos.
   - `pytest`: **16 passed, 0 failed**.
   - `frontend`: `eslint`, `tsc --noEmit` y `next build` (22 rutas) limpios.
6. **Errores corregidos:**
   - Alineación de `members/page.tsx` con el contrato exacto del enum `Role`, corrección de `documents/[id]/page.tsx` para `entities.entities`, y corrección en `schemas/page.tsx` para `/schemas/templates`.
7. **Riesgos pendientes:**
   - Sin riesgos de regresión detectados en backend ni compilación frontend; validación visual E2E completa pendiente en CI Docker.
8. **Evidencia verificable:**
   - Pruebas backend y build frontend ejecutados tras las últimas modificaciones en ambos directorios.

### Cierre Fase G — Operación Empresarial, Staging y Rendimiento
1. **Archivos modificados / creados:**
   - `deploy/prometheus/alerts.yml`, `deploy/prometheus/alerts_test.yml`.
   - `backend/scripts/staging_smoke.py` (`--acceptance`), `backend/scripts/load_smoke.py`, `backend/scripts/ask_load_smoke.py` (`--profile 10|50|100`).
   - `docs/OPERATIONS.md`, `docs/DEPLOYMENT.md`, `docs/TESTING.md`.
2. **Funcionalidades implementadas:**
   - Alerta Prometheus `DocMindProcessingLatencyHigh` (p95 de procesamiento > 120 s) y caso de prueba asociado en `alerts_test.yml`.
   - Flujo completo de aceptación multi-tenant `--acceptance` en `staging_smoke.py` (registro 2 organizaciones, carga, procesamiento, consulta con cita en DocMind Assistant, abstención cross-tenant y eliminación verificada).
   - Perfiles de prueba de carga parametrizados (`10`, `50` y `100` usuarios concurrentes) explícitamente etiquetados como metas de medición y no promesas de capacidad.
   - Runbooks operativos con objetivos RPO/RTO (`<= 5 min / <= 30 min` en PostgreSQL PITR, `0 / <= 30 min` en S3 multi-AZ, recuperación de Redis y reconstrucción de Qdrant).
3. **Problemas encontrados:**
   - Ninguno durante la validación de scripts, reglas ni configuración Compose.
4. **Pruebas ejecutadas:**
   - `ruff check scripts`, `pytest tests/test_ops_modules.py tests/test_resilience.py tests/test_retention.py -q`, `docker compose config -q`.
5. **Resultados observados:**
   - `ruff check scripts`: limpio; `pytest`: **22 passed, 0 failed** en 22,13 s; `docker compose config -q`: código de salida 0.
6. **Errores corregidos:**
   - Ninguno requerido en código operativo; documentación de pruebas y despliegue unificada con los nuevos endpoints.
7. **Riesgos pendientes:**
   - La ejecución en vivo de `--acceptance`, `promtool test rules` y los perfiles `--profile 10/50/100` contra un clúster staging real depende de infraestructura desplegada.
8. **Evidencia verificable:**
   - Pruebas unitarias de resiliencia/retención/ops y validación sintáctica de Compose ejecutadas localmente.

### Cierre Fase H — Comercialización, Cumplimiento Chile y Entrega 1.0
1. **Archivos modificados / creados:**
   - `backend/app/routers/privacy.py`, `backend/tests/test_privacy_ley21719.py`, `backend/tests/conftest.py`.
   - `frontend/package-lock.json` (`npm audit fix`).
   - `docs/PRIVACY_COMPLIANCE_CL_21719.md`, `docs/DPA_TEMPLATE_CL_21719.md`, `docs/BREACH_RESPONSE_PLAYBOOK_CL_21719.md`.
   - `docs/PRIVACY.md`, `docs/TERMS_OF_SERVICE_DRAFT_CL.md`, `docs/SUBPROCESSORS.md`, `docs/CHANGELOG.md`.
   - `docs/COMMERCIAL_MODEL.md`, `docs/PILOT.md`, `README.md`, `docs/DOCMIND_ROADMAP.md`, `docs/INDEX.md`, `docs/MASTER_IMPLEMENTATION_PLAN.md`.
2. **Funcionalidades y documentación implementadas:**
   - Endpoint `GET /api/v1/privacy/policy-summary` actualizado a **Ley N° 19.628 (vigente) / Ley N° 21.719 modificada por Ley N° 21.855** con vigencia **15 de octubre de 2027** (`effective_date: "2027-10-15"`), `legal_certification: False`, `legal_review_notice` explícito y `voice_audio_retained: False`.
   - Textos legales y borradores contractuales actualizados (`PRIVACY.md`, `PRIVACY_COMPLIANCE_CL_21719.md`, `DPA_TEMPLATE_CL_21719.md`, `BREACH_RESPONSE_PLAYBOOK_CL_21719.md`, `TERMS_OF_SERVICE_DRAFT_CL.md`, `SUBPROCESSORS.md`) reflejando el aplazamiento al **15 de octubre de 2027**, el Consejo Directivo de 5 consejeros de la Agencia de Protección de Datos y avisos explícitos de revisión obligatoria por abogado chileno.
   - Modelo comercial SaaS y economía unitaria (`COMMERCIAL_MODEL.md`) para 5 planes (`FREE`, `STARTER`, `PROFESSIONAL`, `BUSINESS`, `ENTERPRISE`), manteniendo `BILLING_LIVE_ENABLED=false` (Sandbox por defecto), y plan de **3 pilotos chilenos autorizados** (`PILOT.md`).
   - Documentación 1.0 y roadmap 1.1 consolidados (`README.md`, `CHANGELOG.md`, `DOCMIND_ROADMAP.md`, `INDEX.md`).
3. **Problemas encontrados:**
   - `npm audit --omit=dev` detectó inicialmente 1 vulnerabilidad moderada en dependencia transitiva (`sharp -> semver` `7.0.0–7.8.5`, `GHSA-rfgr-cjwv-66j6`).
   - La suite `test_intelligence_and_saas.py` sufría reintentos de conexión Redis (~100 s por carga/borrado cuando Qdrant en memoria estaba activo) porque `backend/tests/conftest.py` mockeaba `process_document.delay` y `dispatch_webhooks.delay`, pero no `worker.index_document.delay` ni `worker.process_vector_deletions.delay`.
4. **Pruebas ejecutadas (suite de verificación final tras los últimos cambios):**
   - `ruff check . tests`, `mypy app`, `bandit -r app -ll -q`, `pip-audit`, `python scripts/authorization_matrix.py`.
   - `python -m app.evaluation.rag --corpus extended --retrieval hybrid --answer-mode generative --min-citation-accuracy 1.0 --min-abstention-accuracy 1.0`.
   - `pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75 -q`.
   - Frontend: `npm audit fix`, `npm audit --omit=dev`, `npm run lint`, `npm run typecheck`, `npm run build`.
   - Infraestructura: `docker compose config -q`.
5. **Resultados observados:**
   - `ruff`: **0 errores**; `mypy`: **0 issues en 91 archivos fuente**; `bandit`: **0 hallazgos**; `pip-audit`: **No known vulnerabilities found** (`exit 0`).
   - `authorization_matrix.py`: **107 rutas** inventariadas y verificadas (`exit 0`).
   - `app.evaluation.rag` (híbrido + generativo): `recall@1=1.0`, `recall@5=1.0`, `mrr=1.0`, `ndcg@5=1.0`, `fact_accuracy=1.0`, `citation_accuracy=1.0`, `faithfulness=1.0`, `abstention_accuracy=1.0`, `cross_tenant_leaks=0`, `conflict_detection=1.0`, `injection_documents_used=0` (12 preguntas, 0 fallos).
   - `pytest` completo: **737 passed, 82 skipped, 0 failed** en 862,18 s, cobertura total **84,93 %** (compuerta >= 75 %). (Omitidas localmente: 82 pruebas dependientes de PostgreSQL live/RLS, Redis server, Tesseract/Poppler o servicios externos live; `test_docker_integration.py` excluido en ejecución unitaria local sin Docker).
   - Frontend: `npm audit --omit=dev` = **0 vulnerabilidades** (`exit 0`), `eslint` limpio, `tsc --noEmit` limpio, `next build` limpio (**22/22 rutas**).
   - `docker compose config -q`: código de salida **0**.
6. **Errores corregidos:**
   - Ejecutado `npm audit fix` en `frontend/` resolviendo `GHSA-rfgr-cjwv-66j6` (`0 vulnerabilities`).
   - Añadidos stubs herméticos en `backend/tests/conftest.py` para `worker.index_document.delay` y `worker.process_vector_deletions.delay`, reduciendo `test_intelligence_and_saas.py` de ~116 s a **6,04 s**.
7. **Riesgos pendientes (dependientes del propietario / servicios externos / revisión profesional):**
   - Revisión legal formal por abogado en Chile de Política de Privacidad, Términos de Servicio, DPA y Playbook antes de comercialización.
   - Credenciales y validación real con proveedores externos (LLM Vertex AI / OpenAI / Gemini, audio Whisper/TTS, S3/KMS, ClamAV en producción, SMTP, Stripe/Mercado Pago/Transbank con `BILLING_LIVE_ENABLED=false` hasta autorización).
   - Validación en entorno **staging** y **producción** real con `TEST_RLS_ENFORCED=1`, `docker-compose.prod.yml`, backups cifrados, Alertmanager y los 3 pilotos autorizados.
8. **Evidencia verificable:**
   - Salidas directas de verificación ejecutadas tras las últimas ediciones de código y dependencias sobre la rama `feat/docmind-1.0-enterprise`.

### Cierre Adicional — Endurecimiento Final en Vivo (Docker Compose, Playwright E2E, RLS PostgreSQL 17, Tesseract 5.5.0, OIDC SSO y Voz WebSocket)
1. **Archivos modificados / creados:**
   - Backend: `backend/app/multimodal/realtime.py`, `backend/app/routers/multimodal.py` (`WS /api/v1/assistant/voice/realtime` bajo `FEATURE_REALTIME_VOICE_ENABLED`), `backend/app/sso.py`, `backend/app/routers/auth.py` (OIDC SSO con PKCE S256 bajo `FEATURE_SSO_OIDC_ENABLED`), `backend/app/limits.py` (`upload_limit` para adjuntos, voz y versiones), `backend/app/security.py`, `backend/app/core.py`, `.env.example` (`147` settings, `0` faltantes), `backend/scripts/authorization_matrix.py` (`APIWebSocketRoute`), `docs/AUTHORIZATION_MATRIX.md` (`111` rutas), `backend/tests/test_tenant_isolation.py`, `backend/tests/test_enterprise_security.py`, `backend/tests/test_multimodal_assistant.py`.
   - Frontend: `frontend/app/onboarding/page.tsx`, `frontend/app/dashboard/page.tsx`, `frontend/app/login/page.tsx`, `frontend/lib/api.ts` (fix `FormData` multipart boundary), `frontend/app/documents/[id]/page.tsx` (polling `jobStatus`, versión `unchanged`, payload `saveField`, badges `field.trust`), `frontend/app/intelligence/page.tsx` (objeto `summary` React 19 y prefijo de documentos), `frontend/app/ask/page.tsx` (guard `orgId`), `frontend/app/privacy/page.tsx`, `frontend/tests/e2e/intelligence.spec.ts`.
2. **Pruebas y resultados observados en esta ronda:**
   - Docker Compose live (`7` servicios): `staging_smoke.py --acceptance` **35/35**, `load_smoke.py --profile 10` **20/20** (`p95=0,669 s`), `ask_load_smoke.py --profile 10` **100/100** (`p95=387 ms`, `0` errores), Playwright E2E **14/14 passed** (1,1 min).
   - PostgreSQL 17.11 real: `test_rls_policies.py` **57/57**, `TEST_RLS_ENFORCED=1` (`docmind_app`) **66 passed, 2 skipped, 0 failed**; backup/restauración `pg_dump` (`268.323 bytes`, SHA-256 `0f337104...`) + `pg_restore` con conteos idénticos (`93/93/81/320/547/2`).
   - Servicios reales en contenedor Linux: Qdrant vivo **1/1**, `redis-server` + Tesseract 5.5.0 + Poppler **14/14**, evaluación de extracción `app.evaluation --min-f1 0.89` **93,0 % micro F1** (`22/22`, `100 %` captura errores, `0` errores silenciosos), `promtool check/test rules` (**13/13** reglas OK).
   - Suite final tras congelación de código: `ruff check . tests`, `mypy app` (`93` archivos), `bandit`, `pip-audit`, `authorization_matrix.py` (`111` rutas), RAG base/extendido, `pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75` (**740 passed, 82 skipped, 0 failed**, cobertura **85,20 %**), frontend `eslint`/`tsc`/`next build` (**23/23** rutas) y `npm audit --omit=dev` (**0 vulnerabilidades**).
