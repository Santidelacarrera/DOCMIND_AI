import logging
import ssl
import time
import uuid
from datetime import timedelta
from typing import Any

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import and_, func, or_, select

from app import alerts, automations, plans, rls, schema_keywords
from app import calibration as calibration_mod
from app.core import OFFLINE_LLM_PROVIDERS, settings
from app.db import SessionLocal, SystemSessionLocal
from app.extraction_merge import (
    _calibrated,
    _Computed,
    _repair_pages,
    _with_token_estimate,
    merge_repair,
)
from app.ingestion import formats
from app.job_persistence import (
    _commit_failure,
    _commit_success,
)
from app.job_state import (
    ACTIVE_STATUSES,
    GENERIC_FAILURE,
    MAX_RETRIES,
    _Claim,
    _claim,
    _failure_message,
    _read_object,
    _set_status,
    _StepLog,
)
from app.logging_config import configure_logging
from app.metrics import (
    DOCUMENTS_PROCESSED_TOTAL,
    JOBS_RECOVERED_TOTAL,
    PROCESSING_DURATION_SECONDS,
    WEBHOOK_DELIVERIES_TOTAL,
)
from app.models import (
    Document,
    JobStatus,
    ProcessingJob,
    Webhook,
    WebhookDelivery,
    utcnow,
)
from app.ocr import TesseractProvider, needs_ocr, pages_needing_ocr
from app.processing import (
    ProcessingError,
    add_usage,
    estimate_cost,
    extract_any_pages,
    extract_docx_pages,
    extract_pages_windowed,
    extract_pdf_pages,
    extraction_envelope,
    format_pages_for_extraction,
    llm,
    llm_model,
    price_configured,
    projected_cost,
)
from app.processing import extraction_chars as chars_to_send
from app.provenance import (
    Evidence,
    evidence_for,
    evidence_issues,
    locate,
    ocr_capped_confidence,
    ocr_word_issues,
)
from app.schema_resolution import resolve_schema_version
from app.telemetry import configure_worker_tracing
from app.validation import (
    NOT_REPAIRABLE,
    check_envelope,
    clamp_confidence,
    has_schema_violations,
    ocr_issues,
    validate_fields,
)
from app.webhooks import deliver as deliver_webhook_request

configure_logging()
configure_worker_tracing()
logger = logging.getLogger("docmind.worker")

celery_app = Celery(
    "docmind",
    broker=settings().effective_redis_url,
    backend=settings().effective_redis_url,
)

# TLS options only apply to rediss:// URLs; plain redis:// (local development) would
# otherwise fail the handshake.
_tls = (
    {
        "broker_use_ssl": {"ssl_cert_reqs": ssl.CERT_REQUIRED},
        "redis_backend_use_ssl": {"ssl_cert_reqs": ssl.CERT_REQUIRED},
    }
    if settings().effective_redis_url.startswith("rediss://")
    else {}
)

celery_app.conf.update(
    **_tls,
    task_serializer="json",
    accept_content=["json"],
    result_expires=3600,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # Redis re-delivers an unacked message after the visibility timeout; keep it well above the
    # hard time limit so a slow-but-alive task is never run twice by the broker itself.
    broker_transport_options={"visibility_timeout": max(3600, 2 * settings().processing_timeout_seconds)},
    task_time_limit=settings().processing_timeout_seconds,
    task_soft_time_limit=max(1, settings().processing_timeout_seconds - 15),
)

# `celery -A app.worker.celery_app beat` (the `scheduler` compose service) runs this.
celery_app.conf.beat_schedule = {
    "recover-stuck-jobs": {"task": "app.worker.recover_stuck_jobs", "schedule": 60.0},
    "purge-expired-data": {"task": "app.worker.purge_expired_data", "schedule": 3600.0},
    "process-vector-deletions": {"task": "app.worker.process_vector_deletions", "schedule": 60.0},
    "reconcile-storage": {"task": "app.worker.reconcile_storage", "schedule": 86400.0},
    "recover-stuck-agent-plans": {"task": "app.worker.recover_stuck_plans", "schedule": 60.0},
    # Alertas de vencimiento (M12): a date comes closer by itself, so date_due rules are re-checked.
    "evaluate-due-alerts": {"task": "app.worker.evaluate_due_alerts", "schedule": 3600.0},
}


