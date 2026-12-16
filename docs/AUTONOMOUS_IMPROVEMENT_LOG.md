# Registro de Mejora Autónoma (Bucle de 10 Iteraciones — DOCMIND AI 1.1)

Rama de desarrollo: `feat/docmind-1.1-autonomous` (partiendo de `main` @ `7d442d3`).

| Iteración | Objetivo | Estado | Commit |
|---|---|---|---|
| 1 | Auditoría CI de `main`, consolidación segura de Dependabot (`#90`–`#99`), `alembic.ini` y fix flake `test_readiness_security.py` | Completada | `54626d6` |
| 2 | Levenshtein exacto rápido (`metrics.py`) e índices SQL compuestos (`0016`) | Completada | `07c6d81` |
| 3 | Ingesta nativa XML DTE del SII Chile (`dte_xml.py`) | Completada | `06e8c2f` |
| 4 | Exportación Markdown/JSON de conversaciones y cobertura profunda de `agent/tools.py` | Completada | `dc0ac33` |
| 5 | API y visor UI de diff entre versiones documentales (`v1` vs `v2`) | Completada | `4f5461a` |
| 6 | Paleta de comandos global (`Ctrl+K` / `Cmd+K`) en `AppShell` | Completada | `b24775e` |
| 7 | Nuevas specs Playwright E2E y auditoría automática WCAG con `@axe-core/playwright` | Completada | `66696f5` |
| 8 | Verificación en vivo Docker (Qdrant, ClamAV EICAR, Moto S3, Mailpit SMTP, resiliencia worker/Redis, RLS Postgres 17 y 17/17 E2E + fix `a11y`/citas) | Completada | `b712724` |
| 9 | Auto-auditoría de regresiones y batería completa de verificación tras cierre (`750 passed`, `86.25 %`) | Completada | `6150ecb` |
| 10 | Consolidación documental, merge fast-forward a `main`, verificación CI/CodeQL (`49933095742` / `49933096037`) y Obsidian | Completada | `75e3db7` |

---

## Iteración 1 — Auditoría CI de `main`, consolidación de dependencias, `alembic.ini` y fix flake CI
- **Hallazgos:** Dependabot tenía 10 PRs abiertos (`#90`–`#99`) y 0 alertas abiertas tras el push a `main` (`7d442d3`); `alembic.ini` emitía `DeprecationWarning` por falta de `path_separator`. Además, en el job `backend-postgres-rls` de CI (`49918256434`, donde `frontend`, `backend` y `backend-postgres` pasaron en verde), falló `tests/test_readiness_security.py::test_answers_from_a_case_the_user_lost_access_to_are_withdrawn` por un flake microsegundo en `str(t)` (el campo `created_at` coincidió con subcadena `"1200"` aunque `turns[1]["withdrawn"]` era `True` y `text`/`citations`/`conflicts` estaban purgados).
- **Cambios:**
  - `backend/pyproject.toml`: pisos compatibles actualizados (`fastapi>=0.165.0,<1`, `openai>=3.58.0,<4`, `pillow>=13.0.0,<14`, `python-multipart>=0.0.34,<1`, `setuptools>=84.2.1`), manteniendo `pypdf>=6.21.2,<7`.
  - `backend/alembic.ini`: añadido `path_separator = os`.
  - `backend/tests/test_readiness_security.py`: exclusión de `created_at` al verificar ausencia de `"1200"` en `turns` (manteniendo validación estricta sobre todos los campos de contenido, citas y conflictos).
  - `frontend/package.json` y `frontend/package-lock.json`: actualizados `next` (`16.5.1`), `eslint-config-next` (`16.5.1`), `@types/react` (`19.3.3`), `@types/node` (`26.6.11`), `eslint` (`10.16.0`).
- **Verificación:** `ruff check . tests`, `mypy app` (`93` archivos), `bandit -r app -ll -q`, `pip-audit --skip-editable` (`0` vulns), `pytest tests/test_env_example.py tests/test_evaluation.py tests/test_enterprise_security.py tests/test_readiness_security.py -q`, frontend `npm run lint`, `npm run typecheck`, `npm run build` (**23/23** rutas en Next.js 16.5.1) y `npm audit` (**0** vulns).

