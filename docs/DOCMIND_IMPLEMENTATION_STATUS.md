# DocMind AI — Estado de implementación

> **Actualización 2026-12-16 (DOCMIND AI 1.0):** El estado vigente completo, auditado tras las Fases A–H sobre la rama `feat/docmind-1.0-enterprise` (incluyendo MFA TOTP, RLS `0015`, DocMind Assistant, módulo multimodal de voz/adjuntos, UI *Archival Precision* de 22 rutas, facturación Sandbox y cumplimiento Ley N° 21.855), se encuentra en [**`FINAL_AUDIT_AND_READINESS_REPORT.md`**](FINAL_AUDIT_AND_READINESS_REPORT.md) y [`MASTER_IMPLEMENTATION_PLAN.md`](MASTER_IMPLEMENTATION_PLAN.md). La tabla inferior conserva el registro histórico del bloque de noviembre.

## Registro histórico (2026-11-10)

**VALIDADA** = ejecutada y comprobada en esta sesión. **IMPLEMENTADA** = el código y sus pruebas existen, pero no se ejecutó de extremo a extremo hoy, o solo con dobles de prueba. **PENDIENTE** / **BLOQUEADA** = no existe, o depende de algo externo. Una prueba unitaria con dobles no cuenta como validación del servicio real.

| Funcionalidad | Estado | Evidencia | Problema | Prioridad |
|---|---|---|---|---|
| Arranque reproducible (Compose) | VALIDADA | `docker compose up --build --wait`: 7 servicios en marcha (db, redis, qdrant, api, worker, scheduler, web), `storage-init` terminado con 0; los 4 con healthcheck (db, redis, qdrant, api) sanos | Antes faltaban Qdrant y el cliente en la imagen | P0 cerrado |
| Migraciones Alembic | VALIDADA | Aplicadas por `api` al arrancar sobre PostgreSQL 17 vacío | Producción las ejecuta como paso aparte (documentado) | — |
| Health / readiness | VALIDADA | `/health`, `/ready` en `staging_smoke.py` | — | — |
| Registro, login, sesión | VALIDADA | `staging_smoke.py` (registro y Bearer); suite: `test_api.py`, `test_cross_org_negative.py` | — | — |
| Carga PDF | VALIDADA | Smoke: 202 → COMPLETED | — | — |
| Carga DOCX | VALIDADA | Playwright `word-upload.spec.ts` contra el stack (Word aceptado y procesado; con macros, rechazado) | — | — |
| Validación de formato, tamaño, magic bytes, contenido activo | IMPLEMENTADA | `test_ingestion.py`, `test_hardening_audit.py` | — | — |
| Antivirus ClamAV | IMPLEMENTADA | `test_antivirus.py`; servicio no levantado | Requiere daemon | P1 |
| Detección de escaneados y OCR Tesseract | VALIDADA | OCR real en Linux (Tesseract 5.5, contenedor): 89 pruebas con `CI=true`, factura chilena escaneada con CER 0,5 %; las pruebas de OCR y Redis ya no se omiten en CI (`tests/_tools.py`) | En Windows sin Tesseract se omiten localmente | P1 cerrado |
| Chunking por página | VALIDADA | `chunking.py`; la cita del smoke apunta a la página 2 correcta | — | — |
| Enmascarado PII | IMPLEMENTADA | `test_ingestion.py`, demo; RUT chileno con dígito verificador desde 2026-11-10 (`test_chile_fields.py`) | Antes, el RUT llegaba sin enmascarar a fragmentos, vectores y citas | P1 cerrado |
| Embeddings | VALIDADA (hashing en stack; semántico medido) | Stack con `hashing`; `bge-small-en` y `paraphrase-multilingual-MiniLM-L12-v2` medidos con `rag.py` (`rag-report-multilingual-minilm.md`) | El modelo de producción por defecto (`bge-small-en`) es inglés; el multilingüe recupera mejor el corpus en español | P1 |
| Persistencia vectorial Qdrant | VALIDADA | Qdrant v1.20 en servidor; `/ask` responde desde él | Snapshot no probado | P2 |
| Relación documento–página–chunk | VALIDADA | Cita del smoke: `politica_smoke.pdf, p.2`, `chunk_index` 1, extracto literal | — | — |
| Duplicados (SHA-256) | IMPLEMENTADA | `test_api.py`, `test_reliability.py` | — | — |
| Estados PENDING/PROCESSING/COMPLETED/FAILED, reintentos idempotentes | IMPLEMENTADA | `test_worker.py`, `test_reliability.py`, `test_celery_redis.py` (Redis real, se omite sin `redis-server`) | — | — |
| Extracción estructurada (LLM mock/OpenAI/Gemini) | VALIDADA (mock) | Smoke: 4 campos | LLM real: informe Gemini de 2026-10-31 (F1 96 % en sintético), no repetido hoy | Bloqueada (datos reales) |
| Evaluación de extracción (P/R/F1 por campo) | VALIDADA | `python -m app.evaluation` en el contenedor: 28 documentos, micro F1 93,0 %, captura de errores 100 %, 0 errores silenciosos; tipo `dte_cl` (tipo, folio, fecha, entidad, nombre, RUT, monto) y atribución de errores OCR / extracción / normalización / validación | Corpus sintético; las reglas chilenas se escribieron viendo los documentos | P1 |
| Consulta en lenguaje natural `/ask` | VALIDADA | `staging_smoke.py --ask` contra el stack | — | P0 cerrado |
| Citas verificables (documento, página, fragmento) | VALIDADA | `chunk_index` + `excerpt`; `test_ask_citation_locates_the_supporting_fragment` | — | P1 cerrado |
| Abstención sin evidencia | VALIDADA | `abstention_accuracy` 1,0 (antes 0,5); smoke | 15 % de falsas abstenciones (paráfrasis) | P0 cerrado |
| Evaluación RAG (Recall@K, P@K, MRR, citas, fidelidad, abstención) | VALIDADA | `docs/evaluation/rag-report.md`, `tests/test_rag_evaluation.py`, paso de CI | Corpus pequeño y ficticio | P1 |
| Separar evidencia de inferencia | VALIDADA (por diseño) | `answer()` es extractivo: solo cita frases literales; `faithfulness` 1,0 | No hay inferencia que etiquetar | — |
| Organizaciones, roles, miembros, invitaciones | IMPLEMENTADA | `test_members.py`, `test_collaboration.py` | — | — |
| Autorización por proyecto (expediente) | IMPLEMENTADA | `test_project_authorization.py`, `test_document_authorization.py` | — | — |
| Aislamiento entre organizaciones (API, SQL, Qdrant, archivos, exportaciones, webhooks) | VALIDADA | Suite completa + smoke (403/404 para B) + `cross_tenant_leaks` 0; con RLS como segunda barrera probada en CI | RLS por activar en producción | P1 |
| API keys con scopes | IMPLEMENTADA | `test_tenant_isolation.py::test_api_key_scopes_gate_each_capability_independently` | — | — |
| SSRF en webhooks | IMPLEMENTADA | `test_webhook_ssrf.py` | — | — |
| Exportación JSON/CSV/XLSX | VALIDADA (JSON) | Smoke: 200 | CSV/XLSX solo en suite | — |
| Revisión humana | IMPLEMENTADA | `test_review_workflow.py`, `test_mandatory_review.py` | — | — |
| Observabilidad (logs JSON, X-Request-Id, Prometheus, OTel) | IMPLEMENTADA | `test_observability_surface.py`, `test_metrics_labels.py` | Perfil `observability` no levantado hoy | P1 |
| Copia y restauración (base + archivos) | VALIDADA (local) | `docs/DEPLOYMENT.md` §Backups | S3/KMS no verificados | P1 |
| RLS PostgreSQL | VALIDADA (CI), no activada en producción | Fases 1–3 (`0009`, `0010`, ADR-004); suite completa como `docmind_app` (job `backend-postgres-rls`); `tests/test_rls_phase3.py`, `tests/test_rls_policies.py` | Activación tras staging | P1 |
| Copias programadas de PostgreSQL | VALIDADA (local) | Servicio `backup` (`--profile backup`): dump diario verificado, 14 días; restauración 1 000/1 000 filas | Base gestionada: usar sus copias | — |
| Alertas Prometheus | IMPLEMENTADA | `deploy/prometheus/alerts.yml`, 12 reglas (incluida la de reranking degradado); `promtool check` y `test rules` en CI | Sin Alertmanager conectado | P2 |
| Almacenamiento S3 + KMS | IMPLEMENTADA | `tests/test_s3_storage.py` contra S3 en proceso (moto); objeto ausente corregido (antes 500) | Sin cuenta real | P1 |
| LLM Vertex AI | IMPLEMENTADA | `tests/test_vertex_provider.py` (sin red) | Sin proyecto de Google Cloud | Bloqueada (cuenta) |
| Frontend: lint + typecheck | VALIDADA | `npm run lint`, `npm run typecheck` | — | — |
| Frontend e2e (Playwright) | VALIDADA | 8/8 contra el stack Compose, incluida `ask-citations.spec.ts` (cita con documento, página, fragmento y extracto; abstención; enlace al documento) | — | — |
| Despliegue en staging/producción | BLOQUEADA | — | Sin entorno ni secretos | — |
| Kubernetes | No aplica | — | Compose es suficiente para el alcance actual | — |

