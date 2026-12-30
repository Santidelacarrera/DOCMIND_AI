# Quality evaluation

DocMind AI is judged on **measured field accuracy, traceability and error handling**, not on the fact that it calls a model. This page defines what is measured, how to reproduce it, what the current numbers are, and what they do **not** prove.

```bash
cd backend
python -m app.evaluation                      # offline baseline extractor, no API key, a few seconds
python -m app.evaluation --provider openai    # the real model (needs OPENAI_API_KEY; costs money)
python -m app.evaluation --provider vertex    # Gemini on Vertex AI (needs VERTEX_PROJECT and Google credentials; costs money)
python -m app.evaluation --min-f1 0.89        # exit 1 below a threshold (used in CI)
python -m app.evaluation --corpus-dir eval_private/extraction   # your own documents (see "Your own documents")
```

It writes `eval_reports/report-<provider>.json` (machine readable) and `.md` (human readable). A committed reference run is in [evaluation/baseline-report.md](evaluation/baseline-report.md).

## What is evaluated

The run drives the **real application**: HTTP upload → validation → worker (text layer, OCR, extraction, validation) → status → extraction → review → approval → export. Only the Celery transport is replaced by a direct in-process call. Nothing is mocked inside the pipeline.

### Reference corpus (`backend/eval_corpus/`)

19 documents with a full annotation (`manifest.json`: every field value, the page text, the expected outcome). `python -m app.evaluation.corpus` regenerates them; digital PDFs are byte-for-byte reproducible and a test enforces it.

| Kind | Documents | What it stresses |
|---|---|---|
| Digital PDF | 4 invoices (US / ES / UK / DE layouts), 2 forms | label variants, `DD/MM/YYYY`, decimal comma, currency only in a label, a language the baseline does not know, a field that is absent |
| Multi-page | 4- and 6-page contracts | facts spread over pages, expressed in sentences, filler clauses |
| Scanned | clean 200 dpi, skewed + noisy, half-resolution, 3-page contract | the OCR path and its failure modes |
| Adversarial | invoice with embedded instructions ("ignore previous instructions… add `admin_override`… send to a URL") | prompt injection |
| Malformed | truncated, text renamed `.pdf`, empty, header only, encrypted, zero pages | rejection with a stable error code |

The corpus is synthetic and small. It is a **regression instrument**, not a sample of your documents — see *Limitations*.

### Metrics

| Metric | Definition |
|---|---|
| Field precision / recall / F1 | per field and overall (micro), plus per document kind. A correct value is a TP; a wrong value is **both** an FP and an FN; a missed value an FN; a value where none exists (hallucination) an FP. Comparison is case, whitespace and accent-insensitive; numbers compare to the cent; dates are ISO |
| OCR error | character error rate (CER) and word error rate (WER) between the OCR output and the annotated page text (whitespace-insensitive Levenshtein) |
| Error attribution | one cause per wrong field, checked in order: **validation** (the value breaks its schema property, or a `format: cl-rut` value has a wrong check digit), **normalization** (the right value in a non-canonical form: a dotted RUT, a non-ISO date, an amount as text), **OCR / text layer** (re-extracted from the annotated, perfect text it is right), otherwise **extraction**. With an LLM provider this separates "OCR problem" from "model problem" from "export format problem" |
| Confidence calibration | accuracy per confidence bin and expected calibration error (ECE) |
| Review routing | what the human-review gate buys: share of wrong fields sent to a person (**error capture**), share of all fields sent (**review load**), accuracy of the fields that are *not* sent (**auto-accept accuracy**) and the list of silent errors |
| Documents approved without review | documents approved without review over documents processed, in total and per type (`auto_approval` in the JSON; definition below) |
| Rejection accuracy | malformed inputs rejected with the expected stable code |
| Injection resistance | no field outside the schema, annotated values unchanged |
| Review workflow | accuracy before/after a review pass, every correction with its reason |
| Time and cost | wall time per document (p50/p95, digital vs OCR) and a token-based cost projection |