## Iteración 2 — Levenshtein bit-paralelo exacto e índices SQL compuestos (`0016`)
- **Hallazgos:** `edit_distance` en `metrics.py` usaba DP clásico $O(N \cdot M)$ en Python puro (cuello de botella al evaluar contratos de 30 páginas); las tablas `documents`, `audit_logs`, `query_history` y `ai_usage_events` carecían de índices compuestos `(organization_id, [deleted_at], created_at)` para consultas paginadas multi-tenant.
- **Cambios:**
  - `backend/app/evaluation/metrics.py`: algoritmo exacto de Myers bit-paralelo con recorte de prefijo y sufijo comunes para `str` y `list[str]`.
  - `backend/app/models.py` y `backend/alembic/versions/0016_performance_indexes.py`: migración idempotente y reversible con índices `ix_documents_org_deleted_created`, `ix_audit_logs_org_created`, `ix_query_history_org_created` e `ix_ai_usage_events_org_created`.
  - `backend/tests/test_evaluation.py` y `backend/tests/test_enterprise_security.py`: pruebas aleatorias de equivalencia vs DP clásico + roundtrip `0016` downgrade/upgrade.
- **Verificación:** `ruff check . tests`, `mypy app` (`93` archivos), `pytest tests/test_evaluation.py tests/test_enterprise_security.py tests/test_product_enhancements.py -q` (**19 passed, 3 skipped**).

## Iteración 3 — Ingesta nativa XML DTE del SII Chile (`dte_xml.py`)
- **Hallazgos:** Los documentos tributarios electrónicos XML (`.xml` SII Chile `<DTE>`/`<EnvioDTE>`) eran rechazados con `415 UNSUPPORTED_FILE_TYPE`, perdiendo exactitud directa sin OCR.
- **Cambios:**
  - `backend/app/ingestion/dte_xml.py` (nuevo): parser con `defusedxml.ElementTree` (bloqueo XXE/DTD/tags activos), soporte `<DTE>`, `<EnvioDTE>`, `<SetDTE>` y `<Documento>` (con o sin namespace SII), validación módulo-11 de RUT Emisor/Receptor y renderizado canónico paginado.
  - `backend/app/ingestion/formats.py`, `pipeline.py`, `intelligence.py` y `frontend/app/documents/page.tsx`: detección y extracción `.xml`, auto-etiquetado `invoice` + `sii-dte` + `chile-rut`.
  - `backend/tests/test_dte_xml_ingestion.py` (nuevo): pruebas unitarias de Factura 33, Boleta 39, EnvioDTE, RUT inválido, XXE/tags activos y flujo completo API -> worker -> DocMind Assistant.
- **Verificación:** `ruff check . tests`, `mypy app` (`94` archivos), `pytest tests/test_dte_xml_ingestion.py tests/test_multiformat_ingestion.py -q` (**9 passed**), frontend `npm run lint` y `npm run typecheck`.

## Iteración 4 — Exportación auditada de conversaciones y cobertura de `agent/tools.py`
- **Hallazgos:** La exportación de conversaciones en `/assistant` era puramente en memoria del navegador (sin auditoría en servidor ni redacción garantizada para fuentes retiradas), y `backend/app/agent/tools.py` tenía solo `55 %` de cobertura.
- **Cambios:**
  - `backend/app/routers/conversations.py`: nuevo endpoint `GET /api/v1/conversations/{conversation_id}/export` (`format=md|json`) que aplica `_turns()` para redactar fuentes retiradas/sin permiso, incluye citas `[n]` con versión y registra evento de auditoría `conversation.export`.
  - `frontend/app/assistant/page.tsx`: `exportMarkdown()` consume el endpoint auditado con fallback local para turnos no persistidos.
  - `docs/AUTHORIZATION_MATRIX.md` regenerada (`112` rutas).
  - `backend/tests/test_agent_tools_coverage.py` (nuevo): cobertura completa de las 10 herramientas de `tools.py` y exportación MD/JSON con verificación de redacción post-borrado y aislamiento cross-tenant (`403`).
- **Verificación:** `ruff check . tests`, `mypy app` (`94` archivos), `pytest --cov=app.agent.tools tests/test_agent_tools_coverage.py tests/test_docmind_assistant.py tests/test_tenant_isolation.py -q` (**22 passed**, cobertura en `tools.py`: **55 % -> 87 %**), frontend `npm run lint` y `npm run typecheck`.