## Pruebas de esta sesión (2026-11-10, Windows 11, Python 3.12.10)

| Comando | Resultado |
|---|---|
| `pytest --cov=app` antes de los cambios | 577 passed, 35 skipped, cobertura 85 % |
| `pytest --cov=app` después | **585 passed, 35 skipped, 0 failed**, cobertura 84 % (5 415 líneas) |
| `ruff check .` · `mypy app` · `bandit -r app -ll` | limpios |
| `python -m app.evaluation.rag --min-recall-at-5 0.95 --min-citation-accuracy 0.85 --min-abstention-accuracy 1.0` | exit 0 |
| `python -m app.ingestion.demo` | Citas correctas 10/10 |
| `docker compose config -q` (dev y overlay prod) | válidos |
| `docker compose up --build --wait` + `scripts/staging_smoke.py --base-url http://localhost:8000 --ask` | `smoke test passed` (19 pasos) |
| Copia/restauración base + archivos | conteos iguales, SHA-256 idénticos, `reconcile` 0 huérfanos |
| `npm run lint` · `npm run typecheck` | limpios |

Omitidas (35): Docker integration, spaCy, fastembed, Redis real sin `redis-server` y bloqueo de filas solo en PostgreSQL; ninguna de aislamiento. **Segunda ronda (misma fecha):** Playwright 8/8 contra el stack; `npm run build` limpio; evaluación de extracción con OCR real en el contenedor (Tesseract 5.5) y 89 pruebas con `CI=true` sin omisiones; RAG medido con dos embedders semánticos.

**No ejecutado:** suite sobre PostgreSQL en local (CI la ejecuta), perfil de observabilidad, ClamAV.