# Retry delay for transient failures: base * 2**attempt seconds, capped at one minute.
RETRY_BACKOFF_SECONDS = 1.0


def _within_budget(usage: dict[str, Any], text_chars: int) -> bool:
    """Would one more extraction of ``text_chars`` keep this document within its cost cap?"""
    budget = settings().max_cost_per_document_usd
    if budget <= 0 or not price_configured():
        return True
    spent = estimate_cost(int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)) or 0.0
    return spent + projected_cost(text_chars) <= budget


def _scoped_ocr_issues(
    doc_issues: list[dict[str, Any]],
    fields: dict[str, Any],
    evidence: dict[str, Evidence],
    pages_text: list[str],
    ocr_page_numbers: set[int] | None,
) -> list[dict[str, Any]]:
    """Limit a low document-wide OCR confidence to the fields it can have affected.

    On a fully scanned document (``ocr_page_numbers`` is None) every value was read from the scan, so
    the issue keeps covering every field. On a mixed PDF, the issue lists in ``fields`` the values that
    may have come through the OCR: those found on a scanned page, those not located at all, and those
    found on an embedded-text page that a scanned page prints too (``locate`` cites the first page, so
    the model may have read the scanned one). With no such field left the issue stays, with
    ``"fields": []``, as the record of the bad scan; it then sends nothing to review."""
    if not doc_issues or ocr_page_numbers is None:
        return doc_issues
    scanned_only = [text if number in ocr_page_numbers else "" for number, text in enumerate(pages_text, start=1)]

    def clear_of_ocr(name: str) -> bool:
        found = evidence.get(name)
        if found is None or found.status not in ("exact", "normalized") or found.page is None:
            return False
        if found.page in ocr_page_numbers:
            return False
        return locate(fields[name], scanned_only).status not in ("exact", "normalized")

    scope = sorted(name for name in fields if not clear_of_ocr(name))
    note = " Only the fields read from scanned pages are affected."
    return [{**issue, "fields": scope, "message": issue["message"] + note} for issue in doc_issues]