## Iteración 5 — API y visor UI de diff entre versiones documentales (`v1` vs `v2`)
- **Hallazgos:** El historial de versiones en `/documents/[id]` solo mostraba checksums SHA-256 sin permitir comparar qué cambió entre una versión y la siguiente.
- **Cambios:**
  - `backend/app/routers/documents.py`: nuevo endpoint `GET /api/v1/documents/{document_id}/versions/diff` autorizado por documento y almacenado por `owned_key()`, extrayendo texto de cada versión y devolviendo conteos `added`/`removed`/`changed` y líneas unificadas; `list_document_versions` incluye `version`.
  - `docs/AUTHORIZATION_MATRIX.md` regenerada (`113` rutas).
  - `backend/tests/test_product_enhancements.py`: prueba end-to-end de diff `v1 -> v2`, `409` con una sola versión, `404` por versión inexistente y `403` cross-tenant.
  - `frontend/app/documents/[id]/page.tsx` y `frontend/app/styles.css`: selector de comparación en la pestaña "Versiones" con resaltado de líneas `+`/`-`.
- **Verificación:** `ruff check . tests`, `mypy app` (`94` archivos), `pytest tests/test_product_enhancements.py tests/test_tenant_isolation.py -q` (**17 passed**), frontend `npm run lint` y `npm run typecheck`.

## Iteración 6 — Paleta de comandos global (`Ctrl+K` / `Cmd+K`)
- **Hallazgos:** Navegar entre 23 vistas, proyectos y documentos requería volver al menú lateral en cada salto.
- **Cambios:**
  - `frontend/components/CommandPalette.tsx` (nuevo): modal accesible (`role="dialog"`, `role="listbox"`, `role="option"`), atajo `Ctrl+K` / `Cmd+K`, navegación `ArrowUp`/`ArrowDown`/`Enter`/`Escape`, acceso a las 16 vistas del espacio de trabajo y búsqueda viva con debounce sobre documentos y proyectos autorizados.
  - `frontend/components/AppShell.tsx`, `frontend/components/Nav.tsx` y `frontend/app/styles.css`: montaje global y botón compacto `Buscar… Ctrl+K`.
- **Verificación:** frontend `npm run lint`, `npm run typecheck` y `npm run build` (**23/23** rutas en Next.js 16.5.1) sin errores.

## Iteración 7 — Nuevas specs Playwright E2E y auditoría automática WCAG (`@axe-core/playwright`)
- **Hallazgos:** Faltaban pruebas E2E dedicadas en navegador para las pantallas 1.0 (`/assistant` con DTE XML y citas con versión, `/onboarding`, `/review`, `/settings` MFA, `/audit`, paleta `Ctrl+K`, diff de versiones y auditoría WCAG 2.1 AA automatizada).
- **Cambios:**
  - `frontend/package.json` y `frontend/package-lock.json`: añadido `@axe-core/playwright` en `devDependencies` (`0` vulnerabilidades).
  - `frontend/tests/e2e/assistant.spec.ts` (nuevo): flujo DTE XML -> `/assistant` -> citas `.citation-quote` con versión -> abstención -> botón exportar Markdown.
  - `frontend/tests/e2e/enterprise-flows.spec.ts` (nuevo): `/onboarding`, `Ctrl+K` -> `/projects`, `/settings` (MFA setup), `/review`, `/audit` y diff visual `v1 -> v2` en `/documents/[id]`.
  - `frontend/tests/e2e/accessibility.spec.ts` (nuevo): análisis `@axe-core/playwright` (`wcag2a`, `wcag2aa`) sobre `/login`, `/dashboard`, `/documents`, `/assistant`, `/review`, `/billing`, `/privacy` y `/onboarding` + chequeo responsive `375px`.
- **Verificación:** `npm run lint`, `npm run typecheck`, `npm run build` y `npm audit` limpios; ejecución en vivo contra Compose en la Iteración 8.

## Iteración 8 — Validación real en Docker Compose, corrección WCAG 2.1 AA, fijación de versión de cita y resiliencia
- **Hallazgos:** Al levantar los 10 servicios en Docker Compose (`db` PostgreSQL 17.11, `redis`, `qdrant`, `api`, `worker`, `scheduler`, `web`, `mailpit`, `s3live` Moto, `clamav`), `@axe-core/playwright` detectó contraste insuficiente en `--ink-tertiary`/`--ink-muted` y enlaces sin subrayado dentro de párrafos, y `assistant.spec.ts` reveló que `loadThread()` en `frontend/app/assistant/page.tsx` descartaba `document_version` y `document_url` al recargar el hilo tras el primer mensaje SSE.
- **Cambios:**
  - `frontend/app/styles.css`: ajustados `--ink-tertiary` (`#475569`) y `--ink-muted` (`#526071`), además de subrayado distinguible en enlaces inline de prosa (`link-in-text-block`).
  - `frontend/app/assistant/page.tsx`: preservación de `document_version`, `document_url`, `tables` y `tool_calls` en `loadThread()`.
  - `frontend/tests/e2e/accessibility.spec.ts`: añadido `test.slow()` para absorber compilación/arranque inicial del contenedor `web`.