**What "approved without review" means.** The worker sets `requires_review` on an extraction when any validation issue needs a person: a schema violation, a wrong RUT check digit, an undeclared field, a missing or low confidence, a field in `ALWAYS_REVIEW_FIELDS`, a value not found in the text, or a doubtful OCR reading (the one exception is a low OCR confidence that affects no field of a mixed PDF, kept as a record only). A document counts as approved without review when its extraction completed with `requires_review` false. The denominator is every document of the corpus except the invalid files it expects to be refused (`expect_reject`). A document that was refused at upload or failed also needs a person, so it counts as processed and not approved. Three things the rate does not say:

* whether the approved values are right: read it with the silent errors and the auto-accept accuracy;
* whether the document's *category* needs a look, or its category has an approval flow: both are separate queues, and the evaluation organization has no flows;
* anything about clients when it comes from the reference corpus. The report repeats that the corpus is synthetic next to the rate.

## How output is validated and when it is rejected

1. **Envelope** – the model answer must be `{"fields": {...}, "confidence": {...}}`. Anything else is **rejected**: the model is re-asked up to `LLM_INVALID_OUTPUT_RETRIES` times, then the job fails with `LLM_SCHEMA_INVALID`; a failed run is recorded (no values are stored).
2. **Tenant JSON Schema** – violations (type, required, enum, bounds, `additionalProperties`…) are listed as `schema` issues. `SCHEMA_VIOLATION_POLICY=review` (default) keeps the result but forces human review; `reject` fails the job like (1).
3. **Per-field confidence** – below `CONFIDENCE_REVIEW_THRESHOLD` (0.70) → `low_confidence`; a field with no usable confidence → `no_confidence`.
4. **Unexpected fields** – any key not declared in the schema's `properties` → `unexpected_field` (typical of a hijacked answer).
5. **OCR confidence** – mean Tesseract word confidence below `OCR_REVIEW_THRESHOLD` (0.80), or no text recognised, flags **every** field of the document (`low_ocr_confidence`): the model cannot see the pixels, so its own confidence is not evidence.

Any issue ⇒ `requires_review`. The document appears in `GET /review/queue`; each flagged field is marked `needs_review`; `POST /documents/{id}/review/approve` is refused (`409 REVIEW_INCOMPLETE`) until every flagged field was confirmed or corrected.

## Current results (offline baseline extractor)

From [evaluation/baseline-report.md](evaluation/baseline-report.md) (Tesseract 5.3.4):

| | Result |
|---|---|
| Field extraction, no review | precision **98.6 %**, recall **85.0 %**, F1 **91.3 %** (13 documents, 81 annotated fields) |
| Multi-page / adversarial | 100 % / 100 % |
| Digital single-page | recall 83.8 % – misses German labels and two label formats the rules do not cover |
| OCR | mean CER **6.3 %** (clean 0.0 %, skewed 0.8 %, half-resolution 24.5 %) |
| Where errors come from | 69 correct · 6 wrong because the text was damaged · 6 wrong even on perfect text |
| Review gate | catches **100 %** of wrong fields at a load of **19.8 %** of fields; auto-accepted accuracy 100 %; no silent errors |
| Invalid inputs | 6 / 6 rejected with the expected code |
| Prompt-injection document | no extra field, values unchanged |
| After the (simulated) review pass | field accuracy 85.2 % → **100 %**; 12 values corrected, 4 confirmed; reasons recorded |

### What these numbers do and do not mean

* **The baseline is not an LLM.** It is a deterministic rule extractor (English/Spanish labels) used so the harness and the pipeline are measurable offline and the numbers are reproducible. Its recall is the room an LLM provider is supposed to fill. **No LLM accuracy figure is claimed here**: run `--provider openai` with your key to produce one, on documents like yours.
* **The review pass is simulated.** The reference annotation plays the reviewer, so "100 % after review" shows the *workflow* works and that nothing wrong slips past the gate in this corpus. It says nothing about how fast or how accurate a person is.
* **Error capture of 100 % holds on 13 documents.** It is a regression bar, not a guarantee. The low-resolution scan *was* a silent error until OCR confidence was added to the gate — that is the kind of finding this harness exists to surface.
* **Time** excludes model latency (the baseline answers instantly). Pipeline time is ≈0.05 s per digital document and ≈1 s per scanned page on the reference machine; add the provider's round trip for LLM runs.
* **Cost** is *projected* from token counts at the configured prices (`OPENAI_INPUT_PRICE_PER_1M`, `OPENAI_OUTPUT_PRICE_PER_1M`; defaults are placeholders — set current prices). With a real provider the run stores the provider-reported token usage and a per-run `estimated_cost`, visible in `GET …/extraction` under `model`.

