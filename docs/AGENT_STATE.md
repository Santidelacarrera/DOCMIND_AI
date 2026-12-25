# DocuMind AI 2.0: estado del trabajo del agente

Fuente única de verdad del programa "DOCMIND AI 2.0" (prompt maestro de Santiago, 24 dic 2026). Cada sesión
la lee al empezar y la actualiza al cerrar cada bloque. Etiquetas permitidas: `Implementado` (funciona de
punta a punta y con pruebas que pasan), `Parcial`, `Defectuoso`, `No implementado`, `Bloqueado` (dependencia
externa real).

Regla de trabajo: un bloque lógico por PR en una rama propia, que se fusiona a `main` solo con todos los
checks requeridos en verde en el commit exacto (el check «Graphify» es de una app externa y no cuenta). QA y
seguridad revisan cada diff y sus notas vuelven como mejoras. Un PR con código sensible (migraciones, auth,
permisos, aislamiento entre tenants, SQL o filtros de búsqueda, subida de archivos, webhooks, agente) espera
además el OK de QA y de seguridad al commit exacto antes de fusionarse; uno solo de documentación o pruebas se
fusiona al quedar en verde. Nada en producción ni en staging, sin gasto, sin credenciales inventadas; los datos
sintéticos van etiquetados.

El detalle de configuración pendiente de producción se lleva fuera de este repositorio.

## Fase 0: auditoría inicial (24 dic 2026, `main` en `8369c66`)

### Repositorio

