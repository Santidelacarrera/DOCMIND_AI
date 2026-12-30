# Data retention and deletion

The application enforces the technical side of a retention policy; **the durations are an operator decision** (legal basis, contracts, DPA). Defaults are conservative and configurable.

## What is stored, and where

| Data | Location | Removed |
|---|---|---|
| Original PDF (and every stored version) | private object storage, key `<organization_id>/<uuid>.pdf` | on user delete (immediately) · on automatic expiry · hard-deleted again by the purge |
| Extracted / OCR page text (`document_pages`) | database | on user delete (immediately) · expiry · purge |
| Extraction runs, fields, **manual corrections**, jobs, steps | database | by the purge, `RETENTION_DELETED_DAYS` after the user deleted the document |
| Usage records (billing totals) | database | kept; the link to the document is removed by the purge |
| Audit log | database | kept (identifiers only, never content); no retention purge touches it. Records `document.delete`, `document.expire`, `document.purge`, and every change an automation made (`automation.*`, see below) |
| Webhook delivery log | database | cascades with the webhook |
| ContextRAG outbox (`contextrag_events`) | database | identifiers and status only, no text. Kept after delivery as the audit of what was sent or retired |
| Documents in ContextRAG_Engine | ContextRAG (separate service) | retired when the document is deleted, expired or purged, and verified by listing; see `docs/CONTEXTRAG_INTEGRATION.md` |
| Agent plans (M8): order, steps, step results (sealed with the conversation key when configured) and the confirmations their steps proposed (`agent_pending_actions`) | database | by the purge, `PLAN_RETENTION_DAYS` (default `30`) after the plan was created, whatever its status · on `DELETE /privacy/me/history` (the person's own plans in that organization) |
| Automation history (`automation_runs`, M18): rule, document, event, status and a short fixed-vocabulary detail, never document text | database | with its document (purge) · by the purge, `AUTOMATION_RUN_RETENTION_DAYS` (default `90`, minimum `7`) after the run, organization by organization; runs of a document whose processing job has not finished yet are kept (they are also the record that keeps a redelivered event from running a rule twice) |
| Exports | generated on demand, **not stored** | n/a |
| Text sent to the LLM provider | provider side | governed by your provider agreement; the request contains only the (size-bounded) document text |

## Clocks

* **User delete** → the stored objects and the page text are deleted at once; the document disappears from every API view; no further processing result is ever written for it (a job running at that moment is cancelled with `DOCUMENT_DELETED`).
* **`RETENTION_DELETED_DAYS`** (default `30`, `0` = next run) → the `purge-expired-data` Celery beat task (hourly) hard-deletes the document row and every record derived from it, including extraction values and manual corrections.
* **`RETENTION_DOCUMENT_DAYS`** (default `0` = disabled) → live documents older than this are soft-deleted automatically (`document.expire`) and then follow the clock above.
* **`AUTOMATION_RUN_RETENTION_DAYS`** (default `90`, minimum `7`) → the same task deletes automation runs older than this, one organization at a time (`docmind_retention_purged_total{kind="automation_runs"}`).
  Which rule did what outlives this purge: every action that changed something writes an audit-log row in the same transaction as the change, with `metadata.automation_rule_id`, the rule's name, the document, the event that ran it and the old and new values: `automation.add_tag`, `automation.set_category`, `automation.request_approval`, `automation.send_webhook` (the event was queued for that webhook; each delivery is in the webhook delivery log), plus the existing `approval_request.workflow_override` (instead of `automation.request_approval` when the rule names another flow) and `approval_request.cancelled_as_stale`. An action that ends skipped, changes nothing or is rolled back leaves no row. The actor is empty (an automation is nobody).

Storage failures during a purge are counted (`docmind_retention_purged_total`, task result `storage_failures`) and never block the database purge.

### Objetos huérfanos (reconciliación)

Un objeto puede quedar sin fila de base de datos si un fallo cae entre escribirlo y confirmar la fila, o si su borrado falla durante una purga. La tarea diaria `reconcile-storage` (y `python -m app.reconcile [--delete]`) los detecta:

* **Por defecto solo informa**: cuenta objetos, huérfanos, claves no reconocidas y filas sin objeto.
* Solo considera huérfanos las claves con forma `<org-uuid>/<uuid>.(pdf|docx)`. Cualquier otra clave se informa y **nunca** se borra.
* Ignora objetos más recientes que `STORAGE_RECONCILE_GRACE_HOURS` (24 h por defecto): una subida puede estar confirmándose.
* Borra solo si `STORAGE_RECONCILE_DELETE=true`, y se niega si el número de huérfanos supera `STORAGE_RECONCILE_MAX_DELETE_FRACTION` (50 %): ese patrón indica una base de datos equivocada, no huérfanos reales.

Prueba: `backend/tests/test_reconcile.py`. Recomendación: activar el borrado solo después de revisar un informe de reconciliación real.

## Storage reconciliation

Objects of a deleted document are removed when it is deleted, so `rows_without_object` counts only live documents: a deleted document whose object is gone is correct, not an inconsistency (verified: `tests/test_reconcile.py::test_a_deleted_document_is_not_reported_as_a_missing_object`). A live document whose object is missing is reported.


`reconcile-storage` runs daily and reports objects without a database row. `python -m app.reconcile --dry-run --decisions file.json` lists the decision for every object (fingerprint, action, reason) and deletes nothing. Deletion requires `STORAGE_RECONCILE_DELETE=true` and stays below `STORAGE_RECONCILE_MAX_DELETE_FRACTION`.

## Closing an organization

`backend/scripts/close_organization.py` (operator only; steps in `docs/CIERRE_DE_CLIENTE.md`) counts, exports and deletes everything an organization has. Unlike the purge, it also removes what the table above keeps: usage records and the audit log go with the organization.

* Order: members become read-only and API keys are revoked, then vectors, then stored objects, then every row in one transaction. A storage or Qdrant failure stops it before any row is deleted, and the same command resumes it.
* The tables come from the models, so a new table is covered; `tests/test_offboarding.py` compares the whole database before and after.
* What stays: one audit row `organization.closed` with no organization, holding its id and counts. An account that belongs to no other organization is deleted, or emptied and deactivated when another record still names it.
* The purge skips documents another transaction has locked, so a closing in progress never makes it fail.
* Backups made before the closing keep the data until they expire (`BACKUP_RETENTION_DAYS`, or the managed provider's terms).

## Operator checklist

* Configure the bucket's own lifecycle/versioning so deleted objects do not survive in old versions or replicas.
* Backups and logs are outside this application: set their retention to be no longer than the longest promise you make to customers.
* Before enabling an LLM provider, document the provider, region and DPA.
* End of a contract, or erasure of a whole organization: `backend/scripts/close_organization.py` (see above and `docs/CIERRE_DE_CLIENTE.md`).

---
Relacionado: [[empresa]]