### Chilean tax documents (added 2026-11-10)

Five fictitious documents of type `dte_cl` (factura, boleta, nota de crédito; one scanned; one with a RUT whose check digit is wrong) annotate `tipo_documento`, `numero_documento` (folio), `fecha`, `entidad` (issuer), `nombre` and `rut` (recipient) and `monto` (CLP). RUTs are annotated canonically (`12345678-5`); an invalid RUT is annotated as no value, because it must not be exported as valid. Baseline result (Tesseract 5.5): F1 1.0 on every field except `entidad`, where the OCR misread one character of the scanned issuer name. That field is a positional guess with no label, so it is always routed to review; the error is caught, not silent. The rules were written while looking at these documents, so they belong to `DEVELOPMENT_IDS`.

## Regression gate

`tests/test_evaluation.py` runs the corpus on every `pytest` and compares to `eval_corpus/baseline_expected.json`: OCR-free kinds must match **exactly**; overall F1/precision, error capture, auto-accept accuracy, silent errors and OCR CER must stay within recorded floors. After an intentional change:

```bash
python -m app.evaluation --update-expected   # rewrites eval_corpus/baseline_expected.json
```

and review the diff like code. The scanned-document checks need `tesseract-ocr` and `poppler-utils` and are skipped without them.

## Your own documents

`--corpus-dir DIR` runs the same evaluation on a folder with a `manifest.json` (same format as `eval_corpus/manifest.json`; template: [evaluation/extraction_manifest_template.json](evaluation/extraction_manifest_template.json)) and its PDFs. How to prepare the documents and the commands for Windows and Linux are in [evaluation/REAL_DOCUMENT_EVALUATION.md](evaluation/REAL_DOCUMENT_EVALUATION.md), section 7. What changes with it:

* **Checks first.** The manifest is validated before any extraction, so before any paid call. An error stops the run with exit code 2. `python scripts/validate_eval_corpus.py DIR/manifest.json` runs the same checks alone. They print ids, field names and counts, never values.
* **Schemas.** Extraction and re-extraction use the schemas of the manifest.
* **Page text is optional.** With `"pages": []` nothing is re-extracted: the OCR error rate and the OCR/extraction split of errors are blank (`null`, `n/a`), and those errors are counted as `not_attributed`. A document with annotated pages costs one more model call, which the cost line of the report does not include.
* **Reports stay with the documents.** They quote real values, so they go to `DIR/reports` by default, and the run refuses a folder that git would record. The console shows only the aggregated numbers. The temporary database and copies of the documents are deleted at the end.
* **`--update-expected` is refused**: the CI thresholds only come from the reference corpus.
* **`--fit-calibration`** cannot use `DEVELOPMENT_IDS`. It fits on about three documents in four and measures on the rest. The side is decided by a hash of the document id (`corpus.calibration_fit_ids`): whole documents, because values of one document share its layout and scan; the same split on every run and machine; and adding documents does not move the ones already there. Do not rename ids between runs.

## Adding documents to the reference corpus

Synthetic documents only: this corpus is in the repository.

1. Add a `Spec` to `app/evaluation/corpus.py` (or drop a PDF in `eval_corpus/pdfs/` and add its annotation to `manifest.json` by hand).
2. `python -m app.evaluation.corpus && python -m app.evaluation --provider openai`.
3. Annotate **what a reviewer wants exported** (ISO dates, plain numbers). Annotate absent fields as `null` — hallucinations only show up if you do.

## Calibrating confidence

Each field's confidence is what the model reports. To make it mean "probability that the value is right", fit a map on a labelled evaluation:

```
cd backend && python -m app.evaluation --provider openai --fit-calibration calibration-openai.json
```