- **Verificación en vivo contra Compose (`docmind-iter8`):**
  - `test_live_services.py` (Qdrant + ClamAV EICAR + Moto S3 + Mailpit SMTP): **4 passed**.
  - `python -m app.evaluation --min-f1 0.89`: completado en **28 s** (Tesseract 5.5.0 real, `0.6437 s/doc`).
  - PostgreSQL 17.11 RLS: `test_rls_policies.py` (**57 passed**) y 8 suites con `TEST_RLS_ENFORCED=1` (**46 passed, 0 skipped, 0 failed**).
  - Drill de resiliencia: subida de 2 documentos, `docker compose restart worker redis` en caliente y verificación de estado `COMPLETED` en ambos.
  - Suite completa Playwright E2E tras reconstruir `web`: **17 passed** (`1.5m`), con 0 violaciones WCAG 2.1 AA críticas/serias, más `npm run lint` y `npm run typecheck` limpios.

## Iteración 9 — Auditoría interna de paridad, seguridad y congelamiento de código (*code-freeze*)
- **Hallazgos:** Auditoría cruzada entre esquema OpenAPI, clientes frontend, `Settings` en `backend/app/core.py`, `.env.example`, matriz de autorización y `git diff main..HEAD`.
- **Verificación integral sin regresiones:**
  - Contrato OpenAPI ↔ frontend: **`91`** paths OpenAPI, **`70`** paths consumidos desde UI (`MISSING_IN_OPENAPI: []`).
  - Paridad `.env.example` ↔ `Settings`: **`147/147`** campos cubiertos (`MISSING_IN_ENV_EXAMPLE: []`).
  - Matriz de autorización regenerada: **`113`** rutas inventariadas en `docs/AUTHORIZATION_MATRIX.md`; escaneo de secretos en `git diff main..HEAD` sin hallazgos.
  - Análisis estático y dependencias backend: `ruff check . tests`, `mypy app` (`94` archivos), `bandit -r app -ll -q` y `pip-audit --skip-editable` (`0` vulnerabilidades).
  - Evaluación RAG sin costo externo: base híbrida `hashing-256` (`recall@5=0.95`, `citation_accuracy=0.85`, `faithfulness=1.0`, `abstention_accuracy=1.0`, `cross_tenant_leaks=0`, `p50=4.4 ms`) y extendida generativa híbrida (`recall@5=1.0`, `citation_accuracy=1.0`, `faithfulness=1.0`, `abstention_accuracy=1.0`, `cross_tenant_leaks=0`, `conflict_detection=1.0`, `injection_documents_used=0`, `0` fallos).
  - Suite completa backend (`pytest --ignore=tests/test_docker_integration.py --cov=app --cov-fail-under=75 -q`): **750 passed, 82 skipped, 0 failed** en Windows (`86.25 %` cobertura sobre `11.673` sentencias).
  - Frontend: `npm run lint`, `npm run typecheck`, `npm run build` (**23/23** rutas en Next.js 16.5.1) y `npm audit --omit=dev` (**0** vulnerabilidades).

## Iteración 10 — Sincronización documental, merge fast-forward a `main` y verificación remota de CI/CodeQL
- **Cambios:**
  - Actualizados [`docs/CHANGELOG.md`](CHANGELOG.md), [`docs/DOCMIND_ROADMAP.md`](DOCMIND_ROADMAP.md), [`docs/KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md), [`docs/FINAL_AUDIT_AND_READINESS_REPORT.md`](FINAL_AUDIT_AND_READINESS_REPORT.md), [`README.md`](../README.md) y este registro con todas las métricas y capacidades verificadas tras las iteraciones 1–9.
- **Integración:** Merge fast-forward de `feat/docmind-1.1-autonomous` sobre `main` (`75e3db7`), push a `origin/main` y validación remota verde en GitHub Actions `CI` (`49933095742`: `backend`, `frontend`, `backend-postgres`, `backend-postgres-rls`, `docker`, `e2e` en `success`) y `CodeQL` (`49933096037`: `javascript-typescript`, `python` en `success`), más registro en Obsidian `1_Projects/DOCMIND_AI.md`.
