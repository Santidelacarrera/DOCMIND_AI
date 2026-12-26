# Contrato de extracción y reevaluación `extraction.v1` (propuesta)

Estado: **propuesta para revisión** (QA, seguridad y aprobación de Santiago). Nada de este documento cambia el código todavía.
Base leída: `main` en `8e14771` (la rama `dev` no existe en el repositorio). Archivos leídos: `backend/app/processing.py`, `backend/app/validation.py`, `backend/app/worker.py` (flujo `_compute`, `_commit_success`, `_commit_failure`, `_run_claimed`), `backend/app/routers/documents.py` (`_extraction_payload`, `_review_state`), `backend/app/models.py` (`ExtractionRun`), `backend/app/core.py` (valores por defecto), `backend/app/provenance.py` (solo nombres de reglas) y `backend/app/evaluation/{metrics,runner}.py` (solo firmas y el resumen de revisión).

Esquema formal de la salida: [`extraction-output-v1.schema.json`](extraction-output-v1.schema.json) (JSON Schema 2020-12, validado con `Draft202012Validator.check_schema`).

---

## 1. Entrada

| Campo | Tipo | Origen hoy | Regla del contrato |
|---|---|---|---|
| `document_id`, `job_id`, `organization_id` | UUID | `ProcessingJob` | obligatorios |
| contenido | bytes en storage | `_read_object` | falta el objeto → `STORAGE_OBJECT_MISSING` (permanente); storage caído → `STORAGE_UNAVAILABLE` (reintentable) |
| `mime_type` | string | `Document.mime_type` | PDF, DOCX y los formatos de `ingestion/formats.py`; el resto se rechaza en la subida |
| `schema_version_id` | UUID o null | `resolve_schema_version` | el esquema del tenant debe ser `type: object`; sin esquema se extrae libre y **nunca** se aprueba automáticamente (ver §3) |
| `prompt_instructions` | string ≤ 4000 | versión del esquema | se agrega a las instrucciones fijas; el documento siempre va cercado entre `<document>` y `</document>` |

Límites que forman parte del contrato (hoy en `core.py`): `max_pdf_pages=100`, `max_pdf_text_chars=500000`, ventana LLM `openai_max_input_chars=100000` con 1 página de solapamiento, `openai_max_output_tokens=2000`, `processing_timeout_seconds=300`.

## 2. Salida (`extraction.v1`)

Un único objeto por documento procesado, emitido tanto si el run termina bien como si falla:

```json
{
  "contract_version": "extraction.v1",
  "run_id": "…", "document_id": "…", "job_id": "…", "schema_version_id": "…",
  "status": "completed",
  "decision": "auto_approved | needs_review | rejected",
  "fields": {
    "total_amount": {"value": 15000, "confidence": 0.55, "evidence_status": "exact",
                      "page": 2, "needs_review": true, "rules": ["low_confidence"], "reevaluated": true}
  },
  "validation_issues": [{"field": "total_amount", "rule": "low_confidence", "message": "…"}],
  "reevaluation": {"attempted": true, "trigger_rules": ["low_confidence"], "target_fields": ["total_amount"],
                   "accepted": false, "issues_before": 1, "issues_after": 1, "skipped_reason": null},
  "usage": {"llm_calls": 2, "prompt_tokens": 18400, "completion_tokens": 610, "tokens_estimated": false,
            "cost_usd": 0.003126, "cost_estimated": false, "price_source": "configured", "budget_usd": 0.05},
  "source": {"format": "pdf", "text_source": "embedded_text", "pages": 3, "ocr_used": false,
             "provider": "openai", "model": "…"},
  "failure": null
}
```

Reglas de estabilidad:
- `contract_version` es obligatorio. Añadir un campo opcional o una regla nueva sube a `extraction.v1.x`; quitar o renombrar un campo, o cambiar su tipo, exige `extraction.v2`.
- `rule` es una lista cerrada: `schema`, `unexpected_field`, `cl_rut`, `no_confidence`, `low_confidence`, `mandatory_review`, `low_ocr_confidence`, `ocr_low_confidence`, `value_not_in_document`, `ambiguous_date`, `weak_evidence`.
- `confidence` sigue siendo autodeclarada y no calibrada (`method.confidence_calibrated=false` hoy en la API).
- Compatibilidad: `GET /documents/{id}/extraction` mantiene sus claves actuales y **añade** `contract_version`, `decision`, `reevaluation` y `usage`. `requires_review` queda como alias de `decision != "auto_approved"`.