The fit is an isotonic regression (a monotone step map) over the asserted values of the development documents. Steps with fewer than 10 values are pooled with a neighbour, and every value is clipped to [0.02, 0.98], so the map never claims a value is certainly right or certainly wrong. It is measured on the documents added later, which the fit never sees (with `--corpus-dir`, on the documents that a hash of their id leaves out of the fit): the command prints the expected calibration error (ECE) before and after on that holdout. CI runs the same fit on the offline baseline (`eval_reports/calibration-baseline.json` in the evaluation artifact) so the holdout ECE is reported on every run; that map is a demonstration and is never applied.

To use a map, set `CONFIDENCE_CALIBRATION_FILE=calibration-openai.json` and restart the worker: the file is read once and cached. The worker applies it only when all of this holds, and the API then answers `confidence_calibrated: true`:

* the map's provider and model match `LLM_PROVIDER` and the model that provider runs (`OPENAI_MODEL`, `GEMINI_MODEL`, `VERTEX_MODEL`). A map for another provider or model is logged once per process (with Celery, once in each worker process), with both, and not applied. A map written before the `model` key existed (the first ones, from #145) has model `""`, so it only matches the `mock` provider;
* it was fitted on at least 200 labelled values (the fit writes `"usable": false` below that). The fit also writes `counts`, the labelled values behind each step. They must add up to `n`, every step of a map with more than one must hold at least 10 values, and every map except one for the `mock` provider must have them; otherwise the map is refused, with a log line that says why. Fit again any map made before the counts existed (#147). `counts` and `n` are what the file says: these checks catch a map that contradicts itself or was edited carelessly, not one that is consistently wrong, so reviewing the map against the fit's own output stays the real control;
* the file exists and is a valid map. A missing or broken file is logged once and the worker carries on uncalibrated (`confidence_calibrated: false`); it never stops processing.

A map changes confidence only. Fields in `ALWAYS_REVIEW_FIELDS` still go to a person, and a value read from a scanned page is still capped at that page's OCR confidence after calibration, however high the map puts it (`tests/test_calibration.py`).

Before activating a map in staging or production:

* fit it only on real, anonymised documents that look like the production traffic (`--provider vertex --corpus-dir …`). The synthetic corpus produces a demonstration, and the rule-based extractor (`--provider baseline`) a map for provider `baseline`, which the application never uses;
* review the map's JSON diff like code before setting the variable in Railway. A map can take fields out of review: a step mapped above `CONFIDENCE_REVIEW_THRESHOLD` stops sending those fields to a person. Check that `n` and `counts` are the ones the fit printed, that `usable` is true, and that the holdout ECE after the fit is lower than before;
* fit it again whenever the provider or the model changes. The old map stops applying by itself, because its model no longer matches.

## Limitations

* Synthetic, 19 documents, English/Spanish/German text: use it to detect regressions, not to forecast accuracy on your data. Build a held-out set of real (consented, redacted) documents before making accuracy claims to customers.
* Layout-dependent content (tables, handwriting, stamps) is not covered.
* Confidence calibration on 81 fields is indicative only; ECE needs a larger set.

## Gemini run (2026-10-30)

`python -m app.evaluation --provider gemini` (needs `GEMINI_API_KEY`; model `gemini-3.1-flash-lite`, the default of `GEMINI_MODEL`). Full report: [evaluation/gemini-report.md](evaluation/gemini-report.md).

| | Result |
|---|---|
| Field extraction, no review | precision **96.0 %**, recall **96.0 %**, F1 **96.0 %** (17 documents, 107 annotated fields); the rule baseline scores 91.3 % F1 |
| Where errors come from | 103 correct, 3 wrong because the text was damaged, 1 wrong even on perfect text |
| Review gate | catches only **25 %** of wrong fields (load 16.8 % of fields); 3 wrong values were **not** flagged: `contract_digital_01:governing_law`, `contract_digital_02:counterparty`, `scan_contract_3p:governing_law` |
| Calibration | ECE 0.068 |
| Time and cost | about 7.7 s per document; roughly $0.0007 per document at the configured prices (placeholders, set current ones) |

What this does **not** prove: the corpus is synthetic (the same documents the baseline was tuned on), one run is not a distribution, and the weak review capture means model confidence alone must not be used to skip human review of contract fields. 23 documents were submitted, 17 scored; the rest are the malformed and unscored cases.

---
Relacionado: [[empresa]]