def _compute(claim: _Claim, log: _StepLog) -> _Computed:
    """Phase 2 (no open transaction): the slow, failure-prone work."""
    log.start("text_extraction")
    content = _read_object(claim)
    fmt = formats.format_from_mime(claim.mime_type)
    ocr_used = False
    ocr_confidences: list[float | None] = []
    ocr_low_words: list[set[str]] = []
    ocr_page_numbers: set[int] | None = None  # only set for a mixed PDF: just these pages were OCR'd
    tables_detected = 0
    pending_ocr_images: list[Any] = []

    if fmt == "docx":
        pages_text = extract_docx_pages(content)
    elif fmt == "pdf":
        pages_text = extract_pdf_pages(content)
    else:
        extracted = extract_any_pages(content, claim.mime_type)
        pages_text = list(extracted.pages)
        tables_detected = int(extracted.tables_detected)
        pending_ocr_images = list(extracted.ocr_images)

    pages = len(pages_text)
    text = "\n".join(pages_text)[: settings().max_pdf_text_chars]
    log.finish()

    if pending_ocr_images:
        _set_status(claim.job_id, JobStatus.ocr_processing)
        log.start("ocr")
        try:
            ocr = TesseractProvider()
            ocr_pages = ocr.extract_images(pending_ocr_images)
            ocr_confidences = list(getattr(ocr, "last_confidences", []))
            ocr_low_words = list(getattr(ocr, "last_low_words", []))
        except (SoftTimeLimitExceeded, ProcessingError):
            raise
        except Exception:
            raise ProcessingError("OCR_FAILED") from None
        ocr_used = True
        pages_text = [ocr_pages[i] if i < len(ocr_pages) else "" for i in range(max(pages, len(ocr_pages)))]
        text = "\n".join(pages_text)[: settings().max_pdf_text_chars]
        log.finish()
    elif fmt == "pdf":
        mixed_pages = pages_needing_ocr(pages_text)
        if needs_ocr(text, pages):
            _set_status(claim.job_id, JobStatus.ocr_processing)
            log.start("ocr")
            try:
                ocr = TesseractProvider()
                ocr_pages = ocr.extract_pages(content)
                ocr_confidences = list(getattr(ocr, "last_confidences", []))
                ocr_low_words = list(getattr(ocr, "last_low_words", []))
            except (SoftTimeLimitExceeded, ProcessingError):
                raise
            except Exception:
                raise ProcessingError("OCR_FAILED") from None
            ocr_used = True
            pages_text = [ocr_pages[i] if i < len(ocr_pages) else "" for i in range(pages)]
            text = "\n".join(pages_text)[: settings().max_pdf_text_chars]
            log.finish()
        elif mixed_pages and len(mixed_pages) < pages:
            _set_status(claim.job_id, JobStatus.ocr_processing)
            log.start("ocr")
            try:
                ocr = TesseractProvider()
                ocr_pages = ocr.extract_pages(content, page_numbers=mixed_pages)
                part_conf = list(getattr(ocr, "last_confidences", []))
                part_low = list(getattr(ocr, "last_low_words", []))
            except (SoftTimeLimitExceeded, ProcessingError):
                raise
            except Exception:
                raise ProcessingError("OCR_FAILED") from None
            ocr_used = True
            ocr_page_numbers = set(mixed_pages)
            ocr_confidences = [None] * pages
            ocr_low_words = [set() for _ in range(pages)]
            for idx, page_no in enumerate(mixed_pages):
                if 1 <= page_no <= pages and idx < len(ocr_pages):
                    pages_text[page_no - 1] = ocr_pages[idx]
                    if idx < len(part_conf):
                        ocr_confidences[page_no - 1] = part_conf[idx]
                    if idx < len(part_low):
                        ocr_low_words[page_no - 1] = part_low[idx]
            text = "\n".join(pages_text)[: settings().max_pdf_text_chars]
            log.finish()

    if fmt == "pdf":
        pages_text = formats.strip_running_headers_footers(pages_text)
        tables_detected = formats.count_pdf_tables(pages_text)
        text = "\n".join(pages_text)[: settings().max_pdf_text_chars]

    _set_status(claim.job_id, JobStatus.extracting)
    with SessionLocal() as db:
        job = db.get(ProcessingJob, claim.job_id)
        assert job is not None
        document = db.get(Document, claim.document_id)
        assert document is not None
        schema_version = resolve_schema_version(db, job, document)
        json_schema = schema_version.json_schema if schema_version else None
        instructions = schema_version.prompt_instructions if schema_version else None
        schema_version_id = schema_version.id if schema_version else None
        # Earlier attempts of this job that failed after paying for LLM calls.
        spent_before = dict(job.spent_usage or {})

    log.start("llm_extraction")
    result: dict[str, Any] = {}
    problems: list[str] = ["no attempt made"]
    envelope = extraction_envelope(json_schema)
    # Every paid call is counted here, including answers that are rejected and re-asked and the
    # calls of earlier attempts of this job that failed on the way (spent_before).
    usage: dict[str, Any] = spent_before
    extraction_chars = len(format_pages_for_extraction(pages_text) or text)
    if not _within_budget(usage, extraction_chars):
        logger.warning("document over cost budget", extra={"job_id": str(claim.job_id)})
        raise ProcessingError(
            "COST_BUDGET_EXCEEDED", usage={"prompt_tokens": 0, "completion_tokens": 0, "llm_calls": 0, **usage}
        )
    for attempt in range(1 + max(0, settings().llm_invalid_output_retries)):
        if attempt and not _within_budget(usage, extraction_chars):
            # The previous answer was unusable and asking again would pass the cap: there is
            # nothing to send to review, so the job fails with the budget as its reason.
            logger.warning("llm re-ask skipped: cost budget", extra={"job_id": str(claim.job_id)})
            raise ProcessingError("COST_BUDGET_EXCEEDED", usage=_with_token_estimate(usage, text, result))
        try:
            result = extract_pages_windowed(llm(), pages_text, envelope, prompt_instructions=instructions)
        except ProcessingError as exc:
            # The provider failed part-way: keep what this job has paid so far on the error, so a
            # retry starts from it and a final failure records it.
            exc.usage = add_usage(dict(usage), exc.usage) if exc.usage else (dict(usage) or None)
            raise
        add_usage(usage, result.pop("usage", None) if isinstance(result, dict) else None)
        problems = check_envelope(result)
        if not problems:
            break
        logger.warning("llm answer rejected", extra={"job_id": str(claim.job_id), "problems": problems})
    if problems:
        raise ProcessingError("LLM_SCHEMA_INVALID", usage=_with_token_estimate(usage, text, result))
    log.finish()

    _set_status(claim.job_id, JobStatus.validating)
    log.start("validation")
    # A field's own x-normalize (app.schema_keywords) runs before validation and evidence lookup; the raw
    # answer stays in ``result`` and the fields it rewrote are recorded next to it.
    fields, normalized = schema_keywords.normalize_fields(json_schema, result["fields"])
    if normalized:
        result["normalized_fields"] = normalized
    # Calibrated when a usable map fitted for this provider and model is configured (app.calibration);
    # the review thresholds below then compare against observed accuracy, not the model's own number.
    calibration = calibration_mod.active(settings().llm_provider, llm_model())
    confidence_by_field: dict[str, float | None] = {
        str(name): _calibrated(calibration, clamp_confidence(value))
        for name, value in (result.get("confidence") or {}).items()
    }
    if calibration is not None:
        result["confidence_calibration"] = {"provider": calibration.provider, "model": calibration.model,
                                            "n": calibration.n}
    known = {name: score for name, score in confidence_by_field.items() if score is not None}
    issues = validate_fields(json_schema, fields, known)
    # A malformed schema or a value refused before validation is not something the model can fix: asking
    # again would only be paid for nothing.
    repairable = [i for i in issues if i["rule"] in ("schema", "cl_rut")
                  and i.get("message") not in NOT_REPAIRABLE]
    repair_pages = _repair_pages(repairable, fields, pages_text) if repairable else None
    # Project the repair on the windows it will really send, not on the whole document.
    repair_chars = chars_to_send(pages_text, repair_pages)
    if repairable and settings().llm_provider not in OFFLINE_LLM_PROVIDERS and not _within_budget(usage, repair_chars):
        logger.warning("llm repair skipped: cost budget", extra={"job_id": str(claim.job_id)})
    elif repairable and settings().llm_provider not in OFFLINE_LLM_PROVIDERS:
        error_summary = "; ".join(f"{i.get('field') or 'object'}: {i['message']}" for i in repairable[:6])
        repair_note = (
            f"{instructions}\n\n" if instructions else ""
        ) + f"Previous extraction failed validation ({error_summary}). Fix only those issues from the document text; use null if absent."
        try:
            # Same windows as the first pass, so a long document's later pages are seen too.
            # Only the windows holding the values to fix, when they can be located: the rest of a
            # long document was already read and would be paid for again for nothing.
            repaired = extract_pages_windowed(
                llm(), pages_text, envelope, prompt_instructions=repair_note,
                only_pages=repair_pages,
            )
        except ProcessingError as exc:
            # The first pass is already paid for and usable: keep it for human review instead of
            # failing the job and paying for the whole document again on retry.
            logger.warning("llm repair failed; keeping the first pass", extra={"job_id": str(claim.job_id), "code": exc.code})
            if exc.usage:
                add_usage(usage, exc.usage)  # windows answered before the failure were paid for
            repaired = None
        if isinstance(repaired, dict):
            # The re-ask is paid whether or not its answer is usable.
            add_usage(usage, repaired.pop("usage", None))
        if isinstance(repaired, dict) and not check_envelope(repaired):
            r_conf: dict[str, float | None] = {
                str(name): _calibrated(calibration, clamp_confidence(value))
                for name, value in (repaired.get("confidence") or {}).items()
            }
            repaired_fields, repair_normalized = schema_keywords.normalize_fields(json_schema, repaired["fields"])
            fields, confidence_by_field, issues, accepted = merge_repair(
                json_schema, fields, confidence_by_field, issues, repaired_fields, r_conf
            )
            for name in accepted:  # the record follows the value that was kept
                record = result.setdefault("normalized_fields", {})
                if name in repair_normalized:
                    record[name] = repair_normalized[name]
                else:
                    record.pop(name, None)
            if not result.get("normalized_fields"):
                result.pop("normalized_fields", None)
            logger.info("llm repair merged", extra={"job_id": str(claim.job_id), "accepted_fields": accepted})
    # Evidence: only text the pipeline really extracted can support a value (never generated).
    evidence = evidence_for(fields, pages_text)
    if ocr_used and ocr_confidences:
        issues.extend(_scoped_ocr_issues(ocr_issues(ocr_confidences), fields, evidence, pages_text, ocr_page_numbers))
    issues.extend(evidence_issues(evidence))
    if ocr_used and ocr_low_words:
        issues.extend(ocr_word_issues(evidence, ocr_low_words))
    if ocr_used and ocr_confidences:
        confidence_by_field, capped_issues = ocr_capped_confidence(
            evidence, confidence_by_field, ocr_confidences, settings().confidence_review_threshold
        )
        issues.extend(capped_issues)
    usage = _with_token_estimate(usage, text, result)
    if settings().schema_violation_policy == "reject" and has_schema_violations(issues):
        raise ProcessingError("LLM_SCHEMA_INVALID", usage=usage)
    log.finish()
    logger.info("llm usage", extra={"job_id": str(claim.job_id), "llm_calls": usage.get("llm_calls")})
    return _Computed(
        pages_text, ocr_used, ocr_confidences, result, fields, confidence_by_field, issues,
        schema_version_id, usage, evidence, tables_detected=tables_detected, format_name=fmt,
        ocr_page_numbers=ocr_page_numbers,
    )