- `main` limpio en `8369c66` (merge de #219). Rama `dev` no existe: se trabaja con ramas `claude/*` contra `main`.
- PRs abiertos:
  - **#220** (`claude/auditar-esquemas`, mejora 73): script `scripts/audit_saved_schemas.py` que lista versiones de
    esquema guardadas que hoy se rechazarían, y extrae `schema_problem()` en `app/routers/schemas.py`. Útil y
    acotado; lo llevó otro hilo, con OK de QA y de seguridad. Fusionado en `main` el 24 dic (`ff89acd`),
    junto con #221 y #224.
  - **#108** (borrador "NO MERGEAR"): propuesta del contrato `extraction.v1` en `docs/contracts/`. Es una
    propuesta de diseño de dic 21; el código real ya valida esquemas y evidencia por otro camino. Decisión: no
    se integra; se mantiene como referencia.
- 140 ramas remotas, casi todas de PRs ya fusionados (#99 a #219).

### Stack real (contrastado con el código)

| Pieza | En el código | Nota |
|---|---|---|
| API | FastAPI, `backend/app/main.py`, 14 routers en `app/routers/`, ~110 rutas bajo `/api/v1` | OpenAPI automático |
| Web | Next.js 16.5 + React 19.3, 22 páginas en `frontend/app/` | Pruebas: e2e Playwright y unitarias con `node --test` |
| Base de datos | PostgreSQL 17 (SQLAlchemy 2, Alembic 0001–0017); SQLite en pruebas | RLS escrita y probada en CI (job `backend-postgres-rls`) |
| Colas | Celery + Redis (`app/worker.py`), estados PENDING/PROCESSING/COMPLETED/FAILED, reintentos idempotentes | |
| Vectores | Qdrant (`app/ingestion/vectorstore.py`) con `organization_id` y `project_id` dentro del filtro | |
| OCR | Tesseract + Poppler (`app/ocr.py`), confianza por palabra | |
| RAG | Híbrido BM25 + vectores + RRF + reranking, respuesta extractiva o generativa verificada (`app/rag/`) | |
| Auth | Sesión propia + MFA TOTP + SSO OIDC + API keys con scopes | |
| CI | `ci.yml` (backend SQLite, backend PostgreSQL, PostgreSQL con RLS, frontend, e2e), `codeql.yml`, `security-audit.yml` | Puertas de calidad de extracción y RAG |

### Pruebas ejecutadas en la auditoría

| Dónde | Qué | Resultado |
|---|---|---|
| Local (contenedor, Python 3.13) | `pytest -q` del backend sobre `8369c66` | 1106 pasaron, 97 omitidas, 1 falla solo local: `test_celery_redis.py::test_worker_killed_with_sigkill_mid_job_is_recovered` (el worker del contenedor no llega al paso a tiempo; en CI pasa) |
| CI (GitHub Actions) | Suite completa sobre `8369c66` | [CI en verde](https://github.com/Santidelacarrera/DOCMIND_AI/actions/runs/51647666598) (backend SQLite, PostgreSQL, PostgreSQL con RLS, frontend, e2e, docker) |
| Staging / producción | — | no se ejecuta desde aquí (no se despliega ni se cambian variables) |

## Matriz de estado

### Etapa A: estabilización y núcleo

| Ítem | Estado | Evidencia | Qué falta |
|---|---|---|---|
| OCR (escaneados, baja resolución, confianza por palabra, vínculo texto↔página) | Parcial | `app/ocr.py`, `tests/test_ocr_word_confidence.py`, CER 0,5 % en factura escaneada sintética | Corrección de inclinación, páginas vacías marcadas, sellos; tablas en escaneados (mejora 22) |
| Extracción con revisión humana, valor original vs corregido, confianza | Implementado | `ExtractionField.original_value` + historial completo por campo (`extraction_field_corrections`, migración 0019, `GET /extraction-fields/{id}/history`, botón «Historial» en el documento); `tests/test_review_workflow.py`, `tests/test_field_corrections.py` | Confianza calibrada con datos reales (bloqueado por documentos reales) |
| Reglas de consistencia de extracción | Parcial | `app/validation.py`, RUT módulo 11 (`app/rut.py`) | Reglas cruzadas (neto + IVA = total) configurables |
| Búsqueda híbrida con filtros | Parcial | `/ask` híbrido; `GET /documents` filtra por `q`, categoría, etiqueta, proyecto, estado y, desde el bloque 2, por RUT, folio, campo/valor, montos y fechas de la última extracción (`app/field_index.py`, migración 0018, `tests/test_field_search.py`, UI en Documentos) | Filtros por valor extraído en `/ask` y en el chat; el filtro `tag` todavía se aplica después del límite de 100 |
| Chat IA con citas y abstención | Parcial | Corpus base y extendido de las puertas de CI: citas 1,0 y abstención 1,0. Corpus de paráfrasis con el embedder semántico: citas 3/8 y 1 cita errónea (`docs/RAG_EVALUATION_REPORT.md`, sección 2.3); `tests/test_word_and_citations.py` | Paráfrasis (mejoras 24 y 55); etiqueta explícita encontrado / inferido / no confirmado por afirmación |
| Colas y workers (reintentos, idempotencia, aislamiento de fallos) | Implementado | `tests/test_worker.py`, `tests/test_reliability.py`, `tests/test_celery_redis.py` (Redis real en CI) | — |
| RBAC y auditoría | Parcial | Roles por organización y proyecto, scopes de API key, `AuditLog`; `tests/test_project_authorization.py` | Permisos por carpeta y por documento-acción; rol "admin de plataforma" |
| Rendimiento y costos (cuotas de IA por tenant) | Parcial | Planes y tope de costo por job (`app/plans.py`, `AiUsageEvent`) | Cuota por usuario |
| Staging smoke (`staging_smoke.py --acceptance`) | Bloqueado | Requiere URL y credenciales de staging; no se despliega desde aquí | Lo ejecuta Santiago |

### Etapa B: inteligencia documental

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M1 Comparador inteligente | Parcial | `POST /documents/compare` (entidades, fechas, montos, conflictos), export JSON/CSV; `GET /documents/{id}/versions/diff` | Diff estructural por cláusula, severidad, export PDF/DOCX, UI visual |
| M2 Extracción personalizada | Parcial | Esquemas por organización con versiones (`/schemas`), plantillas, página `schemas` | Editor sin código de campos (tipo, validación, confianza mínima, normalización) |
| M3 Clasificación automática | Parcial | `classify_document` por reglas fijas | Categorías y reglas por empresa, corrección humana, bandeja de pendientes |
| M4 Duplicados y versiones | Parcial | Duplicado exacto por SHA-256 al subir; versiones sin sobrescribir; desde el bloque M4: `GET /documents/{id}/duplicates` con archivo idéntico en cualquier proyecto, texto casi idéntico o parecido (SimHash, migración 0020) y mismo folio + RUT; pestaña «Duplicados»; `tests/test_duplicates.py` | Similitud semántica con embeddings; alerta automática al subir (llega con M12); umbrales medidos solo con texto sintético |
| M5 Línea de tiempo documental | No implementado | Solo la herramienta del agente `extract_dates_and_deadlines` | Todo |
| M6 Chat multidocumento | Parcial | `/ask` y asistente aceptan `document_ids` (hasta 25) o proyecto | Selección por carpeta/cliente, modos comparar / contradicciones / obligaciones |
| M7 Informes PDF/DOCX | No implementado | Resúmenes y exportes JSON/CSV/XLSX | Plantillas e informes PDF/DOCX con citas |

### Etapa C: agente y automatización

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M8 Agente autónomo | Parcial | `app/agent/` (orquestador por intenciones, 10 herramientas reales, acciones sensibles con confirmación `AgentPendingAction`, costo) | Planificador de subtareas, trabajos largos asíncronos con progreso y reanudación, generar Excel |
| M11 Calendario | No implementado | — | Todo |
| M12 Alertas automáticas | No implementado | Solo alertas operativas de Prometheus | Reglas de usuario y notificaciones internas |
| M13 Flujos de aprobación | Parcial | Revisión y aprobación de extracción (un paso) | Workflows configurables multietapa |
| M15 Bandeja de correo | No implementado | — | Requiere cuentas de correo autorizadas (credenciales) |
| M18 Automatizaciones por eventos | No implementado | Webhooks salientes | Motor evento→condición→acción |

### Etapa D: inteligencia empresarial e integración

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M9 Análisis estadístico | Parcial | Herramienta `aggregate_amounts` del agente | Endpoint y UI con series y marca de baja confianza |
| M16 Exportación avanzada | Parcial | JSON/CSV/XLSX de extracción, comparación y conversaciones (con neutralización de fórmulas) | DOCX/PDF, export de búsquedas y estadísticas |
| M17 API empresarial | Implementado | `/api/v1`, OpenAPI, API keys con scopes, rate limiting, auditoría, webhooks firmados con protección SSRF; `tests/test_tenant_isolation.py`, `tests/test_webhook_ssrf.py` | Webhooks por más eventos (llegarán con M18) |
| M22 Panel financiero | No implementado | — | Todo |
| Dashboard principal | Parcial | `GET /dashboard/summary`, página `dashboard` | Alertas y jobs del agente (llegan con M8/M12) |

### Etapa E: módulos especializados

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M19 Tributario chileno | Parcial | Plantilla `dte_cl`, ingesta de DTE XML, RUT módulo 11 | Folios repetidos, cálculo y cuadratura de IVA, agrupación por proveedor, export contable |
| M20 Jurídico | Parcial | Proyecto = expediente, consulta por expediente (`docs/CASE_QUERY.md`) | ROL, tribunal, partes, plazos procesales |
| M21 Riesgos contractuales | No implementado | — | Todo |
| M14 Firma electrónica | No implementado | — | Adaptadores; validez jurídica requiere proveedor real |
| M10 Voz | Parcial | `/assistant/voice/transcribe` y `/synthesize`, proveedores intercambiables | Disparo de tareas del agente por voz |

### Seguridad transversal

| Ítem | Estado | Evidencia |
|---|---|---|
| Aislamiento entre tenants (API, SQL, Qdrant, archivos, exportes, webhooks) | Implementado | `tests/test_cross_org_negative.py`, `tests/test_tenant_isolation.py`, `cross_tenant_leaks` 0 en la evaluación RAG |
| RLS PostgreSQL como segunda barrera | Parcial | Políticas en todas las tablas de tenant, probadas en CI (`backend-postgres-rls`); su activación por entorno se sigue fuera del repositorio |
| Archivos (extensión, MIME real, tamaño, contenido activo, zip bombs) | Implementado | `tests/test_ingestion.py`, `tests/test_hardening_audit.py` |
| Prompt injection | Implementado | `app/rag/safety.py`, `tests/test_prompt_injection.py`, corpus extendido |
| Ley 21.719 | Parcial | `docs/PRIVACY_COMPLIANCE_CL_21719.md`; requiere validación jurídica |

## Bloqueos y pendientes externos

| Pendiente | Qué destraba |
|---|---|
| Configuración de producción del propietario | Se sigue fuera de este repositorio |
| Cuenta de un proveedor LLM real (Vertex u otro) | Extracción y evaluación con un modelo real |
| 30–50 documentos reales anonimizados (mejora 41) | Evaluación con datos reales |
| Holdout real de al menos 100 campos | Calibrar la confianza (hoy apagada; ECE 0,124 en el corpus sintético) |
| Documentos reales | Medir los límites `FIELDS_TOO_DEEP` (8 niveles) y `FIELDS_TOO_LARGE` (200.000 aplicaciones) |
| Traducción de eventos de Stripe, Mercado Pago y Transbank (#186, mejora 53) y sus credenciales de prueba | Cobros reales: hoy un evento real se rechaza (falla cerrado) |
| Prueba de caída y recuperación de Redis (#200) | Confirmar la recuperación de colas ante una caída del broker |
| `pillow` 13.1.0 en PyPI | Quitar el ignore de CVE-2026-137940 en `pip-audit` de CI (mejora 9) |
| Cuentas de correo autorizadas (M15), proveedor de firma (M14), proveedor de voz real (M10) | Integraciones reales de esos módulos |
| URL y credenciales de staging | `staging_smoke.py --acceptance` |

## Plan de bloques (orden de ejecución)

Desde el 25 dic, Santiago autorizó hasta 6 agentes en paralelo: este hilo más hasta 4 subagentes, cada uno en su
worktree y su rama (el sexto es el hilo de mejoras). Este archivo y el orden de las migraciones los lleva solo este
hilo; los subagentes no crean migraciones.

| Bloque | PR | Estado |
|---|---|---|
| Fase 0 | #222, #225 | En `main` |
| Etapa A: filtros por valores extraídos (migración 0018) | #223 | En `main` (`10ae64e`) |
| Etapa A: historial de correcciones (migración 0019) | #228 | En `main` (`80df192`) |
| Etapa A: ajustes por notas de QA y seguridad a #223/#228 | #237 | Revisión |
| M4 casi duplicados (migración 0020) | este bloque | Revisión |
| M21 riesgos contractuales | #232 | Revisión |
| M1 comparador por cláusulas, DOCX/PDF | #233 | Revisión |
| M5 línea de tiempo | #234 | Revisión |
| M7 informes PDF/DOCX | #235 | Revisión |

Siguientes, en orden: M3 clasificación configurable (tabla nueva), M9 + M22 estadísticas y panel financiero (sobre
el índice de valores), M19 tributario chileno (folios repetidos, cuadratura de IVA), M6 chat multidocumento, M2
editor de campos, M13 flujos de aprobación, M12 alertas, M11 calendario, M8 agente con trabajos largos, M18
automatizaciones, M16 exportación, M20 jurídico, M14 firma, M10 voz, M15 correo.

### Mejoras anotadas por QA y seguridad (programa 2.0)

- Backfill de 0018 lee todas las corridas completadas de una vez: hacerlo por lotes si la base crece (seguridad, b).
- Configuración de criterios de M21 guardada en el servidor por organización: necesita tabla `contract_risk_profiles`.
- Informes guardados o programados de M7: necesitan tabla `reports`.
- Línea de tiempo de M5 sin tope de 100 documentos: necesitaría eventos materializados.

## Registro de sesiones

### Sesión 1 (24 dic 2026)

- Fase 0: auditoría y este archivo (PR #222).
- Suite local de base sobre `8369c66`: 1106 passed, 97 skipped. `test_celery_redis.py::test_worker_killed_with_sigkill_mid_job_is_recovered` falla solo en este contenedor (el worker no llega al paso a tiempo); en CI pasa.
- Bloque 2: filtros por valores extraídos. Tabla `document_field_index` (migración `0018`, aditiva, con RLS y relleno), escrita al guardar una extracción, actualizada al corregir un campo, borrada con el documento y restaurada con él. Pruebas: `tests/test_field_search.py` (normalización, filtros, correcciones, borrado, aislamiento entre tenants, migración ida y vuelta). Suite local: 1141 passed, 99 skipped.
- Bloque 3: historial completo de correcciones por campo (tabla `extraction_field_corrections`, migración `0019` aditiva con RLS y relleno desde la última corrección guardada). Pruebas: `tests/test_field_corrections.py` (orden, confirmaciones, aislamiento, borrado y purga, migración).
- Bloque 4 (M4): huella SimHash del texto (palabras y pares de palabras, primeras 20.000 palabras) en `documents.text_simhash` (migración `0020`), `GET /documents/{id}/duplicates`, pestaña «Duplicados». Umbrales medidos en un texto sintético de 93 palabras: una palabra cambiada mueve 0 a 6 bits, un texto distinto 15 a 25.
- Módulos de subagentes (M21, M1, M5, M7) revisados por este hilo y abiertos como #232–#235. CodeQL marcó en #233 y #235 una clase de caracteres XML; se cambió por una función por punto de código.
- Siguiente tarea exacta: M3 (clasificación configurable por empresa, migración 0021) y M9 + M22 con subagentes cuando haya cupo.