## 3. Aprobación automática y métrica frente a la referencia (~64.7 %)

Definición propuesta:
- **Aprobación automática** (`decision = auto_approved`): `status = completed`, `schema_version_id` no nulo y `validation_issues` vacío después de la reevaluación. Es exactamente `requires_review = false` de hoy, más la condición de esquema.
- **Tasa de aprobación automática** = `auto_approved / documentos procesados`, donde el denominador incluye los runs `failed` (hoy un `LLM_SCHEMA_INVALID` deja un run fallido y los demás fallos no dejan run, por lo que se contarían por `ProcessingJob`). Se excluyen solo los rechazos en la subida.
- **Precisión de la aprobación automática** = documentos auto-aprobados con todos sus campos correctos / auto-aprobados, medida con el corpus anotado de `evaluation/`. Sin esta segunda cifra la tasa se puede subir bajando el umbral.

Puerta propuesta para congelar el pipeline:
1. tasa de aprobación automática ≥ 0.647 en el corpus de referencia (o la cifra que fije Santiago), con el mismo proveedor y modelo;
2. precisión de la aprobación automática ≥ 0.98 (a confirmar);
3. `error_capture_rate` de `evaluation.metrics.review_routing` no baja frente al último informe.

Punto abierto: el 64.7 % de C.M.T. Salud no aparece en el repositorio, así que no pude verificar si se midió por documento o por campo, ni sobre qué denominador. Hay que fijar eso antes de usarlo como referencia.

## 4. Control de costo por documento y token

Hoy (`worker._compute`, `processing.estimate_cost`):
- `ExtractionRun` guarda `prompt_tokens`, `completion_tokens` y `estimated_cost`, y el costo va al contador `LLM_ESTIMATED_COST_TOTAL` y al medidor de uso `ai_cost_microusd`.

Fugas encontradas (el costo real queda **por debajo** de lo registrado):
- **C1.** Si el primer sobre es inválido y se pide de nuevo (`llm_invalid_output_retries=1`), los tokens del intento descartado no se suman.
- **C2.** Si la llamada de reparación devuelve un sobre inválido, sus tokens tampoco se suman.
- **C3.** Un reintento de job (`MAX_RETRIES=3`, más `recover_stuck_jobs` hasta `max_job_recoveries=3`) repite OCR y LLM desde cero, y solo queda el uso del intento final; los runs fallidos no guardan tokens.
- **C4.** `gemini_input_price_per_1m` y `gemini_output_price_per_1m` valen `0.0` por defecto: con Gemini o Vertex el costo registrado es 0 si no se configuran.
- **C5.** No hay tope por documento: un PDF de 100 páginas puede abrir varias ventanas, más la reparación, sin límite de gasto.

Contrato propuesto:
- `usage.llm_calls` y los tokens suman **todas** las llamadas pagadas del documento, incluidas las descartadas y las de reintentos de job (acumuladas en `ProcessingJob`).
- `usage.price_source = "unconfigured"` cuando el precio del proveedor es 0 y no es `mock`; en producción eso debe fallar el arranque o al menos alertar.
- Nuevo ajuste `max_cost_per_document_usd`. Antes de cada llamada se proyecta el costo con `estimate_tokens`; si se pasaría del tope, se omite la reevaluación (`skipped_reason = budget_exceeded`, el documento queda en revisión) o, si ni la primera extracción cabe, el run falla con `COST_BUDGET_EXCEEDED` (permanente).
- Métricas a exponer: costo medio y p95 por documento, tokens por página y costo por documento auto-aprobado.

## 5. Reevaluación

Hoy solo se reevalúa cuando hay issues `schema` o `cl_rut`: una llamada de reparación que manda los errores al modelo y se acepta si deja **igual o menos** issues. La baja confianza no dispara reevaluación.