def _enqueue_index(organization_id: uuid.UUID, document_id: uuid.UUID) -> None:
    from app import vector_index

    if not vector_index.enabled():
        return
    try:
        index_document.delay(str(organization_id), str(document_id))
    except Exception:
        logger.warning("could not enqueue vector indexing", extra={"document_id": str(document_id)})


def _notify(status: str, organization_id: uuid.UUID, document_id: uuid.UUID, started_at: float) -> None:
    """Metrics + webhook dispatch; runs after commit and must never raise."""
    if status == "completed":
        _enqueue_index(organization_id, document_id)
    PROCESSING_DURATION_SECONDS.observe(time.perf_counter() - started_at)
    DOCUMENTS_PROCESSED_TOTAL.labels(status).inc()
    event = "document.completed" if status == "completed" else "document.failed"
    try:
        dispatch_webhooks.delay(str(organization_id), event, {"document_id": str(document_id)})
    except Exception:
        logger.warning("could not enqueue webhook dispatch", extra={"event": event})


@celery_app.task(bind=True)
def process_document(self, job_id: str) -> None:
    """Idempotent pipeline: claim -> compute -> commit, with durable state at each edge.

    Safe to deliver more than once: a finished job is ignored, a job still being worked
    on by a live worker is skipped, and the ``extraction_runs.job_id`` unique constraint
    is the last line of defence against duplicated results.
    """
    started_at = time.perf_counter()
    # Every transaction of this job, the claim included, is scoped to its organization (app.rls);
    # a worker process running jobs of several organizations in turn never carries one job's
    # context into the next. The organization is read through a SECURITY DEFINER lookup, since
    # under RLS the job row is invisible until its organization is the context.
    org_context = rls.CURRENT_ORG.set(_job_organization(job_id))
    try:
        claim = _claim(job_id)
        if claim is None:
            return
        rls.CURRENT_ORG.set(str(claim.organization_id))
        _run_claimed(self, job_id, claim, started_at)
    finally:
        rls.CURRENT_ORG.reset(org_context)


