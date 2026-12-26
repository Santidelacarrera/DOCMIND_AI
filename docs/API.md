# API reference

Base path: `/api/v1`. Interactive OpenAPI is served at `/docs` **in development only**; it is disabled when `ENVIRONMENT` is `staging` or `production`.

## Authentication

| Method | How | Notes |
|---|---|---|
| Session cookie | `POST /auth/login` sets `access_token` (HttpOnly) and `csrf_token` | State-changing requests must send `X-CSRF-Token` equal to the `csrf_token` cookie |
| Bearer JWT | `Authorization: Bearer <access_token>` | Returned by `register` and `login`; no CSRF header needed |
| API key | `Authorization: Bearer dm_live_…` | Bound to one organization and a scope list; cannot call user-only endpoints |

Errors use `{"detail": "<STABLE_CODE>"}` (validation errors return the standard FastAPI list). Common codes: `AUTH_REQUIRED` 401, `FORBIDDEN` / `INSUFFICIENT_SCOPE` 403, `CSRF_FAILED` 403, `RATE_LIMITED` 429, `RATE_LIMIT_UNAVAILABLE` 503.

## Endpoints

User-only endpoints reject API keys with `403`.

| Endpoint | Auth | Description |
|---|---|---|
| `POST /auth/register` | public, rate-limited | Body `{email, password (12–256), organization_name}` → `201 {access_token, organization_id}` |
| `POST /auth/login` | public, rate-limited per IP and per account | Body `{email, password}` |
| `POST /auth/logout` | user | Revokes every token of the user (`204`) |
| `GET /auth/me` | user | Current user |
| `GET /organizations`, `POST /organizations?name=` | user | List / create |
| `GET /members?organization_id=` · `POST /members?organization_id=&email=&role=` · `PATCH /members/{user_id}?organization_id=&role=` · `DELETE /members/{user_id}?organization_id=` | admin, user-only | Add an *existing* account, change a role or remove a member. Only owners create/modify/remove owners; the last owner is protected; anyone may leave |
| `GET /projects?organization_id=`, `POST /projects?organization_id=&name=[&description=]` | viewer / member | Key scope `documents:read` for listing |
| `POST /documents?organization_id=&project_id=[&schema_id=]` | member (scope `documents:write`) and write access to the project: owners/admins always, members need a `write` grant, keys need the project in their list (else `404 PROJECT_NOT_FOUND` / `403 PROJECT_WRITE_DENIED`) | `multipart/form-data` field `file` (PDF, `.docx`, `.txt`, `.md`, `.csv`, `.xlsx`, `.pptx`, PNG/JPG/WEBP/TIFF; macros/embedded objects → `422 ACTIVE_CONTENT_REJECTED`). `schema_id` pins that schema's *latest* version at upload time, overriding the project/org default. `202 {document_id, job_id, status}`. Rejections use stable codes: `413 FILE_TOO_LARGE`, `415 UNSUPPORTED_FILE_TYPE`, `422 DOCUMENT_INVALID` / `PDF_ENCRYPTED` / `PDF_PAGE_LIMIT_EXCEEDED`, `402 QUOTA_EXCEEDED`. Re-sending identical bytes gives `409 {detail: "DUPLICATE_DOCUMENT", document_id}` |
| `GET /documents?organization_id=[&q=&status=&project_id=&category=&tag=&include_deleted=&rut=&folio=&field=&value=&amount_min=&amount_max=&date_from=&date_to=]` | scope `documents:read` (`include_deleted`: admin) | Documents of the caller's visible projects, newest first (max 100). Filters combine with AND. `q` searches file name, category and page text. The extracted-value filters read the normalized values of each document's latest completed extraction, with reviewer corrections applied (`document_field_index`, `app/field_index.py`): `rut` (any spelling, matched as canonical `12345678-5` in any field or as a whole RUT in the page text, never inside a longer number; invalid → `422 RUT_INVALID`), `folio` (exact, in fields whose name contains `folio` or is `invoice_number`, `document_number`, `numero_factura`, `numero_documento`, `nro_factura`, `nro_documento`, `num_documento` or `num_factura`), `field` + `value` (exact after folding case, accents and spaces; `value` alone matches any field; `field` alone = documents that have it), `amount_min`/`amount_max` (amounts in Chilean pesos read as `1.234.567,50` or `1,234,567.50`; a single comma is decimal, so `12,500` is 12.5; a value marked with another currency or unit such as USD, EUR or UF is not an amount; in `field`, or else in fields whose name contains total, monto, amount or importe or has iva, neto or valor as a `_`-separated part; `422 AMOUNT_RANGE_INVALID`), `date_from`/`date_to` (`YYYY-MM-DD`; values read as `2026-01-15`, `15-01-2026`, `15/01/2026` or `15.01.2026`, in `field` or else any date field; `422 DATE_RANGE_INVALID`). A value that cannot be read as an amount or date is never guessed: it only matches text filters |
| `GET /documents/{id}/duplicates?organization_id=` | scope `documents:read` and access to the document's project | Possible duplicates among the caller's visible live documents, strongest first (max 50): `identical` (same SHA-256, e.g. a renamed copy or the same file in another project), `near_identical` / `similar` (64-bit SimHash of the extracted text within 4 / 10 bits; `similarity` = 1 − bits/64), `same_key_fields` (the same folio and RUT in both latest extractions, `shared_keys`). `text_fingerprint: false` when the document has too little text (under 20 words) to compare. Nothing is deleted or merged. Compares the newest 20,000 documents (`truncated`). Each candidate carries `different_key_fields` (`folio`, `total`): key fields both documents have with no value in common. When the folios differ, a text match is at most `similar` (two invoices of one template), never `near_identical` |
| `POST /ask?organization_id=` | scope `documents:read` | Body `{question (3–500 chars), top_k (1–8), document_ids?}` → `{answer, abstained, mode, dropped_claims, citations, conflicts}`. Enforces monthly query quota (`402 QUOTA_EXCEEDED`) and records masked query history (`GET /ask/history`). `document_ids` restricts retrieval strictly to accessible documents of the caller's projects |
| `GET /ask/history?organization_id=[&project_id=&limit=]` | scope `documents:read` | Recent queries with withdrawn-source redaction when a cited document is deleted or access is revoked |
| `POST /ask/multidoc?organization_id=` | scope `documents:read` | Multi-document chat (M6). Body `{question, mode: answer\|compare\|contradictions\|obligations, document_ids? (≤25), project_id?, tag?, category?, top_k (1–8)}`. Every document of the scope must be live and in a readable project: another organization's, an unreadable project's, a deleted or a missing id all return `404 DOCUMENT_NOT_FOUND`. Every statement carries verified citations (document, page, literal excerpt); without evidence the mode abstains. See *Chat multidocumento (M6)* below |
| `GET /documents/{id}/preview?organization_id=` | scope `documents:read` | Extracted page/section text and OCR confidence across all supported formats |
| `PATCH /documents/{id}/metadata?organization_id=` | member (`documents:write`) | Update `category` and `tags` on a document. A category set here is a person's choice (`category_source: "manual"`, `category_needs_review: false`): processing and reclassification never replace it; sending an empty category hands the document back to automatic classification |
| `GET /classification/rules?organization_id=` · `POST /classification/rules?organization_id=` · `PATCH /classification/rules/{rule_id}?organization_id=` · `DELETE /classification/rules/{rule_id}?organization_id=` | read: scope `documents:read`; create/change/delete: admin, user-only | The organization's own categories (M3). Body `{category, label, keywords, min_hits=1, priority=0, active=true}`: `category` matches `[a-z0-9_-]{1,64}`, `label` 1–120 chars, 1–50 keywords of 1–80 chars (stored lowercase, plain text, no regular expressions, no duplicates), `min_hits` 1–20 and not above the keyword count, `priority` −100..100; at most 100 rules per organization (`409 CLASSIFICATION_RULE_LIMIT`), one per category (`409 CLASSIFICATION_RULE_EXISTS`). Invalid values → `422 CLASSIFICATION_*`. A rule of another organization is `404 CLASSIFICATION_RULE_NOT_FOUND`. `GET` also returns `builtin_categories` and `limits`. Every change is audited. Keywords are matched as substrings of the file name and the first 5 pages (first 50,000 characters): the rule with most hits reaching `min_hits` wins, `priority` breaks ties, an exact tie between the two best sends the document to review; with no winning rule the built-in rules apply, and the built-in `general` (no hit) also goes to review |
| `POST /classification/test?organization_id=` | scope `documents:read` and access to the document's project | Dry run, nothing saved. Body `{document_id, rule?}`: with `rule` (`{category, keywords, min_hits, priority, label?, rule_id?}`) the proposal is added to the active rules, replacing the one with its category or `rule_id`. Returns `current` (category, source, needs_review), `result` (`category`, `source` `builtin`/`org_rule`, `needs_review`, `matched_keywords`, `candidates`, `reason` `org_rule`/`tie`/`builtin`/`no_match`) and `proposed_rule` (`hits`, `matched_keywords`, `reaches_min_hits`, `wins`) |
| `GET /classification/review?organization_id=[&project_id=&limit=50&offset=0]` | scope `documents:read` | Live documents of the caller's visible projects with `category_needs_review`, newest first; `{items, total, limit (max 100), offset, next_offset}` |
| `POST /classification/review/{document_id}?organization_id=` | member (`documents:write`) and write access to the project | Body `{category}` (same format as a rule's): confirms or changes the category; it becomes `manual` and leaves the queue. Audited as `document.category_confirm` / `document.category_change` |
| `POST /classification/reclassify?organization_id=` | admin, user-only | Body `{project_id?, offset=0, include_unknown_source=false}`: re-applies the active rules to live, processed documents (oldest first), at most 2,000 per call and 20 s; never touches `manual` categories, and categories that predate M3 (no source) only with `include_unknown_source`. A processed document with no text pages is classified by its file name; one never processed is skipped (`skipped_unprocessed`), processing will classify it. Returns `{processed, changed, needs_review, skipped_unprocessed, skipped_unknown_source, has_more, next_offset}`; call again with `offset=next_offset` while `has_more`. Audited |
| `GET /documents/{id}/entities?organization_id=` | scope `documents:read` | Deterministic source-cited entities (`dates`, `amounts`, `tax_ids`, `emails`, `phones`, `names`, `addresses`) |
| `POST /documents/{id}/summarize?organization_id=` · `POST /projects/{id}/summarize?organization_id=` | scope `documents:read` | Grounded extractive summary with verbatim citations and abstention |
| `POST /documents/compare?organization_id=[&format=json\|csv\|xlsx\|docx\|pdf]` | scope `documents:read` and read access to every document's project (a document of another organization, of a project the caller cannot see, or deleted → `404 DOCUMENT_NOT_FOUND`) | Compare 2–5 documents: field divergences, textual contradictions and entity summary. Added fields (the previous ones are unchanged): `clause_comparison` (the first document is the base; for each other document, every clause or section — headings `PRIMERO:`, `1.`, `Cláusula 3`, `Artículo 5`, else paragraphs or sentences — as `igual`/`modificada`/`agregada`/`eliminada`, with `base`/`compared` page, `page_end` and literal `text`, `word_diff`, `value_changes` for amounts, percentages, dates, terms, RUT, obligation words and negations, `severity` and `reasons`), `severity_summary` (`alta`/`media`/`baja` over clauses, fields and conflicts, plus `rules`), `severity` on each `field_comparisons[]` and `conflicts[]` item, and `summary.clause_differences_found` / `summary.high_severity_found`. `format=docx\|pdf` returns the report with tables, pages and literal text of each side; `xlsx` adds a `Clausulas` sheet. `GET /documents/{id}/versions/diff` adds `clause_diff` with the same clause shape |
| `GET /documents/{id}/contract-risks?organization_id=[&categories=&min_severity=baja\|media\|alta&format=json\|csv\|xlsx]` · `GET /contract-risks/categories?organization_id=` | scope `documents:read`, rate-limited | Deterministic contractual-risk detector (Spanish rules, accent-insensitive): `multas`, `renovacion_automatica`, `garantias`, `termino_anticipado`, `exclusividad`, `modificacion_unilateral`, `preaviso`, `limitacion_responsabilidad`, `jurisdiccion_arbitraje`, `cesion`, `confidencialidad`, `contradicciones`. Each finding: `category`, `severity` (`alta`/`media`/`baja`, criteria in `app/contract_risk.py`), `severity_reason`, literal `clause`, `page`, `position {start, end}` (offsets in the page text), `match`, `explanation`, `recommendation`, `evidence`. `categories` is comma-separated (default all); unknown values → `422 RISK_CATEGORY_UNKNOWN` / `422 RISK_SEVERITY_UNKNOWN`. Not processed yet → `409 DOCUMENT_NOT_PROCESSED`; no text → `422 DOCUMENT_HAS_NO_TEXT`. Always carries `disclaimer: "Análisis orientativo; no reemplaza revisión legal"`. CSV/XLSX exports neutralize formulas. `notice_days` (preaviso and renewal) is the duration written next to the notice word, not the longest one in the clause |
| `POST /documents/compare?organization_id=[&format=json\|csv\|xlsx\|docx\|pdf]` | scope `documents:read` and read access to every document's project (a document of another organization, of a project the caller cannot see, or deleted → `404 DOCUMENT_NOT_FOUND`) | Compare 2–5 documents: field divergences, textual contradictions and entity summary. Added fields (the previous ones are unchanged): `clause_comparison` (the first document is the base; for each other document, every clause or section — headings `PRIMERO:`, `1.`, `Cláusula 3`, `Artículo 5`, else paragraphs or sentences — as `igual`/`modificada`/`agregada`/`eliminada`, with `base`/`compared` page, `page_end` and literal `text`, `word_diff`, `value_changes` for amounts, percentages, dates, terms, RUT, obligation words and negations, `severity` and `reasons`), `severity_summary` (`alta`/`media`/`baja` over clauses, fields and conflicts, plus `rules`), `severity` on each `field_comparisons[]` and `conflicts[]` item, and `summary.clause_differences_found` / `summary.high_severity_found`. `format=docx\|pdf` returns the report with tables, pages and literal text of each side; `xlsx` adds a `Clausulas` sheet. `GET /documents/{id}/versions/diff` adds `clause_diff` with the same clause shape. Clause alignment work is bounded per request (one budget shared by all compared documents, split evenly): each comparison carries `alignment {truncated, similarity_checks, note}` and `clause_comparison.alignment_truncated` says whether any comparison ran out (unscored clauses then show as added/removed). `No.` before a number ("Factura No. 123") is not a negation |
| `GET /reports/templates?organization_id=` | scope `documents:read` | Report templates (ejecutivo, vencimientos, financiero, auditoria) with their section ids, titles and disclaimer |
| `POST /reports?organization_id=` | scope `documents:read`, visible projects | Build a report from stored data only. Body: `template`, `project_id` **or** `document_ids` (max 50; a project counts its 200 most recent live documents and says `scope.truncated`), `sections` (ids of the template; omitted = all), `title` (≤160), `notes` (≤4000, shown as the user's text), `cutoff_date` (default today, UTC), `format` `json`\|`docx`\|`pdf`. Every row cites its document and page with the literal fragment, or the extracted field with its verification state; an empty section says so. JSON returns the report; DOCX/PDF return the file with an ASCII `Content-Disposition` name. Rate-limited (`RATE_LIMIT_API`) and audited as `report.generate` (ids only). Hidden project or document → 404 |
| `GET /timeline?organization_id=[&project_id=&category=&document_ids=&date_from=&date_to=&event_type=&limit=&offset=]` | scope `documents:read`; only projects visible to the caller | Documentary timeline, computed on request: dated events from date-valued fields of each document's latest completed extraction (`value`, so human corrections count; an unverified field needs located evidence) and from dates found in page text. Each event: `date` (ISO), `type` (`emision`, `vencimiento`, `pago`, `firma`, `inicio`, `termino`, `renovacion`, `plazo_procesal`, `otro`; Spanish keyword rules in `backend/app/timeline.py`), `document {id, filename, project_id, project_name, category}`, `page`, literal `fragment`, `origin` (`campo_extraido` with `field_name` and `verified`, or `texto`), `confidence` when known, `also_in_text` when the field's date also appears in the text (deduplicated). Chronological. Reads at most the 100 most recent matching live documents (`documents_truncated` says when more matched); `limit` 1–500 (default 200) and `offset` paginate events, with `total` and `has_more`. `document_ids` (repeated or comma-separated, ≤ 100) of other projects or organizations are ignored; a `project_id` the caller cannot see is `404 PROJECT_NOT_FOUND`. `422`: `INVALID_DATE` (dates are `YYYY-MM-DD`), `INVALID_DATE_RANGE`, `UNKNOWN_EVENT_TYPE` (`event_type` may list several, comma-separated), `INVALID_DOCUMENT_ID`, `TOO_MANY_DOCUMENT_IDS` |
| `GET /schemas/templates?organization_id=` | scope `schemas:read` | Built-in configurable schema templates (`invoice`, `dte_cl`, `contract`, `policy`, `receipt`) |
| `GET /tax/cl/review?organization_id=[&project_id=&date_from=&date_to=]` · `GET /tax/cl/suppliers?…` · `GET /tax/cl/export?…&format=csv\|xlsx` | scope `documents:read` (export: `exports:read`), visible projects only, rate-limited | Chilean tax review (M19, `app/tax_cl.py`) over the latest extraction of live documents that have a Chilean tax field (DTE type, RUT, neto, IVA or exento). `review` → `{findings, not_evaluable, summary, documents_reviewed, truncated}`; finding types: `folio_repetido` (same valid issuer RUT + folio, same DTE type when both state one; leading zeros ignored), `iva_descuadre` (`|IVA − neto × 19 %|` above 1 peso per detail line, minimum 1), `iva_en_exento` (DTE 34/41 with IVA), `total_descuadre` (neto + IVA + exento + additional taxes vs total, same tolerance; a positive gap with no exento extracted is *not evaluable*), `rut_invalido` (modulo 11, issuer or receiver). Every finding lists each document with page and literal fragment for each value used; a missing, unreadable or unsupported value makes the check `not_evaluable` with a reason, never a finding. `suppliers` → per issuer RUT: count, credit notes, neto, IVA, exento, total (credit notes 61/112 subtract), missing-value counts and date range. `export` → purchase book `tipo, folio, fecha, rut_emisor, razon_social, exento, neto, iva, total, documento, documento_id`, formulas neutralized, audited (`tax_cl.export`). `date_from`/`date_to` filter on the emission date (documents without one are left out; `422 DATE_RANGE_INVALID`); a `project_id` the caller cannot read is `404 PROJECT_NOT_FOUND`. At most 5000 documents, newest first (`truncated`) |
| `GET /plans` · `GET /billing/plans?organization_id=` | public / `usage:read` | Configurable SaaS plan catalog (`FREE`, `STARTER`, `PROFESSIONAL`, `BUSINESS`, `ENTERPRISE`) |
| `GET /billing/subscription?organization_id=` · `PATCH /billing/subscription?organization_id=` | admin / owner | View or update plan, billing cycle and alert threshold (sandbox mode; no live charges) |
| `GET /billing/usage?organization_id=` · `GET /billing/statements?organization_id=` · `POST /billing/checkout-preview?organization_id=` | admin (`usage:read`) / owner | Monthly consumption meters vs limits, 80%/100% alerts, monthly statements and provider-ready checkout preview |
| `GET /jobs?organization_id=` | admin (`usage:read`) | Recent background processing jobs, attempts, retries and failure codes |
| `POST /projects/{project_id}/ask?organization_id=` | scope `documents:read` | Same body and response as `/ask`, restricted to one case (project) of the organization. A project of another organization and a missing project both return `404 PROJECT_NOT_FOUND`. Full contract, errors and limits in `docs/CASE_QUERY.md` |
| `GET /documents?organization_id=[&status=FAILED]` | scope `documents:read` | Latest 100, each with the latest job `status` and `failure_code`; `status` filters on it (e.g. `FAILED`, `QUEUED`) |
| `GET /documents/{id}?organization_id=` | scope `documents:read` | Metadata |
| `DELETE /documents/{id}?organization_id=` | member (scope `documents:write`) | Removes the stored PDF and extracted text now, hides the record, and schedules the rest for the retention purge (`204`; see DATA_RETENTION.md) |
| `GET /documents/{id}/status?organization_id=` | scope `documents:read` | Latest job: `status`, `failure_code`, `failure_message`, `attempt`, `retry_count`, `created_at`, `started_at`, `completed_at` |
| `POST /documents/{id}/process?organization_id=[&schema_id=]` | member (scope `documents:write`) | Idempotent re-queue; returns the active job if one exists |
| `GET /documents/{id}/download?organization_id=[&inline=true]` | scope `documents:read` | Original PDF |
| `GET /documents/{id}/extraction?organization_id=` | scope `documents:read` | Latest completed extraction, its fields (each with a `confidence` score), `{requires_review, validation_issues}` from the validation layer, `review {status: not_required\|pending\|approved, pending_fields}`, per-field `original_value`, `needs_review`, `correction_reason`, `corrected_at`, and `model {provider, name, prompt_tokens, completion_tokens, estimated_cost_usd}` |
| `PATCH /extraction-fields/{id}?organization_id=[&reason=]` | member (scope `documents:write`) | Body: any JSON value (≤ 64 KiB; `null` clears the value; an empty body is `422 VALUE_REQUIRED`). Marks the field verified, keeps `original_value`, records `reason` (≤ 200 chars; `confirmed` when unchanged, `unspecified` if omitted), who and when, and adds a step to the field's history |
| `GET /extraction-fields/{id}/history?organization_id=` | scope `documents:read` and access to the document's project | `{field_id, name, original_value, value, corrections: [{previous_value, new_value, changed, reason, corrected_by, corrected_by_user_id, corrected_at}]}`, oldest first. `corrected_by` is the corrector's email when a signed-in member asks and `null` when an API key asks; `corrected_by_user_id` is the corrector's user id (`null` when the correction was made with an API key). Deleting a document keeps its correction history (old values can include RUTs or names) until the document is purged at the end of the retention window; it is not shown while the document is deleted. Each field of `GET /documents/{id}/extraction` carries `correction_count`. `404 FIELD_NOT_FOUND` for another organization's field or a deleted document |
| `POST /documents/{id}/review/approve?organization_id=` | member (scope `documents:write`) | Human sign-off; `409 {detail: REVIEW_INCOMPLETE, pending_fields}` while flagged fields are unverified |
| `GET /review/queue?organization_id=` | scope `documents:read` | Documents whose latest extraction needs review and has not been approved |
| `GET /documents/{id}/export?organization_id=&format=json\|csv\|xlsx` | scope `exports:read` | Columns: `name, value, original_value, confidence, manually_verified, needs_review, correction_reason, review_status` (JSON carries the full extraction). Spreadsheet formulas are neutralized |
| `GET /finance/summary?organization_id=[&date_from=&date_to=&project_id=&field=&top=]` | scope `documents:read`; only the caller's visible projects (`project_id` not visible → `404 PROJECT_NOT_FOUND`) | Financial panel over `document_field_index` (`app/finance_stats.py`), amounts in Chilean pesos only. One amount per live document: its total field (`total_amount`, `monto_total`, `mnttotal`…, then any other `*total*` that is not a subtotal), else its only amount field (same name rules as the `amount_min` filter), or exactly `field` (must be an amount field, else `422 FIELD_NOT_AMOUNT`). Returns `kpis`, `monthly` (by the document's first issue date, gaps filled with zero), `undated`, `top_suppliers` (by issuer RUT, name from an issuer name field, `top` 1–50), `unidentified_supplier`, `distribution` (p10–p90, IQR, fences) and `excluded` (`not_clp`: value in another currency or unreadable; `foreign_currency`: currency field not CLP; `ambiguous`: two different amounts and no total; `outside_date_range`). Each aggregate has `count, total, mean, median, min, max, low_confidence` (value not confirmed by a person with confidence missing or below `CONFIDENCE_REVIEW_THRESHOLD`) and `corrected` (changed by hand). At most 20,000 documents / 50,000 index rows are read: `truncated: true` when the cap was hit. `date_from`/`date_to` apply to the document date; undated documents count only without a date range. `422 DATE_RANGE_INVALID` |
| `GET /finance/outliers?organization_id=[&date_from=&date_to=&project_id=&field=&limit=]` | scope `documents:read` | Same selection; amounts outside Tukey's fences (1.5 IQR, at least four values), farthest first (`limit` 1–100), each with `document_id, filename, field, amount, date, supplier_rut, low_confidence, corrected, direction: high\|low` |
| `GET /finance/export?organization_id=&format=csv\|xlsx[&date_from=&date_to=&project_id=&field=]` | scopes `documents:read` and `exports:read` | One row per counted document: `document_id, filename, project_id, document_date, month, amount_field, amount_clp, supplier_rut, supplier_name, low_confidence, corrected, outlier`; XLSX adds a `Mensual` sheet. Formulas neutralized; audited as `finance.export`; header `X-Finance-Truncated` |
| `GET /schemas?organization_id=`, `POST /schemas?organization_id=&name=[&prompt_instructions=]` | scope `schemas:read` / member | `POST` body is an object JSON Schema (≤ 64 KiB); optional `project_id` |
| `GET /schemas/{id}/versions?organization_id=`, `POST /schemas/{id}/versions?organization_id=[&prompt_instructions=]` | scope `schemas:read` / member | List every version of a schema, or publish a new one (body: object JSON Schema). Prior versions are kept — a job that pinned one keeps extracting against it |
| `GET, POST /api-keys?organization_id=`, `DELETE /api-keys/{id}` | admin, user-only | `POST` body: JSON array of scopes. Repeat `project_id=<uuid>` to limit the key to those projects (phase 3B); without it the key is organization-wide and the project endpoints refuse it. The secret is returned once |
| `PUT /projects/{id}/members?organization_id=` body `{user_id, access: read\|write}` · `GET /projects/{id}/members?organization_id=` · `DELETE /projects/{id}/members/{user_id}?organization_id=` | admin (owner/admin), user-only | Grants a person explicit access to one project. Owners and admins already see every project; members and viewers need a grant. Revocation takes effect on the next request. See `docs/CASE_QUERY.md`, "Autorización por expediente" |
| `GET /usage?organization_id=` | scope `usage:read` | Plan and metric totals |
| `GET /audit-logs?organization_id=` | admin, user-only | Latest 100 events |
| `POST /invitations?organization_id=`, `GET /invitations?organization_id=`, `DELETE /invitations/{id}?organization_id=` | admin, user-only | Email an invite (body `{email, role}`); the raw token is only ever sent by email |
| `POST /invitations/accept` | user-only | Body `{token}`; the signed-in user's email must match the invitation |
| `POST /webhooks?organization_id=`, `GET /webhooks?organization_id=`, `DELETE /webhooks/{id}?organization_id=` | admin, user-only | Body `{url, description?, events?}`; `url` must be a public HTTPS endpoint (SSRF-checked at creation *and* delivery time). `POST` returns the HMAC `signing_secret` once |
| `GET /alerts/rules?organization_id=` · `POST /alerts/rules?organization_id=` · `PATCH /alerts/rules/{id}?organization_id=` · `DELETE /alerts/rules/{id}?organization_id=` · `POST /alerts/rules/{id}/test?organization_id=` · `POST /alerts/run-due?organization_id=` | user-only; list: any member (non-admins see only rules with no project or of a project they can read); write, test and run-due: admin | Alertas automáticas (M12). `POST` body `{name (1–120), kind, params, project_id?, active?}`; `kind` is `field_threshold` (`{op: gt\|gte\|lt\|lte, amount ≥ 0 in CLP, field?}`: an indexed amount of `document_field_index`, CLP rules of `app/field_index.py`; without `field`, the amount fields), `date_due` (`{days 0–365, field?}`: an indexed date within the next `days` days, Chile's calendar; without `field`, names with venc/due/expir/plazo or a termino/fin/hasta/end part), `low_confidence` (`{threshold? (0,1], min_fields 1–50}`: fields of the latest completed extraction under the threshold, default `CONFIDENCE_REVIEW_THRESHOLD`), `new_document_category` (`{category}`, lower case, no spaces) or `failed_processing` (`{}`). Unknown keys or bad values → `422 {detail: {code: ALERT_PARAMS_INVALID, errors}}`; more than 50 rules → `409 ALERT_RULE_LIMIT`; a project or rule of another organization → `404`. `PATCH` body `{name?, params?, project_id?, clear_project?, active?}` (`kind` cannot change). Deleting a rule deletes its notices. Every write is audited (`alert_rule.*`). `test` body `{document_id}` (a document the caller can read, else `404 DOCUMENT_NOT_FOUND`) → `{would_fire, findings: [{title, body, evidence, ...}]}`; nothing is stored. Rules run after each extraction is stored, after a job fails, and for `date_due` every hour (beat `evaluate-due-alerts`) or on `run-due` (`{notifications, limit}`); at most 1000 notices per run |
| `GET /alerts/notifications?organization_id=[&unread=true&limit=1–100&offset=]` · `POST /alerts/notifications/{id}/read?organization_id=` · `POST /alerts/notifications/read-all?organization_id=` | user-only, any member | The caller's own notices, newest first: `{items: [{id, rule_id, document_id, title, body, payload, created_at, read_at}], total, unread_count, limit, offset}`. Only notices about live documents of projects the caller can read now (a revoked grant or a deleted document hides them). `payload.evidence` lists document, field, page, value and a short snippet. `title`/`body` come from fixed templates; values from a document are plain text (control and format characters removed, cut) and must be rendered as text. A notice of another person or organization → `404 NOTIFICATION_NOT_FOUND`. Notices go only to active members who can read the document's project; the same finding (rule + document + reason) is told once per person |
| `GET /health`, `GET /ready`, `GET /metrics` | public | Liveness / database readiness / Prometheus metrics |

### Scopes

`documents:read`, `documents:write`, `schemas:read`, `exports:read`, `usage:read`.

### Roles

`OWNER > ADMIN > MEMBER > VIEWER`. Viewers are read-only; members upload and edit; admins manage keys and read audit logs.

## Example

```bash
API=http://localhost:8000

# Register (returns a JWT and the organization id)
curl -s $API/api/v1/auth/register -H 'content-type: application/json' \
  -d '{"email":"me@example.com","password":"correct-horse-battery","organization_name":"Acme"}'

# Create a project, upload a PDF, wait for processing, export
curl -s -X POST "$API/api/v1/projects?organization_id=$ORG&name=Invoices" -H "Authorization: Bearer $TOKEN"
curl -s -X POST "$API/api/v1/documents?organization_id=$ORG&project_id=$PROJECT" \
  -H "Authorization: Bearer $TOKEN" -F file=@invoice.pdf
curl -s "$API/api/v1/documents/$DOC/status?organization_id=$ORG" -H "Authorization: Bearer $TOKEN"
curl -s "$API/api/v1/documents/$DOC/export?organization_id=$ORG&format=csv" -H "Authorization: Bearer $TOKEN"

# Machine access with a scoped key
curl -s -X POST "$API/api/v1/api-keys?organization_id=$ORG&name=ci" \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '["documents:read","exports:read"]'
```

## Extraction schemas

A schema is an object JSON Schema describing the `fields` the model should return. Picking one explicitly (`schema_id` on upload or reprocess) pins its *latest version at that moment* to the job, so editing the schema later never retargets a job already in flight. Without an explicit choice, the worker uses the newest **active** schema of the document's project, falling back to the newest organization-wide schema. Either way the resolved version is recorded on the extraction run. OpenAI *strict* structured output is requested only when every object in the schema sets `additionalProperties: false` and lists all of its properties in `required`; otherwise the model is called in non-strict mode.

A schema can have multiple versions (`POST /schemas/{id}/versions`); `GET /schemas/{id}/versions` lists them newest-first.

## Confidence scores and validation

Every extraction asks the model for a 0–1 confidence score per field alongside the value itself (`ExtractionField.confidence`, also in the `GET .../extraction` response). Right after extraction, two independent checks run before the result is considered final:

1. **JSON Schema conformance** — the extracted `fields` object is validated against the resolved schema version (`app.validation.validate_fields`). A `pattern` is checked with Python's `re` module, not an ECMAScript engine: the common syntax is the same, but ECMA-only forms (for example `\p{L}` Unicode classes, or `(?<name>...)` written for JavaScript) either fail to compile or match differently. Write and test patterns for Python. A `pattern` Python can't compile, such as `\p{L}`, is refused when the schema is saved (422 `SCHEMA_INVALID`). One difference compiles and still matches differently: in Python `$` also matches just before a final newline, so `^\d+$` accepts `"123\n"`. End the pattern with `(?!\n)$` to refuse it: it works the same in Python and JavaScript, unlike Python's `\Z`, which JavaScript doesn't have.
   A `pattern` (or a `patternProperties` name) longer than 1000 characters, or with an unbounded repeat inside another one, such as `(a+)+` or `(\w*\s?)*`, is also refused on save (422 `SCHEMA_INVALID`): Python's `re` can take exponential time on such a pattern, and it would hold the worker until the 2-second validation limit below. Write the inner repeat possessively (`(a++)+`) or with an atomic group (`(?>a+)+`) if you need that shape. Known limit: the check doesn't catch alternatives that can match the same text under a repeat, such as `(a|a)*` or `(a|aa)+`, which can also take seconds on a short string that almost matches. Validation of an extracted value stops after 2 seconds: the run gets the issue `FIELDS_VALIDATION_TIMEOUT`, the document goes to review and no repair is requested. Keep the branches of a repeated group from matching the same text, as they do in those two examples.
   When a schema is saved, the check for `$ref`, `$id`, `$anchor` and `$dynamicAnchor` looks at every object in it, not only at subschemas. A schema that uses those names as data (inside `const`, `enum`, `default` or `examples`) or as a property name is refused too (422 `SCHEMA_INVALID`), even though jsonschema would ignore them there. Rename the property, or leave those keys out of the example values.
2. **Mandatory review** — fields named in `ALWAYS_REVIEW_FIELDS` (default `governing_law,counterparty`) are always flagged when they have a value, because the evaluation showed the model is confidently wrong on them.
3. **Confidence thresholding** — any field below `CONFIDENCE_REVIEW_THRESHOLD` (default `0.70`) is flagged, regardless of schema validity.

Neither check blocks persistence — the run is still saved with whatever the model returned — but a run with any issue is marked `requires_review: true`, and `GET /documents/{id}/extraction` returns both that flag and the `validation_issues` list (`{field, rule, message}`) so a reviewer or an automated pipeline can route it before trusting it.

## Webhooks

Subscribe to `document.completed` / `document.failed` and every matching event fires a signed `POST`:

```json
{"event": "document.completed", "data": {"document_id": "..."}}
```

Headers: `X-DocMind-Event: document.completed` and `X-DocMind-Signature: sha256=<hex HMAC-SHA256 of the raw body, keyed with the webhook's signing_secret>`. Verify it before trusting the payload. The signing secret is derived (never stored) from `JWT_SECRET` and the webhook id, and is shown to you exactly once, in the `POST /webhooks` response.

The target URL must be a public, routable HTTPS endpoint — anything resolving to a private, loopback, link-local or reserved address is rejected both when the webhook is created and again on every delivery attempt (DNS can change in between).

---
Relacionado: [[empresa]]


## Procedencia de los campos (desde 2026-10-26)

Cada campo de `GET /api/v1/documents/{id}/extraction` incluye:

* `trust`: `human_reviewed` (una persona lo confirmó o corrigió), `automatic_evidenced` (el valor aparece en el texto propio del documento, embebido o DOCX, y no tiene incidencias abiertas), `automatic_evidenced_ocr` (lo mismo, pero el texto donde aparece salió del OCR: coincide con lo que leyó el OCR, y un error del OCR copiado por el modelo también coincidiría) o `automatic_unverified` (no se localizó, tiene incidencias, o es de una ejecución anterior a esta función). Un cliente que solo acepte sin revisión los valores `automatic_evidenced` deja fuera, como antes, todo lo que no tiene ese respaldo. Desde esta versión, eso incluye también los valores leídos por OCR.
* `evidence`: `status` (`exact`, `normalized`, `not_found`, `not_applicable`, `unavailable`), `document_id`, `page`, `snippet` (fragmento literal del texto extraído) y `source` (`embedded_text`, `ocr` o `docx`: de dónde salió el texto citado; `null` si no hay página). Con `source: ocr`, `exact` significa que el valor coincide con lo que leyó el OCR, no que el escaneo se haya leído bien: un error del OCR copiado por el modelo también coincide.
* `confidence`: autoinformada por el modelo y **no calibrada** salvo que el servidor tenga configurado `CONFIDENCE_CALIBRATION_FILE` con un mapa ajustado para ese proveedor y modelo (ver `docs/EVALUATION.md`, «Calibrating confidence»); sin calibrar es una pista para ordenar, no una probabilidad. Si el valor se encontró en una página leída por OCR, la confianza del campo (calibrada o no) no supera la confianza OCR de esa página, y si así queda bajo `CONFIDENCE_REVIEW_THRESHOLD` el campo va a revisión. Este tope cubre páginas mal escaneadas; una sola palabra mal leída en una página que se leyó bien (por ejemplo "Eiemplo" en una página con confianza 0,90) la marca la regla de confianza OCR por palabra (`ocr_low_confidence`). El `result.confidence` de la ejecución conserva lo que informó el modelo.

La respuesta incluye además `method`: `kind`, `text_source` (`embedded_text`, `ocr` o `docx`) y `confidence_calibrated` (`true` solo si esa ejecución usó un mapa de calibración; `result.confidence` conserva siempre lo que informó el modelo).

Documentos procesados antes del 22-12-2026 (#143): en un PDF mixto (unas páginas con texto embebido y otras escaneadas), esas ejecuciones marcaron todas las páginas como leídas por OCR. Por eso su `evidence.source` dice `ocr` también en páginas que tenían texto propio, hasta que el documento se reprocesa. El valor y la página citada son correctos; solo la etiqueta del origen es más conservadora de lo que corresponde. Con #154, esos mismos campos salen además como `trust: automatic_evidenced_ocr` en vez de `automatic_evidenced`. No hay migración que lo corrija: reprocesar el documento basta. Los PDFs que son todo escaneo o todo texto embebido no cambian.

Limitación: `normalized` significa que el número o la fecha aparece en el documento, no que sea el campo correcto. Un importe puede coincidir con otra línea del mismo documento. Por eso dos coincidencias se marcan como débiles y mandan el campo a revisión con la incidencia `weak_evidence`: un número corto o un año (aparecen en casi cualquier documento) y una sola palabra que solo se encontró ignorando las tildes (`Pago` para `Pagó`) cuando el documento la imprime más de una vez.


## Preguntas, conversaciones y versiones (ADR-005)

| Método y ruta | Quién | Qué hace |
|---|---|---|
| `POST /api/v1/ask?organization_id=` | lectura (`documents:read`) | Respuesta sobre los expedientes que el usuario puede leer |
| `POST /api/v1/projects/{id}/ask?organization_id=` | lectura del expediente | Respuesta sobre un expediente |
| `POST /api/v1/conversations?organization_id=` `{"project_id": null}` | usuario con sesión (no claves API) | Crea una conversación privada (201). 503 `CONVERSATIONS_DISABLED` sin `CONVERSATION_ENCRYPTION_KEY` |
| `GET /api/v1/conversations?organization_id=` | su usuario | Lista las conversaciones propias |
| `GET /api/v1/conversations/{id}?organization_id=` | su usuario | Turnos descifrados, en orden |
| `POST /api/v1/conversations/{id}/ask?organization_id=` `{"question"}` | su usuario | Pregunta dentro de la conversación; guarda pregunta y respuesta cifradas. 409 `CONVERSATION_CONFLICT` si otra petición añadió un turno a la vez |
| `DELETE /api/v1/conversations/{id}?organization_id=` | su usuario | Borra la conversación y todos sus turnos (204) |
| `POST /api/v1/documents/{id}/versions?organization_id=` (multipart `file`) | escritura del expediente | Sube una versión nueva: reprocesa y reindexa. 409 `DOCUMENT_BUSY` mientras se procesa; `{"status": "unchanged"}` si es el mismo archivo |

Cualquier conversación ajena (de otro miembro, de un administrador o de otra organización) responde 404, igual que un id inexistente.

Respuesta de las rutas de pregunta:

```json
{
  "answer": "…", "abstained": false,
  "mode": "extractive | generative",
  "dropped_claims": 0,
  "citations": [{"document_id": "…", "document": "contrato.pdf", "page": 2, "page_basis": "explicit",
                 "score": 0.71, "label": "contrato.pdf, p.2", "chunk_index": 3, "excerpt": "…"}],
  "conflicts": [{"kind": "value_mismatch", "needs_human_review": true, "sources": [{"document": "…", "page": 1, "text": "…"}]}]
}
```

* `dropped_claims`: frases generadas que se eliminaron porque ninguna fuente citada las respalda (solo en `ASK_MODE=generative`).
* `conflicts`: posibles discrepancias de fechas, cifras o negación con una fuente citada. Es heurístico y nunca decide qué fuente tiene razón.
* 503 `VECTOR_INDEX_UNAVAILABLE` (Qdrant caído) y 503 `LLM_UNAVAILABLE` (modelo caído en modo generativo) se pueden reintentar.

### Chat multidocumento (M6)

`POST /api/v1/ask/multidoc?organization_id=` hace una pregunta sobre varios documentos en uno de cuatro modos:

| `mode` | Qué devuelve |
|---|---|
| `answer` (por omisión) | La respuesta de `/ask` sobre el alcance, en `result` (misma forma que arriba). |
| `compare` | `columns`: por documento, la respuesta que `/ask` daría limitada a ese documento (`answer`, `abstained`, `citations`). Mínimo 2 documentos. |
| `contradictions` | `contradictions`: pares de frases de dos documentos **distintos** que difieren sobre lo mismo (fechas, cifras o negación), cada lado con su cita. `needs_human_review: true` siempre. Mínimo 2 documentos. |
| `obligations` | `obligations`: por documento, frases que establecen una obligación, un plazo o un responsable, con `deadline` y `responsible` copiados de la frase (o `null` si la frase no los dice). |

Alcance (uno, o ninguno solo en `answer`, que entonces usa todos los proyectos legibles): `document_ids` (hasta 25, los repetidos cuentan una vez), `project_id`, `tag` o `category`. `project_id` puede combinarse con los otros para acotarlos. El modelo de datos no tiene carpetas ni clientes; las dos clasificaciones que existen son la etiqueta y la categoría del documento. Fuera de `answer` sin lista, un alcance de más de 25 documentos responde 422 `SCOPE_TOO_LARGE`; uno vacío, 422 `SCOPE_EMPTY`; ninguno, 422 `SCOPE_REQUIRED`; un solo documento en `compare` o `contradictions`, 422 `MULTIDOC_NEEDS_TWO_DOCUMENTS`.

Citas y abstención: cada hallazgo es una frase de un fragmento recuperado (o, con `ASK_MODE=generative`, una frase que propuso el modelo) y se conserva solo si la misma verificación de frases de las respuestas generadas la encuentra en el pasaje que cita. Una cita a un pasaje que no existe, o una frase con una cifra o una redacción que el pasaje no tiene, se descarta y se cuenta en `dropped_claims`. Sin hallazgos, `abstained: true` y `message` explica por qué. El texto de los documentos es dato no confiable: las frases que parecen instrucciones para un modelo no se muestran como hallazgo y se cuentan en `suspicious_passages`.

```json
{
  "mode": "obligations", "answer_mode": "extractive", "abstained": false, "message": null,
  "findings": 1, "dropped_claims": 0, "suspicious_passages": 0,
  "scope": {"type": "documents", "project_id": null,
            "documents": [{"id": "…", "filename": "contrato_a.pdf", "project_id": "…", "indexed": true}]},
  "obligations": [{"document_id": "…", "document": "contrato_a.pdf", "abstained": false,
                   "items": [{"text": "El Proveedor Andes deberá entregar el informe mensual dentro de 10 días hábiles.",
                              "deadline": "dentro de 10 días hábiles", "responsible": "Proveedor Andes",
                              "method": "quoted", "citation": {"document_id": "…", "page": 1, "excerpt": "…"}}]}]
}
```

La consulta queda en el historial (`GET /ask/history`, `mode: multidoc:<modo>`, sin texto de documentos en el resumen) y en la auditoría (`document.ask_multidoc`, sin la pregunta). Cuenta para la cuota mensual de consultas.

## Sincronización con ContextRAG (retirada)

Las rutas `/api/v1/contextrag/events…` se retiraron en la fase 2 de `docs/CONTEXTRAG_SYNC_RETIREMENT_PLAN.md` (2026-11-12) y ahora responden 404. La tabla `contextrag_events` se conserva hasta la fase 3, que requiere autorización.

## Interfaz: estado de verificación

La página de un documento muestra, por campo, si el valor se encontró en el texto (y en qué página), si lo confirmó una persona, y que la puntuación del modelo no está calibrada.
