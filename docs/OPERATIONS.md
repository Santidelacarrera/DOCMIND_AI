# Operaciones, Retención y Recuperación (RPO / RTO)

## 1. Programación y Monitoreo Obligatorio

- El servicio `scheduler` ejecuta Celery beat y dispara `app.worker.recover_stuck_jobs` cada 60 segundos y `app.worker.process_vector_deletions` cada 60 segundos (ejecutar exactamente una instancia del planificador).
- El worker tiene que correr con el pool por defecto de Celery (prefork), como en `docker-compose.yml` y `docker-compose.prod.yml`: no pasar `--pool`. Con prefork se aplican los límites de tiempo de cada tarea (`PROCESSING_TIMEOUT_SECONDS`, 300 s por defecto) y el corte de 2 s a la validación de cada valor (`FIELDS_VALIDATION_TIMEOUT`, #236). Con `solo` o `threads`, Celery no aplica esos límites, y con otros pools no está comprobado. En la API, `POST /schemas/preview` con `document_id` valida en un proceso aparte (`forkserver` en Linux) que se mata a los 2 s; no necesita configuración.
- Las reglas Prometheus (`deploy/prometheus/alerts.yml`) cubren: API caída (`DocMindApiDown`), tasa 5xx > 5 % (`DocMindHigh5xxRate`), latencia API (`DocMindSlowRequests`), latencia p95 de procesamiento (`DocMindProcessingLatencyHigh`), fallos de OCR/extracción (`DocMindProcessingFailures`), trabajos atascados (`DocMindStuckJobsFailed`), eliminaciones vectoriales pendientes (`DocMindVectorDeletionsFailing`) y presupuesto LLM (`DocMindLlmSpendHigh`).
- Los logs estructurados JSON excluyen contraseñas, JWT, claves API, cuerpos de documentos y transcripciones de audio.

## 2. Objetivos RPO / RTO de Referencia (Infraestructura Gestionada)

Estos objetivos aplican cuando se despliega con PostgreSQL gestionado con PITR (Point-in-Time Recovery), Redis gestionado con persistencia AOF/réplica y almacenamiento S3 privado con versionado y KMS:

| Componente | RPO objetivo | RTO objetivo | Mecanismo |
|---|---|---|---|
| Base de datos PostgreSQL | ≤ 5 minutos | ≤ 30 minutos | Snapshots diarios + archivado WAL / PITR gestionado |
| Almacenamiento documental S3 | 0 (síncrono multi-AZ) | ≤ 30 minutos | Versionado S3 activo + cifrado SSE-KMS |
| Índice vectorial Qdrant | ≤ 24 horas (reconstruible desde PostgreSQL + S3) | ≤ 60 minutos | Snapshot de colección o reindexación vía `scripts/reindex_vectors.py` |
| Cola Celery / Redis | At-least-once vía recuperación DB | ≤ 15 minutos | `recover_stuck_jobs` reclama trabajos huérfanos en PostgreSQL si Redis cae |

> **Nota:** En staging/local estos RPO/RTO son metas operativas que deben ejercitarse periódicamente mediante simulacros de restauración (`docs/BACKUP_AND_RESTORE.md`). No constituyen un SLA contractual automático sin monitoreo e infraestructura productiva aprovisionada.

## 3. Runbooks de Caídas y Recuperación

### A. Caída temporal de Redis o reinicio de workers Celery
1. Los trabajos que estaban en curso quedan en estado `PROCESSING`/`EXTRACTING` con `heartbeat_at` expirado.
2. Al volver Redis o iniciar nuevos workers, el planificador ejecuta `recover_stuck_jobs` cada 60 s y reencola de forma idempotente hasta `MAX_ATTEMPTS`.
3. Verificar con `GET /api/v1/jobs?organization_id=<ORG_ID>` que no queden trabajos bloqueados.

### B. Indisponibilidad temporal de Qdrant
1. Las ingestas y las respuestas con evidencia en `/ask` / `/assistant/chat` fallan de forma controlada (`503 VECTOR_INDEX_DISABLED` o abstención) sin exponer datos de otros tenants.
2. Las eliminaciones quedan registradas en la tabla `vector_deletions` (outbox) y se reintentan automáticamente con backoff exponencial hasta vaciar la cola.
3. Si una colección Qdrant se reconstruye desde cero: ejecutar `python backend/scripts/reindex_vectors.py`.

### C. Valores buscables con una lectura anterior
1. `document_field_index` guarda los valores de cada documento como se leyeron al escribirlos. Después de un cambio en cómo se leen montos o fechas, las filas anteriores conservan la lectura vieja y los filtros de búsqueda, el panel financiero o las alertas pueden no coincidir con los documentos nuevos.
2. Contar primero, sin escribir: `python backend/scripts/reindex_field_values.py --dry-run [--organization-id <ORG_ID>]`.
3. Recalcular: el mismo comando sin `--dry-run` (`--batch-size`, 200 por defecto, fija cuántos documentos se confirman juntos). Es idempotente: una segunda pasada informa 0 cambiados. No toca extracciones, revisiones ni vectores, ni los documentos eliminados. No espera a la API ni al worker: un documento que en ese momento se está borrando, procesando o corrigiendo se cuenta en `skipped_busy` y queda para la pasada siguiente.

### D. Prueba de aceptación y perfiles de carga (10 / 50 / 100 usuarios)
- **Aceptación 2 organizaciones (registro, carga, revisión, asistente, citas, borrado y aislamiento):**
  `python backend/scripts/staging_smoke.py --base-url https://<staging> --acceptance`
- **Cargas de prueba de ingesta y consultas** (perfiles de medición, no promesas de capacidad):
  - `python backend/scripts/load_smoke.py --api http://localhost:8000 --profile 10`
  - `python backend/scripts/ask_load_smoke.py --api http://localhost:8000 --profile 50 --conversations`
  - `python backend/scripts/ask_load_smoke.py --api http://localhost:8000 --profile 100`

## 4. Política Técnica de Retención

- La aplicación purga documentos eliminados según política configurada (`DATA_RETENTION.md`), además de permitir restauración previa desde papelera por administradores (`POST /api/v1/documents/{id}/restore`).
- Las grabaciones de voz enviadas al asistente tienen **retención cero por defecto** (`audio_retained: false`).

---
Relacionado: [RELIABILITY.md](RELIABILITY.md), [BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md), [DEPLOYMENT.md](DEPLOYMENT.md)
