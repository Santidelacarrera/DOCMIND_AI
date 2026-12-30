# DocuMind AI 2.0: estado del trabajo del agente

Fuente única de verdad del programa "DOCMIND AI 2.0" (prompt maestro de Santiago, 24 dic 2026). Cada sesión
la lee al empezar y la actualiza al cerrar cada bloque. Etiquetas permitidas: `Implementado` (funciona de
punta a punta y con pruebas que pasan), `Parcial`, `Defectuoso`, `No implementado`, `Bloqueado` (dependencia
externa real).

**Última actualización: 29 dic 2026, `main` en `8a8ae80` (#262 y #263); #264 agrega la migración 0025.** La matriz de estado y el cierre del
programa están verificados contra el código y las pruebas de ese commit.

Regla de trabajo: un bloque lógico por PR en una rama propia, que se fusiona a `main` solo con todos los
checks requeridos en verde en el commit exacto (el check «Graphify» es de una app externa y no cuenta). QA y
seguridad revisan cada diff y sus notas vuelven como mejoras. Un PR con código sensible (migraciones, auth,
permisos, aislamiento entre tenants, SQL o filtros de búsqueda, subida de archivos, webhooks, agente) espera
además el OK de QA y de seguridad al commit exacto antes de fusionarse; uno solo de documentación o pruebas se
fusiona al quedar en verde. Nada en producción ni en staging, sin gasto, sin credenciales inventadas; los datos
sintéticos van etiquetados.

El detalle de configuración pendiente de producción se lleva fuera de este repositorio.

## Fase 0: auditoría inicial (24 dic 2026, `main` en `8369c66`)

Esta sección es la foto del punto de partida y no se reescribe; el estado vigente está en la matriz de estado y
en el cierre del programa.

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
| API | FastAPI, `backend/app/main.py`, 14 routers en `app/routers/`, ~110 rutas bajo `/api/v1` | OpenAPI automático. Al 28 dic: 27 routers y 151 rutas bajo `/api/v1` |
| Web | Next.js 16.5 + React 19.3, 22 páginas en `frontend/app/` | Pruebas: e2e Playwright y unitarias con `node --test`. Al 28 dic: 31 páginas |
| Base de datos | PostgreSQL 17 (SQLAlchemy 2, Alembic 0001 a 0017); SQLite en pruebas | RLS escrita y probada en CI (job `backend-postgres-rls`). Al 28 dic: migraciones 0001 a 0022 |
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
| Staging / producción | Nada | no se ejecuta desde aquí (no se despliega ni se cambian variables) |

## Matriz de estado (28 dic 2026, `main` en `69c7c9c`)

### Etapa A: estabilización y núcleo

| Ítem | Estado | Evidencia | Qué falta |
|---|---|---|---|
| OCR (escaneados, baja resolución, confianza por palabra, vínculo texto↔página) | Parcial | `app/ocr.py`, `tests/test_ocr_word_confidence.py`, CER 0,5 % en factura escaneada sintética; PDF mixto con una página escaneada en el corpus de evaluación | Corrección de inclinación, páginas vacías marcadas, sellos; tablas en escaneados |
| Extracción con revisión humana, valor original vs corregido, confianza | Implementado | `ExtractionField.original_value` + historial completo por campo (`extraction_field_corrections`, migración 0019, `GET /extraction-fields/{id}/history`, botón «Historial» en el documento); `tests/test_review_workflow.py`, `tests/test_field_corrections.py` | Confianza calibrada con datos reales (bloqueado por documentos reales) |
| Reglas de consistencia de extracción | Parcial | `app/validation.py`, RUT módulo 11 (`app/rut.py`); la cuadratura neto + IVA + exento = total de los DTE está en Tributario (M19, `app/tax_cl.py`) | Reglas cruzadas configurables dentro de la extracción misma |
| Búsqueda híbrida con filtros | Parcial | `/ask` híbrido; `GET /documents` filtra por `q`, categoría, etiqueta, proyecto, estado, RUT, folio, campo/valor, montos y fechas de la última extracción (`app/field_index.py`, migración 0018, `tests/test_field_search.py`, UI en Documentos); el chat multidocumento acota por documentos, proyecto, etiqueta o categoría (M6) | Filtros por valor extraído en `/ask` y en el chat; el filtro `tag` de `GET /documents` todavía se aplica después del límite de 100 |
| Chat IA con citas y abstención | Parcial | Corpus base y extendido de las puertas de CI: citas 1,0 y abstención 1,0. Corpus de paráfrasis con el embedder semántico: citas 3/8 y 1 cita errónea (`docs/RAG_EVALUATION_REPORT.md`, sección 2.3); `tests/test_word_and_citations.py` | Paráfrasis; etiqueta explícita encontrado / inferido / no confirmado por afirmación |
| Colas y workers (reintentos, idempotencia, aislamiento de fallos) | Implementado | `tests/test_worker.py`, `tests/test_reliability.py`, `tests/test_celery_redis.py` (Redis real en CI); el worker corre con el pool prefork, donde aplican los topes de tiempo (#245) | Nada |
| RBAC y auditoría | Parcial | Roles por organización y proyecto, scopes de API key, `AuditLog`; `tests/test_project_authorization.py` | Permisos por carpeta y por documento-acción; rol "admin de plataforma" |
| Rendimiento y costos (cuotas de IA por tenant) | Parcial | Planes y tope de costo por job (`app/plans.py`, `AiUsageEvent`); cada paso de un plan del agente vuelve a revisar cuota y presupuesto (M8) | Cuota por usuario |
| Staging smoke (`staging_smoke.py --acceptance`) | Bloqueado | Requiere URL y credenciales de staging; no se despliega desde aquí | Lo ejecuta Santiago |

### Etapa B: inteligencia documental

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M1 Comparador inteligente | Implementado | `POST /documents/compare` con `clause_comparison` (alineación por cláusula, severidad alta/media/baja con su criterio, montos, plazos, fechas, RUT, obligaciones y negaciones), `format=docx`, `pdf` y `xlsx`, `GET /documents/{id}/versions/diff` con `clause_diff`, presupuesto de trabajo por consulta con `alignment.truncated`; `app/clause_compare.py`, `tests/test_compare_clauses.py`, página `intelligence` (PRs #233 y #250) | Un solo lector de montos y fechas compartido con los otros módulos |
| M2 Extracción personalizada | Implementado | Editor de campos sin código en la página `schemas` (`components/SchemaFieldEditor.tsx`), claves `x-min-confidence` y `x-normalize`, `POST /schemas/preview` (con `document_id`, validación en proceso aparte con tope de 2 s y `503 VALIDATION_UNAVAILABLE`); `tests/test_schema_editor.py`, `frontend/tests/unit/schemaEditor.test.ts` (PR #244) | Nada dentro del alcance del módulo |
| M3 Clasificación automática | Implementado | Reglas por organización (`/classification/rules`, migración 0021), prueba contra un documento, bandeja de pendientes, confirmar o cambiar, reclasificar por lotes, origen de la categoría (`category_source`); `app/classification.py`, `tests/test_classification.py`, página `classification` (PR #246) | Nada dentro del alcance del módulo |
| M4 Duplicados y versiones | Implementado | Duplicado exacto por SHA-256 al subir; versiones sin sobrescribir; `GET /documents/{id}/duplicates` (archivo idéntico en cualquier proyecto, texto casi idéntico o parecido por SimHash, migración 0020, mismo folio + RUT; facturas de una misma plantilla con folio distinto bajan a «parecido»); pestaña «Duplicados»; `tests/test_duplicates.py` (PRs #238 y #249) | Similitud semántica con embeddings; aviso automático al subir; umbrales medidos solo con texto sintético |
| M5 Línea de tiempo documental | Implementado | `GET /timeline` (campos con fecha y fechas del texto, tipo de evento, página y fragmento literal, verificado o no); `app/timeline.py`, `tests/test_timeline.py`, página `timeline` (PR #234) | Quitar el tope de 100 documentos por consulta (necesitaría eventos materializados) |
| M6 Chat multidocumento | Implementado | `POST /ask/multidoc` con modos `answer`, `compare`, `contradictions` y `obligations`; alcance por documentos (hasta 25), proyecto, etiqueta o categoría; cada hallazgo con documento, página y fragmento verificado; `app/rag/multidoc.py`, `tests/test_multidoc_modes.py`, página `ask` (PRs #243 y #260) | Selección por carpeta o cliente (el modelo de datos no tiene carpetas ni clientes); rendimiento con 25 documentos |
| M7 Informes PDF/DOCX | Implementado | `POST /reports` y `GET /reports/templates` (ejecutivo, vencimientos, financiero, auditoría de extracción) en JSON, DOCX y PDF con citas; `app/reports/`, `app/report_render.py`, `tests/test_reports.py`, página `reports` (PR #235) | Informes guardados o programados (necesitan una tabla `reports`) |

### Etapa C: agente y automatización

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M8 Agente autónomo | Implementado | `app/agent/` (orquestador, herramientas reales, acciones sensibles con confirmación) y planes de 1 a 8 pasos: `/assistant/plans` (crear, listar, ver, correr, cancelar, Excel), trabajos largos en Celery con progreso, cancelación y reanudación sin repetir pasos; `app/routers/agent_plans.py`, `tests/test_agent_plans.py`, `components/AgentPlanPanel.tsx` (PR #258) | Tablas propias para planes y pasos (hoy usan `agent_pending_actions`); probar el planificador con un modelo real |
| M11 Calendario | Implementado | `GET /calendar` (eventos por día) y `GET /calendar.ics` (RFC 5545, descarga autenticada y auditada); `app/doc_calendar.py`, `tests/test_calendar.py`, página `calendar` (PR #253) | Suscripción o sincronización con calendarios externos |
| M12 Alertas automáticas | Implementado | Reglas por organización (`/alerts/rules`, migración 0022), evaluación al guardar una extracción, al fallar un job y cada hora para vencimientos, bandeja por persona y contador en el menú; `app/alerts.py`, `tests/test_alerts.py`, página `alerts` (PR #247) | Solo avisos internos; sin envío por correo |
| M13 Flujos de aprobación | Implementado | #255: flujos multietapa por organización (1 a 6 etapas, rol mínimo o personas nombradas, separación de funciones) con solicitudes y decisiones por documento que no se pueden esquivar cambiando de flujo ni de categoría (migración 0023); ajustes con versiones nuevas del documento en #262 y #264; `tests/test_approvals.py` | — |
| M15 Bandeja de correo | Bloqueado | Nada | Requiere cuentas de correo autorizadas |
| M18 Automatizaciones por eventos | Implementado | #257: reglas "evento → condición → acción" de vocabulario cerrado (etiquetar, asignar categoría, abrir una aprobación, enviar a un webhook ya registrado), sin bucles y con prueba en seco (migración 0024); `tests/test_automations.py` | Aviso interno como acción, retención propia del historial, auditar el flujo elegido por una regla |

### Etapa D: inteligencia empresarial e integración

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M9 Análisis estadístico | Implementado | `GET /finance/summary`, `/finance/outliers` y `/finance/export`: series mensuales, proveedores por RUT, cuantiles y atípicos con su documento, marca de valores con baja confianza o corregidos a mano; `app/finance_stats.py`, `tests/test_finance.py` (PR #241) | Nada dentro del alcance del módulo |
| M16 Exportación avanzada | Implementado | `GET /documents/export` (CSV, XLSX, DOCX y PDF con los filtros de la lista de documentos), `GET /documents/{id}/export` suma DOCX y PDF con evidencia; `app/exporting.py`, `tests/test_export_advanced.py`, `frontend/tests/unit/exporting.test.ts` (PR #254) | Nada dentro del alcance del módulo |
| M17 API empresarial | Implementado | `/api/v1`, OpenAPI, API keys con scopes, rate limiting, auditoría, webhooks firmados con protección SSRF; `tests/test_tenant_isolation.py`, `tests/test_webhook_ssrf.py` | Webhooks por más eventos (llegan con M18, PR #257) |
| M22 Panel financiero | Parcial | Página `finance` con indicadores, gráfico mensual en SVG, proveedores, atípicos, filtros y exportación CSV/Excel; solo pesos chilenos y un monto por documento (PR #241) | Las notas de crédito suman en vez de restar (en Tributario sí restan); el tope de filas puede dejar un documento a medias |
| Dashboard principal | Parcial | `GET /dashboard/summary`, página `dashboard`; contador de alertas sin leer en el menú (M12) | El panel no muestra avisos de alertas ni planes del agente |

### Etapa E: módulos especializados

| Módulo | Estado | Evidencia | Qué falta |
|---|---|---|---|
| M19 Tributario chileno | Implementado | `GET /tax/cl/review` (folio repetido, IVA distinto del 19 %, exento con IVA, cuadratura, RUT inválido; cada hallazgo con evidencia, o «no evaluable» con la razón), `/tax/cl/suppliers`, `/tax/cl/export` estilo libro de compras; plantilla `dte_cl` e ingesta de DTE XML; `app/tax_cl.py`, `tests/test_tax_cl.py`, página `tax` (PR #242) | Ajustes anotados por QA (campo genérico de tipo, monedas en el resumen de proveedores) |
| M20 Jurídico | Implementado | `GET /legal/cl/projects/{id}/case` (ROL, RIT, RUC, tribunal, partes, materia, conflictos) y `GET /legal/cl/deadlines` (plazos en días hábiles o corridos, feriados 2024 a 2027), siempre con `needs_human_review`; `app/legal_cl.py`, `tests/test_legal_cl.py`, página `legal` (PR #251) | Feriado judicial de febrero, feriados regionales y suspensiones decretadas |
| M21 Riesgos contractuales | Implementado | `GET /documents/{id}/contract-risks` (doce categorías, severidad con criterio escrito, cláusula literal y página), `GET /contract-risks/categories`, export CSV/XLSX; `app/contract_risk.py`, `tests/test_contract_risk.py`, página `risks` (PRs #232 y #248) | Criterios guardados en el servidor por organización (necesitan una tabla `contract_risk_profiles`) |
| M14 Firma electrónica | Bloqueado | Nada | Requiere un proveedor real de firma y su validez jurídica |
| M10 Voz | Implementado | `/assistant/voice/transcribe` y `/synthesize` con proveedores intercambiables; `POST /assistant/voice/command` ejecuta la orden por la misma vía que una escrita y nunca confirma una acción sensible por voz; `tests/test_voice_command.py`, `frontend/tests/unit/voice-command.test.ts` (PR #252) | Probar con un proveedor de voz real |

### Seguridad transversal

| Ítem | Estado | Evidencia |
|---|---|---|
| Aislamiento entre tenants (API, SQL, Qdrant, archivos, exportes, webhooks) | Implementado | `tests/test_cross_org_negative.py`, `tests/test_tenant_isolation.py` (recorre todas las rutas de la app, también las de los módulos nuevos), una prueba de aislamiento entre organizaciones en cada módulo 2.0, `cross_tenant_leaks` 0 en la evaluación RAG |
| RLS PostgreSQL como segunda barrera | Implementado (código y CI) | Políticas en todas las tablas de tenant, también 0018 a 0022 (`app/rls.py`), probadas en CI (`backend-postgres-rls`) |
| Archivos (extensión, MIME real, tamaño, contenido activo, zip bombs) | Implementado | `tests/test_ingestion.py`, `tests/test_hardening_audit.py` |
| Prompt injection | Implementado | `app/rag/safety.py`, `tests/test_prompt_injection.py`, corpus extendido; el texto de documentos nunca cambia un plan del agente (M8) |
| Exportes de hoja de cálculo | Implementado | `api_support.neutralize_formula` y `strip_xml_illegal` en los exportes CSV/XLSX |
| Ley 21.719 | Parcial | `docs/PRIVACY_COMPLIANCE_CL_21719.md`; requiere validación jurídica |

## Bloqueos y pendientes externos

| Pendiente | Qué destraba |
|---|---|
| Configuración de producción del propietario | Se sigue fuera de este repositorio |
| URL y credenciales de staging | `staging_smoke.py --acceptance` (lo ejecuta Santiago) |
| Cuenta de un proveedor de modelos real y 30 a 50 documentos reales anonimizados | Medición con documentos reales: extracción, RAG con paráfrasis, calibración de la confianza (holdout de al menos 100 campos; hoy apagada, ECE 0,124 en el corpus sintético) y los límites `FIELDS_TOO_DEEP` y `FIELDS_TOO_LARGE` |
| Credenciales reales (y de prueba) de las pasarelas de pago, y traducción de sus eventos | Cobros reales: hoy un evento real se rechaza (falla cerrado) |
| Proveedor real de firma electrónica | M14 |
| Cuentas de correo autorizadas | M15 |
| Proveedor de voz real | Probar M10 de punta a punta fuera de las pruebas |
| Prueba de caída y recuperación de Redis | Confirmar la recuperación de colas ante una caída del broker |

## Plan de bloques (orden de ejecución)

Desde el 25 dic, Santiago autorizó varios agentes en paralelo (hasta 6, y luego uno por módulo restante), cada uno
en su worktree y su rama. Este archivo y el orden de las migraciones los lleva solo el hilo 2.0; los subagentes no
crean migraciones.

| Bloque | PR | Estado |
|---|---|---|
| Fase 0 | #222, #225 | En `main` |
| Etapa A: filtros por valores extraídos (migración 0018) | #223 | En `main` (`10ae64e`) |
| Etapa A: historial de correcciones (migración 0019) | #228 | En `main` (`80df192`) |
| Etapa A: ajustes por notas de QA y seguridad a #223 y #228 | #237 | En `main` (`677402e`) |
| M4 casi duplicados (migración 0020) | #238; ajuste #249 | En `main` (`ebb8fc2`; #249 dentro de #256) |
| M21 riesgos contractuales | #232; ajuste #248 | En `main` (`a26538a`, `fa68897`) |
| M1 comparador por cláusulas, DOCX/PDF | #233; ajuste #250 | En `main` (`bad70bb`; #250 dentro de #256) |
| M5 línea de tiempo | #234 | En `main` (`407e929`) |
| M7 informes PDF/DOCX | #235 | En `main` (`41a5d5f`) |
| Integración: M9 + M22 (#241), M19 (#242), M6 (#243), M3 (#246, migración 0021), M12 (#247, migración 0022), ajuste M4 (#249), ajuste M1 (#250), M20 (#251), M10 (#252), M11 (#253) | #256 | En `main` (`9f803e0`) |
| M2 editor de campos y vista previa en proceso aparte | #244 | En `main` (`5c6f37d`) |
| Prueba inestable del chat multidocumento | #260 | En `main` (`e0cc593`) |
| Integración: M16 (#254) y M8 (#258) | #259 | En `main` (`461d6eb`) |
| M13 flujos de aprobación multietapa (migración 0023) | #255 | En `main` (`3f7f21b`) |
| M18 automatizaciones por eventos (migración 0024) | #257 | En `main` (`69c7c9c`) |
| M14 firma electrónica, M15 bandeja de correo | Ninguno | Bloqueados por proveedor y cuentas reales |

### Mejoras anotadas por QA y seguridad (programa 2.0)

- Backfill de 0018 lee todas las corridas completadas de una vez: hacerlo por lotes si la base crece.
- Configuración de criterios de M21 guardada en el servidor por organización: necesita tabla `contract_risk_profiles`.
- Informes guardados o programados de M7: necesitan tabla `reports`.
- Línea de tiempo de M5 sin tope de 100 documentos: necesitaría eventos materializados.
- Planes del agente (M8) en tablas propias en vez de `agent_pending_actions`.
- Aviso interno como acción de una automatización (M18): necesita que un aviso pueda existir sin regla de alertas.
- Duplicados (M4): el folio se compara tal cual, así que «001001» o «F-1001» contra «1001» baja un duplicado real a
  similar; dos facturas de la misma plantilla con folio distinto pueden salir como casi idénticas.
- Extracción tributaria: las pistas de folio y de «tax» se buscan con «contiene», y un RUT puede leerse dentro de otro
  RUT más largo.
- Análisis tributario (M19): el resumen de proveedores y la revisión no filtran por RUT receptor (el libro de
  compras sí, cuando la organización guardó su RUT).
- Alertas (M12): la deduplicación agrupa montos casi iguales; la revisión de vencimientos lee hasta 5.000 filas antes
  de excluir las ya avisadas y tiene un tope de filas por corrida.
- Jurídico (M20): la evidencia del tribunal se corta en dobles espacios, y una fecha base anterior a la resolución no
  da aviso.
- Voz (M10): si la síntesis de voz falla se pierde la respuesta escrita.
- Calendario (M11): el `.ics` no avisa cuando los documentos o el texto se truncaron, y el UID de un evento cambia al
  corregir su fecha.
- Aprobaciones (M13): reprocesar el mismo contenido deja pendiente la solicitud anterior; hay que cancelarla y abrir
  otra.
- Las notas de seguridad abiertas se siguen fuera de este repositorio.

## Cierre del programa 2.0 (28 dic 2026)

Referencia: `main` en `69c7c9c`. Todos los módulos del programa que no dependen de un tercero están en `main`; los ajustes de aprobaciones con versiones nuevas entraron después (#262, #264).

### Módulos y estado final

| Módulo | Estado final | PR |
|---|---|---|
| M1 Comparador inteligente | Implementado | #233, #250 |
| M2 Extracción personalizada | Implementado | #244 |
| M3 Clasificación automática | Implementado | #246 |
| M4 Duplicados y versiones | Implementado | #238, #249 |
| M5 Línea de tiempo | Implementado | #234 |
| M6 Chat multidocumento | Implementado | #243, #260 |
| M7 Informes PDF/DOCX | Implementado | #235 |
| M8 Agente autónomo | Implementado | #258 |
| M9 Análisis estadístico | Implementado | #241 |
| M10 Voz | Implementado | #252 |
| M11 Calendario | Implementado | #253 |
| M12 Alertas automáticas | Implementado | #247 |
| M13 Flujos de aprobación | Implementado | #255 |
| M14 Firma electrónica | Bloqueado (proveedor real y validez jurídica) | Ninguno |
| M15 Bandeja de correo | Bloqueado (cuentas de correo autorizadas) | Ninguno |
| M16 Exportación avanzada | Implementado | #254 |
| M17 API empresarial | Implementado (ya estaba antes del programa) | Ninguno |
| M18 Automatizaciones por eventos | Implementado | #257 |
| M19 Tributario chileno | Implementado | #242 |
| M20 Jurídico | Implementado | #251 |
| M21 Riesgos contractuales | Implementado | #232, #248 |
| M22 Panel financiero | Parcial (notas de crédito y tope de filas) | #241 |

Etapa A: búsqueda por valores extraídos (#223), historial de correcciones (#228) y sus ajustes (#237), en `main`.

### Migraciones del programa

Todas solo agregan; cada tabla nueva lleva su propio `organization_id` y su política RLS de tenant.

| Migración | Qué agrega | PR |
|---|---|---|
| `0018_document_field_index` | Tabla `document_field_index` con los valores de la última extracción listos para filtrar (RUT, folio, montos, fechas), con relleno de lo ya extraído | #223 |
| `0019_extraction_field_corrections` | Tabla `extraction_field_corrections` con el historial de cada corrección o confirmación de campo, con relleno desde la última corrección guardada | #228 |
| `0020_document_text_simhash` | Columna nula `documents.text_simhash` (huella del texto para duplicados), con relleno | #238 |
| `0021_classification_rules` | Tabla `classification_rules` y dos columnas en `documents` (origen de la categoría y pendiente de revisión) | #246 |
| `0022_alert_rules` | Tablas `alert_rules` y `alert_notifications` | #247 |
| `0023_approval_workflows` | Tablas `approval_workflows`, `approval_requests` y `approval_decisions` | #255 |
| `0024_automation_rules` | Tablas `automation_rules` y `automation_runs` | #257 |
| `0025_processing_job_document_version` | Columna nula `processing_jobs.document_version` (número de versión que procesa cada trabajo), con relleno | #264 |
| `0026_organization_rut` | Columna nula `organizations.rut` (RUT propio, normalizado), sin relleno; la usa el libro de compras | (pendiente) |

### Funciones agregadas más allá del prompt

Salieron de las revisiones de QA y seguridad o de lo que mostró el propio trabajo; todas están en `main`.

- **Tope de 2 s a la validación de valores extraídos** (#236, #245): un `pattern` lento manda el documento a
  revisión en vez de dejar trabado el worker. La vista previa de esquemas de M2 corre esa misma validación en un
  proceso aparte que se corta a los 2 s (#244), porque en un hilo de la API el corte por señal no actúa.
- **Presupuesto de trabajo del comparador** (#250): la alineación de cláusulas tiene un tope por consulta y lo
  avisa con `alignment.truncated`, para que comparar documentos largos no tome decenas de segundos.
- **Neutralización ampliada de caracteres XML en exportes** (#254, también en el Excel del agente de #258): se
  quitan controles, sustitutos sueltos y U+FFFE/U+FFFF antes de neutralizar fórmulas, porque rompían los XLSX y,
  si se quitaban después, podían volver a formar una fórmula.
- **Expresiones regulares en tiempo lineal** donde se lee salida del modelo o texto de documentos (#243), porque
  algunas tardaban segundos con entradas armadas.
- **Duplicados de una misma plantilla** (#249): dos facturas del mismo emisor con folio distinto bajan a «parecido».
- **Plazo de preaviso junto a la palabra de aviso** (#248): antes se tomaba la mayor duración de la cláusula.
- **Topes de texto por consulta en línea de tiempo y calendario** (#253), para acotar memoria y tiempo.
- **Historial completo de correcciones por campo** (#228): el prompt pedía valor original y corregido; además se
  guarda cada paso con quién, cuándo y por qué.

### Pruebas en `main` (`69c7c9c`)

| Suite | Comando | Resultado |
|---|---|---|
| Backend | `pytest -q -p no:cacheprovider --ignore=tests/test_celery_redis.py` en `backend/` | 1976 pasaron, 119 omitidas, 0 fallas (10 min 24 s, SQLite) |
| Frontend, unitarias | `npm run -s test:unit` en `frontend/` | 168 pasaron, 0 fallas |

`tests/test_celery_redis.py` necesita Redis real y corre en CI. CI corre además la suite completa sobre PostgreSQL
y sobre PostgreSQL con RLS activa (job `backend-postgres-rls`: la app se conecta sin ser dueña de las tablas y sin
`BYPASSRLS`, así que cada política aplica a cada consulta), más el frontend y los e2e con Playwright.

### Bloqueos

- M14 firma electrónica: requiere un proveedor real y validez jurídica.
- M15 bandeja de correo: requiere cuentas de correo autorizadas.
- Staging smoke: lo ejecuta Santiago.
- Medición con documentos reales: necesita documentos anonimizados y una cuenta de proveedor de modelos.
- Credenciales reales de las pasarelas de pago.

### Siguiente tarea exacta

1. Las mejoras abiertas más urgentes:
   - Recalcular los valores buscables ya indexados con la lectura actual de montos (las filas escritas antes de
     los ajustes de #237 conservan la lectura anterior).
   - Un solo lector de montos y fechas para búsqueda, comparador, informes y línea de tiempo (hoy hay reglas
     distintas, por ejemplo para «12,500»).
   - Panel financiero: que las notas de crédito resten y que el tope de filas corte por documento entero.
   - Rendimiento del chat multidocumento con 25 documentos (verificar solo lo que se va a mostrar y no calcular
     varias veces el mismo embedding).
   - Con M18 en `main`: retención propia del historial de automatizaciones y medir si sus reglas deben correr en la
     cola en vez de dentro de la petición.

## Registro de sesiones

### Sesión 1 (24 dic 2026)

- Fase 0: auditoría y este archivo (PR #222).
- Suite local de base sobre `8369c66`: 1106 passed, 97 skipped. `test_celery_redis.py::test_worker_killed_with_sigkill_mid_job_is_recovered` falla solo en este contenedor (el worker no llega al paso a tiempo); en CI pasa.
- Bloque 2: filtros por valores extraídos. Tabla `document_field_index` (migración `0018`, aditiva, con RLS y relleno), escrita al guardar una extracción, actualizada al corregir un campo, borrada con el documento y restaurada con él. Pruebas: `tests/test_field_search.py` (normalización, filtros, correcciones, borrado, aislamiento entre tenants, migración ida y vuelta). Suite local: 1141 passed, 99 skipped.
- Bloque 3: historial completo de correcciones por campo (tabla `extraction_field_corrections`, migración `0019` aditiva con RLS y relleno desde la última corrección guardada). Pruebas: `tests/test_field_corrections.py` (orden, confirmaciones, aislamiento, borrado y purga, migración).
- Bloque 4 (M4): huella SimHash del texto (palabras y pares de palabras, primeras 20.000 palabras) en `documents.text_simhash` (migración `0020`), `GET /documents/{id}/duplicates`, pestaña «Duplicados». Umbrales medidos en un texto sintético de 93 palabras: una palabra cambiada mueve 0 a 6 bits, un texto distinto 15 a 25.
- Módulos de subagentes (M21, M1, M5, M7) revisados por este hilo y abiertos como #232 a #235. CodeQL marcó en #233 y #235 una clase de caracteres XML; se cambió por una función por punto de código.

### Sesiones del 25 al 28 dic 2026

- Fusionados #232 a #235, #237 y #238, y los ajustes #236, #245 y #248.
- Módulos hechos por subagentes en paralelo, cada uno en su worktree: M3, M6, M9 + M22, M19, M12, M20, M10, M11, M2,
  M16, M8, M13 y M18. Cada diff pasó por QA y seguridad; los bloqueos de ambos se arreglaron con commits nuevos que
  volvieron a revisión. Los aprobados entraron juntos en #256 (diez PRs) y #259 (M16 y M8); M2 entró solo en #244.
- #260 arregló una prueba inestable del chat multidocumento.
- 28 dic: #255 (M13) y #257 (M18) en `main`. Cierre del programa en este archivo, verificado sobre `69c7c9c`.
  Backend: 1976 pasaron, 119 omitidas, 0 fallas. Frontend, unitarias: 168 pasaron.