def _job_organization(job_id: str) -> str | None:
    try:
        job_uuid = uuid.UUID(job_id)
    except ValueError:
        return None
    with SessionLocal() as db:
        return rls.organization_of(db, "docmind_job_org", job_uuid)


def _run_claimed(self: Any, job_id: str, claim: "_Claim", started_at: float) -> None:
    log = _StepLog()
    error: ProcessingError | None = None
    try:
        computed = _compute(claim, log)
        if _commit_success(claim, computed, log):
            _notify("completed", claim.organization_id, claim.document_id, started_at)
        return
    except ProcessingError as exc:
        error = exc
    except SoftTimeLimitExceeded:
        error = ProcessingError("PROCESSING_TIMEOUT")
    except Exception:
        # Raw provider/filesystem errors can carry sensitive context: the log keeps the
        # frames and exception classes only (app.logging_config), and only a stable code is persisted.
        logger.exception("unexpected processing failure", extra={"job_id": job_id})
        error = ProcessingError(GENERIC_FAILURE[0])
    outcome = _commit_failure(claim, error, log)
    if outcome == "retry":
        raise self.retry(
            exc=error,
            countdown=min(RETRY_BACKOFF_SECONDS * 2 ** (self.request.retries + 1), 60),
            max_retries=MAX_RETRIES + 1,
        )
    if outcome == "failed":
        _notify("failed", claim.organization_id, claim.document_id, started_at)