Propuesta:
- Disparadores: `schema`, `cl_rut` y `low_confidence` con confianza ≥ `reeval_confidence_floor` (p. ej. 0.40; por debajo se va directo a revisión humana).
- Nunca se reevalúan `mandatory_review`, `unexpected_field`, `low_ocr_confidence` ni las reglas de evidencia: la reevaluación no puede borrar esas señales.
- Como máximo `max_reevaluations = 1` por run, solo sobre `target_fields`, dentro del presupuesto de §4.
- Aceptación por campo, no por conteo: se reemplaza un campo solo si el nuevo valor no introduce reglas nuevas y su confianza sube. Hoy cambiar dos issues leves por dos graves se acepta.
- La reevaluación usa las mismas ventanas que la extracción. Hoy se trunca a `openai_max_input_chars`, así que en documentos largos no ve las páginas finales.
- Si el proveedor falla durante la reevaluación, se guarda el resultado de la primera pasada con `skipped_reason = provider_unavailable`, en vez de fallar el job y volver a pagar todo.

## 6. Puntos de fallo y su manejo

| # | Etapa | Condición | Hoy | Contrato propuesto |
|---|---|---|---|---|
| F1 | lectura | objeto ausente / storage caído | `STORAGE_OBJECT_MISSING` permanente / `STORAGE_UNAVAILABLE` reintentable | igual |
| F2 | texto | PDF cifrado, inválido, >100 páginas, DOCX inseguro | código estable, permanente | igual |
| F3 | OCR | Tesseract falla | `OCR_FAILED` permanente | igual |
| F4 | OCR | confianza media < 0.80 | todos los campos a revisión | igual |
| F5 | LLM | timeout, rate limit, 5xx | `LLM_UNAVAILABLE` reintentable; SDK 2 reintentos × job 3 reintentos (hasta 12 llamadas por ventana) | tope de llamadas por documento y presupuesto (§4); contar todos los intentos |
| F6 | LLM | error 4xx | `LLM_REQUEST_FAILED` permanente | igual |
| F7 | LLM | salida mal formada | 1 reintento; luego `LLM_SCHEMA_INVALID` y run fallido | igual, sumando los tokens del intento descartado (C1) |
| F8 | ventanas | un campo falta en todas las ventanas | confianza 0 → `low_confidence` | igual; documentado |
| F9 | validación | violación de esquema | `schema_violation_policy=review` por defecto; `reject` falla el run | igual; `reject` se informa como `decision=rejected` |
| F10 | reevaluación | proveedor cae a mitad | el job entero falla y se reintenta | conservar la primera pasada (§5) |
| F11 | reevaluación | documento largo | se trunca a 100k caracteres | usar ventanas (§5) |
| F12 | tiempo total | > 300 s | `PROCESSING_TIMEOUT` permanente | igual; `failure.stage` indica dónde se cortó |
| F13 | costo | sin tope | — | `COST_BUDGET_EXCEEDED` (§4) |

## 7. Rutas para la siguiente sesión

Con la regla del canal de un ticket o módulo por sesión, sugiero repartirlo en cinco tickets en este orden:

1. **Contabilidad de costo (C1 a C4)**: `backend/app/worker.py`, `backend/app/processing.py`, `backend/app/core.py`, `backend/tests/test_worker_usage.py` (nuevo).
2. **Presupuesto por documento (C5, F13)**: `backend/app/core.py`, `backend/app/processing.py`, `backend/app/worker.py`, `backend/tests/test_cost_budget.py` (nuevo).
3. **Reevaluación (§5, F10, F11)**: `backend/app/validation.py`, `backend/app/worker.py`, `backend/app/processing.py`, `backend/tests/test_reevaluation.py` (nuevo).
4. **Persistencia y API del contrato**: `backend/app/models.py`, `backend/alembic/versions/<nueva>_extraction_contract_v1.py`, `backend/app/routers/documents.py`, `docs/API.md`, `backend/tests/test_extraction_contract.py` (nuevo, valida contra `docs/contracts/extraction-output-v1.schema.json`).
5. **Métricas de aprobación (§3)**: `backend/app/evaluation/metrics.py`, `backend/app/evaluation/runner.py`, `docs/EVALUATION.md`.

## 8. Decisiones abiertas para Santiago

1. Definición exacta del 64.7 % de C.M.T. Salud: ¿por documento o por campo, y con qué denominador?
2. Valor de `max_cost_per_document_usd` y de la precisión mínima de aprobación automática.
3. Si `low_confidence` debe disparar reevaluación (más costo, posiblemente más aprobación automática) o ir siempre a revisión humana.
4. Rama base: `dev` no existe. ¿Se crea `dev` desde `main` o se trabaja contra `main` sin mergear?