@celery_app.task
def recover_stuck_jobs() -> int:
    """Re-enqueue or fail jobs that stopped making progress. Run at least once a minute.

    Two kinds of stuck work are handled, both detected purely from persisted state so
    it works after any restart of workers, broker or API:

    * in-flight jobs (PROCESSING/OCR/EXTRACTING/VALIDATING) claimed longer ago than
      ``stuck_job_seconds`` -- the worker died;
    * QUEUED jobs not (re-)enqueued for ``queued_stuck_seconds`` -- the broker message
      was lost.

    Each is re-enqueued up to ``max_job_recoveries`` times, then failed with
    ``PROCESSING_TIMEOUT`` so an operator or user can reprocess it. Re-enqueueing is safe
    because ``process_document`` is idempotent.
    """
    now = utcnow()
    in_flight_cutoff = now - timedelta(seconds=settings().stuck_job_seconds)
    queued_cutoff = now - timedelta(seconds=settings().queued_stuck_seconds)
    requeue: list[str] = []
    failed: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] = []

    with SystemSessionLocal.begin() as db:  # every organization's jobs (docmind_system under RLS)
        jobs = db.scalars(
            select(ProcessingJob)
            .where(
                or_(
                    and_(
                        ProcessingJob.status.in_(ACTIVE_STATUSES),
                        func.coalesce(ProcessingJob.started_at, ProcessingJob.created_at) < in_flight_cutoff,
                    ),
                    and_(
                        ProcessingJob.status == JobStatus.queued,
                        func.coalesce(ProcessingJob.enqueued_at, ProcessingJob.created_at) < queued_cutoff,
                    ),
                )
            )
            .with_for_update(skip_locked=True)
        ).all()
        for job in jobs:
            if job.retry_count >= settings().max_job_recoveries:
                job.status = JobStatus.failed
                job.failure_code = "PROCESSING_TIMEOUT"
                job.failure_message = _failure_message("PROCESSING_TIMEOUT")
                job.completed_at = now
                failed.append((job.organization_id, job.document_id, job.id))
            else:
                job.status = JobStatus.queued
                job.retry_count += 1
                job.enqueued_at = now
                job.started_at = None
                job.failure_code = "PROCESSING_RETRY"
                job.failure_message = _failure_message("PROCESSING_RETRY")
                requeue.append(str(job.id))

    for job_id in requeue:
        try:
            process_document.delay(job_id)
        except Exception:
            logger.warning("could not re-enqueue recovered job", extra={"job_id": job_id})
    for organization_id, document_id, job_uuid in failed:
        _notify("failed", organization_id, document_id, time.perf_counter())
        alerts.after_failure(organization_id, document_id, job_uuid)
        automations.emit(automations.DOCUMENT_FAILED, organization_id, document_id, job_uuid)
    JOBS_RECOVERED_TOTAL.labels("requeued").inc(len(requeue))
    JOBS_RECOVERED_TOTAL.labels("failed").inc(len(failed))
    return len(requeue) + len(failed)


@celery_app.task
def process_vector_deletions() -> dict[str, int]:
    """Remove vectors of deleted documents (outbox written by app.vector_index.queue_deletion)."""
    from app import vector_index

    return vector_index.process_deletions()


@celery_app.task(
    bind=True, max_retries=4, default_retry_delay=30, autoretry_for=(Exception,),
    dont_autoretry_for=(ValueError,),
)
def index_document(self, organization_id: str, document_id: str) -> str:
    """Write the masked, tenant-bound chunks of a processed document to the vector store."""
    from app import vector_index

    return vector_index.index_document(organization_id, document_id)


@celery_app.task
def purge_expired_data() -> dict[str, int]:
    """Apply the retention policy (see docs/DATA_RETENTION.md)."""
    from app.retention import purge_expired

    return purge_expired()


@celery_app.task
def evaluate_due_alerts() -> dict[str, int]:
    """Re-check the date_due alert rules of every organization (app.alerts, M12)."""
    return alerts.run_due_everywhere()


@celery_app.task
def reconcile_storage() -> dict[str, object]:
    """Report (and, only if enabled, remove) stored objects without a database row."""
    from app.reconcile import reconcile

    return reconcile()


@celery_app.task(
    bind=True, max_retries=4, default_retry_delay=30, autoretry_for=(ConnectionError,)
)
def dispatch_webhooks(self, organization_id: str, event: str, payload: dict[str, object]) -> int:
    """Fan the event out to every active webhook in the organization subscribed
    to it. Each delivery attempt is logged to WebhookDelivery for operator
    visibility; failures do not raise (a tenant's broken endpoint must never
    poison the queue or affect other tenants)."""
    org_context = rls.CURRENT_ORG.set(organization_id)
    try:
        return _dispatch_webhooks(organization_id, event, payload, self.request.retries + 1)
    finally:
        rls.CURRENT_ORG.reset(org_context)


@celery_app.task(
    bind=True, max_retries=4, default_retry_delay=30, autoretry_for=(ConnectionError,)
)
def dispatch_automation_webhook(
    self, organization_id: str, webhook_id: str, event: str, payload: dict[str, object]
) -> int:
    """Deliver one automation's event (M18) to one webhook the organization registered, through the
    same signed, SSRF-checked delivery and the same delivery log as :func:`dispatch_webhooks`. The
    webhook must still be active, belong to the organization and cover the document's project."""
    org_context = rls.CURRENT_ORG.set(organization_id)
    try:
        return _dispatch_webhooks(
            organization_id, event, payload, self.request.retries + 1, only_webhook=webhook_id
        )
    finally:
        rls.CURRENT_ORG.reset(org_context)


def _dispatch_webhooks(
    organization_id: str, event: str, payload: dict[str, object], attempt: int, *,
    only_webhook: str | None = None,
) -> int:
    """``only_webhook``: deliver to that one webhook (an automation named it), whatever events it
    subscribed to; it is still filtered by organization, active flag and project scope. Nothing is sent while
    the organization's plan does not include webhooks: they stay registered and deliver again when it does,
    without replaying what happened meanwhile."""
    delivered = 0
    with SessionLocal.begin() as db:
        rls.set_context(db, organization_id)
        if not plans.has_feature(db, uuid.UUID(organization_id), "webhooks"):
            return 0
        doc_project_id: str | None = str(payload["project_id"]) if payload.get("project_id") else None
        if doc_project_id is None and payload.get("document_id"):
            try:
                doc_uuid = uuid.UUID(str(payload["document_id"]))
                found_pid = db.scalar(
                    select(Document.project_id).where(
                        Document.id == doc_uuid,
                        Document.organization_id == uuid.UUID(organization_id),
                    )
                )
                if found_pid is not None:
                    doc_project_id = str(found_pid)
            except ValueError:
                doc_project_id = None
        query = select(Webhook).where(
            Webhook.organization_id == uuid.UUID(organization_id), Webhook.active.is_(True)
        )
        if only_webhook is not None:
            try:
                query = query.where(Webhook.id == uuid.UUID(only_webhook))
            except ValueError:
                return 0
        webhooks = db.scalars(query).all()
        for webhook in webhooks:
            if only_webhook is None and event not in (webhook.events or []):
                continue
            if webhook.project_ids is not None and (
                not doc_project_id or doc_project_id not in webhook.project_ids
            ):
                continue
            success, status_code, error = deliver_webhook_request(webhook.id, webhook.url, event, payload)
            WEBHOOK_DELIVERIES_TOTAL.labels(str(success)).inc()
            db.add(
                WebhookDelivery(
                    webhook_id=webhook.id,
                    event=event,
                    status_code=status_code,
                    success=success,
                    error=error,
                    attempt=attempt,
                )
            )
            webhook.last_delivery_at = utcnow()
            webhook.last_delivery_status = status_code
            if success:
                delivered += 1
            else:
                logger.warning(
                    "webhook delivery failed",
                    extra={"webhook_id": str(webhook.id), "event": event, "error": error},
                )
    return delivered



@celery_app.task
def run_agent_plan(organization_id: str, plan_id: str) -> str:
    """Run the remaining steps of a queued agent plan (M8, app.agent.plan_runner).

    Idempotent: a plan that is not QUEUED is skipped, and each step commits its result together
    with its status, so a re-delivered or recovered task resumes after the last finished step.
    """
    from app.agent import plan_runner

    org_context = rls.CURRENT_ORG.set(organization_id)
    try:
        return plan_runner.run_queued(organization_id, plan_id)
    finally:
        rls.CURRENT_ORG.reset(org_context)


@celery_app.task
def recover_stuck_plans() -> int:
    """Re-enqueue agent plans whose worker died or whose broker message was lost."""
    from app.agent import plan_runner

    return plan_runner.recover_stuck()
