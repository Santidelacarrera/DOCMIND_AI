import logging
import ssl
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, cast

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import CursorResult, and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from app import calibration as calibration_mod
from app import intelligence, rls
from app.core import settings
from app.db import SessionLocal, SystemSessionLocal
from app.ingestion import formats
from app.logging_config import configure_logging
from app.metrics import (
    DOCUMENTS_PROCESSED_TOTAL,
    EXTRACTION_REQUIRES_REVIEW_TOTAL,
    JOBS_RECOVERED_TOTAL,
    LLM_ESTIMATED_COST_TOTAL,
    PROCESSING_DURATION_SECONDS,
    WEBHOOK_DELIVERIES_TOTAL,
)
from app.models import (
    Document,
    DocumentPage,
    ExtractionField,
    ExtractionRun,
    ExtractionSchema,
    ExtractionSchemaVersion,
    JobStatus,
    ProcessingJob,
    ProcessingStep,
    RunStatus,
    UsageRecord,
    Webhook,
    WebhookDelivery,
    as_aware_utc,
    utcnow,
)
from app.ocr import TesseractProvider, needs_ocr, pages_needing_ocr
from app.processing import (
    ProcessingError,
    add_usage,
    estimate_cost,
    estimate_tokens,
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
from app.storage import StorageAccessError, owned_key, storage
from app.telemetry import configure_worker_tracing
from app.validation import (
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
}


MAX_RETRIES = 3
# Retry delay for transient failures: base * 2**attempt seconds, capped at one minute.
RETRY_BACKOFF_SECONDS = 1.0


def active_schema_version(
    db: Session, organization_id: uuid.UUID, project_id: uuid.UUID
) -> ExtractionSchemaVersion | None:
    """Latest version of the newest active schema for the project, else the org-wide one.

    Every lookup is scoped to the job's organization, so a tenant can never receive
    another tenant's schema.
    """
    schema = db.scalar(
        select(ExtractionSchema)
        .where(
            ExtractionSchema.organization_id == organization_id,
            ExtractionSchema.active.is_(True),
            or_(ExtractionSchema.project_id == project_id, ExtractionSchema.project_id.is_(None)),
        )
        # Project-specific schemas win over organization-wide ones.
        .order_by(ExtractionSchema.project_id.is_(None), ExtractionSchema.created_at.desc())
    )
    if schema is None:
        return None
    return db.scalar(
        select(ExtractionSchemaVersion)
        .where(ExtractionSchemaVersion.schema_id == schema.id)
        .order_by(ExtractionSchemaVersion.version.desc())
    )


def resolve_schema_version(db: Session, job: ProcessingJob, document: Document) -> ExtractionSchemaVersion | None:
    """The version pinned at upload/reprocess time wins; otherwise fall back to
    whatever schema is active for the project/organization right now."""
    if job.requested_schema_version_id is not None:
        version = db.scalar(
            select(ExtractionSchemaVersion)
            .join(ExtractionSchema)
            .where(
                ExtractionSchemaVersion.id == job.requested_schema_version_id,
                ExtractionSchema.organization_id == job.organization_id,
            )
        )
        if version is not None:
            return version
    return active_schema_version(db, job.organization_id, document.project_id)


ACTIVE_STATUSES = (
    JobStatus.processing,
    JobStatus.ocr_processing,
    JobStatus.extracting,
    JobStatus.validating,
)
TERMINAL_STATUSES = (JobStatus.completed, JobStatus.failed, JobStatus.cancelled)

FAILURE_MESSAGES = {
    "PROCESSING_RETRY": "Processing temporarily unavailable; it will be retried automatically.",
    "PROCESSING_TIMEOUT": "Processing exceeded the configured time limit.",
    "DOCUMENT_INVALID": "The PDF could not be read.",
    "PDF_ENCRYPTED": "Encrypted PDFs are not supported.",
    "PDF_PAGE_LIMIT_EXCEEDED": "The PDF has more pages than the allowed maximum.",
    "STORAGE_OBJECT_MISSING": "The stored file is missing.",
    "STORAGE_UNAVAILABLE": "File storage is temporarily unavailable.",
    "OCR_FAILED": "Text recognition (OCR) failed.",
    "LLM_UNAVAILABLE": "The extraction service is temporarily unavailable.",
    "LLM_REQUEST_FAILED": "The extraction service rejected the request.",
    "LLM_SCHEMA_INVALID": "The extraction answer did not match the required structure and was rejected.",
    "COST_BUDGET_EXCEEDED": "The document would cost more to process than the configured per-document limit.",
    "DOCUMENT_DELETED": "The document was deleted before processing finished.",
    "DOCUMENT_NOT_FOUND": "The document record is missing.",
}
GENERIC_FAILURE = ("PROCESSING_FAILED", "Processing failed. Check operational logs.")


def _failure_message(code: str) -> str:
    return FAILURE_MESSAGES.get(code, GENERIC_FAILURE[1])


@dataclass
class _StepLog:
    """In-memory trace of pipeline steps, persisted together with the job outcome."""

    steps: list[dict[str, Any]] = field(default_factory=list)
    current: str | None = None

    def start(self, name: str) -> None:
        self.current = name
        self.steps.append({"name": name, "status": "STARTED", "started_at": utcnow()})

    def finish(self, error: str | None = None) -> None:
        for step in reversed(self.steps):
            if step["name"] == self.current and step["status"] == "STARTED":
                step["status"] = "FAILED" if error else "COMPLETED"
                step["error"] = error
                step["completed_at"] = utcnow()
                break
        self.current = None


def _persist_steps(db: Session, job_id: uuid.UUID, log: _StepLog, failure: str | None) -> None:
    for step in log.steps:
        if step["status"] == "STARTED":  # interrupted mid-step
            step["status"], step["error"], step["completed_at"] = "FAILED", failure, utcnow()
        db.add(
            ProcessingStep(
                job_id=job_id,
                name=step["name"],
                status=step["status"],
                started_at=step["started_at"],
                completed_at=step.get("completed_at"),
                error=step.get("error"),
            )
        )


@dataclass
class _Claim:
    job_id: uuid.UUID
    organization_id: uuid.UUID
    document_id: uuid.UUID
    storage_key: str
    mime_type: str
    # Ownership token: the ``started_at`` this worker wrote when it claimed the job.
    # Every later write is fenced on it, so a worker that was taken over (or recovered)
    # can never overwrite the state of whoever owns the job now.
    started_at: datetime


def _claim(job_id: str) -> _Claim | None:
    """Phase 1 (own short transaction): atomically take ownership and commit RUNNING state.

    The claim is a single compare-and-set ``UPDATE ... WHERE`` so exactly one of any
    number of concurrent deliveries wins, on every database (``SELECT ... FOR UPDATE`` is a
    no-op on SQLite). A job is claimable when it is QUEUED, or in-flight but abandoned: a
    worker is hard-killed at ``processing_timeout_seconds``, so anything claimed longer ago
    than that belongs to a dead worker. Committing immediately makes the state observable to
    the API, the recovery task and operators.
    """
    try:
        job_uuid = uuid.UUID(job_id)
    except ValueError:
        return None
    now = utcnow()
    abandoned = now - timedelta(seconds=settings().processing_timeout_seconds)
    with SessionLocal.begin() as db:
        claimed = cast(CursorResult[Any], db.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.id == job_uuid,
                or_(
                    ProcessingJob.status.in_((JobStatus.queued, JobStatus.uploaded)),
                    and_(
                        ProcessingJob.status.in_(ACTIVE_STATUSES),
                        or_(ProcessingJob.started_at.is_(None), ProcessingJob.started_at < abandoned),
                    ),
                ),
            )
            .values(status=JobStatus.processing, started_at=now, failure_code=None, failure_message=None)
        )).rowcount
        if claimed != 1:
            # Unknown, already finished, or being worked on by a live worker: nothing to do.
            return None
        job = db.get(ProcessingJob, job_uuid)
        assert job is not None
        document = db.get(Document, job.document_id)
        if document is None or document.deleted_at is not None:
            job.status = JobStatus.cancelled if document else JobStatus.failed
            job.failure_code = "DOCUMENT_DELETED" if document else "DOCUMENT_NOT_FOUND"
            job.failure_message = _failure_message(job.failure_code)
            job.completed_at = now
            return None
        return _Claim(job.id, job.organization_id, document.id, document.storage_key, document.mime_type, now)


def _owns(job: ProcessingJob | None, claim: _Claim) -> bool:
    return (
        job is not None
        and job.status in ACTIVE_STATUSES
        and job.started_at is not None
        and as_aware_utc(job.started_at) == as_aware_utc(claim.started_at)
    )


def _set_status(job_id: uuid.UUID, status: JobStatus) -> None:
    with SessionLocal.begin() as db:
        job = db.get(ProcessingJob, job_id)
        if job is not None and job.status in ACTIVE_STATUSES:
            job.status = status


def _read_object(claim: _Claim) -> bytes:
    """Fetch the stored PDF, classifying storage errors as permanent or transient."""
    try:
        return storage.get(owned_key(claim.organization_id, claim.storage_key))
    except StorageAccessError:
        raise ProcessingError("STORAGE_OBJECT_MISSING") from None
    except FileNotFoundError:
        raise ProcessingError("STORAGE_OBJECT_MISSING") from None
    except OSError:
        raise ProcessingError("STORAGE_UNAVAILABLE", retryable=True) from None
    except Exception as exc:
        # boto3 raises its own hierarchy (not OSError): a missing key is permanent,
        # everything else (throttling, 5xx, connection) is worth retrying.
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "") if hasattr(exc, "response") else ""
        if code in {"NoSuchKey", "404", "NotFound"}:
            raise ProcessingError("STORAGE_OBJECT_MISSING") from None
        if type(exc).__module__.startswith(("botocore", "boto3")):
            raise ProcessingError("STORAGE_UNAVAILABLE", retryable=True) from None
        raise


@dataclass
class _Computed:
    pages_text: list[str]
    ocr_used: bool
    ocr_confidences: list[float | None]
    result: dict[str, Any]
    fields: dict[str, Any]
    confidence_by_field: dict[str, float | None]
    issues: list[dict[str, Any]]
    schema_version_id: uuid.UUID | None
    usage: dict[str, Any]
    evidence: dict[str, Evidence]
    tables_detected: int = 0
    format_name: str = "pdf"
    # 1-based pages whose text came from OCR; ``None`` = every page when ``ocr_used`` (full OCR).
    ocr_page_numbers: set[int] | None = None


REPAIRABLE_RULES = ("schema", "cl_rut")


def _calibrated(calibration: "calibration_mod.Calibration | None", value: float | None) -> float | None:
    return calibration.apply(value) if calibration is not None else value


def merge_repair(
    json_schema: dict[str, Any] | None,
    fields: dict[str, Any],
    confidence: dict[str, float | None],
    issues: list[dict[str, Any]],
    repaired_fields: dict[str, Any],
    repaired_confidence: dict[str, float | None],
) -> tuple[dict[str, Any], dict[str, float | None], list[dict[str, Any]], list[str]]:
    """Take a repaired value field by field, only where it removes a repairable issue and adds none.

    Comparing whole answers by their number of issues let two serious problems replace two minor
    ones, and let a repair answer quietly drop or change fields that were already fine.
    """

    def known(conf: dict[str, float | None]) -> dict[str, float]:
        return {name: score for name, score in conf.items() if score is not None}

    def repairable(found: list[dict[str, Any]]) -> int:
        return sum(1 for issue in found if issue["rule"] in REPAIRABLE_RULES)

    def keys(found: list[dict[str, Any]]) -> set[tuple[Any, str]]:
        return {(issue.get("field"), issue["rule"]) for issue in found}

    accepted: list[str] = []
    for name, value in repaired_fields.items():
        if name in fields and fields[name] == value:
            continue
        trial_fields = {**fields, name: value}
        trial_conf = {**confidence, name: repaired_confidence.get(name)}
        trial_issues = validate_fields(json_schema, trial_fields, known(trial_conf))
        if repairable(trial_issues) < repairable(issues) and not keys(trial_issues) - keys(issues):
            fields, confidence, issues = trial_fields, trial_conf, trial_issues
            accepted.append(name)
    return fields, confidence, issues, accepted


def _repair_pages(issues: list[dict[str, Any]], fields: dict[str, Any], pages_text: list[str]) -> set[int] | None:
    """Pages that hold the values a repair has to fix, or None to re-read the whole document.

    A field that is missing, empty or not found in the text (or an issue about the whole object)
    may be anywhere, so it needs every window.
    """
    pages: set[int] = set()
    for issue in issues:
        name = issue.get("field")
        if not isinstance(name, str) or name not in fields:
            return None
        page = locate(fields[name], pages_text).page
        if page is None:
            return None
        pages.add(page)
    return pages or None


def _within_budget(usage: dict[str, Any], text_chars: int) -> bool:
    """Would one more extraction of ``text_chars`` keep this document within its cost cap?"""
    budget = settings().max_cost_per_document_usd
    if budget <= 0 or not price_configured():
        return True
    spent = estimate_cost(int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)) or 0.0
    return spent + projected_cost(text_chars) <= budget


def _with_token_estimate(usage: dict[str, Any], text: str, result: Any) -> dict[str, Any]:
    """Usage as reported, or a character-based estimate when the provider reported none."""
    if "prompt_tokens" in usage:
        return usage
    return {
        "prompt_tokens": estimate_tokens(text),
        "completion_tokens": estimate_tokens(str(result)),
        "estimated": True,
        "llm_calls": int(usage.get("llm_calls") or 0),
    }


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
        except SoftTimeLimitExceeded:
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
            except SoftTimeLimitExceeded:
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
            except SoftTimeLimitExceeded:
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
    fields = result["fields"]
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
    repairable = [i for i in issues if i["rule"] in ("schema", "cl_rut")]
    repair_pages = _repair_pages(repairable, fields, pages_text) if repairable else None
    # Project the repair on the windows it will really send, not on the whole document.
    repair_chars = chars_to_send(pages_text, repair_pages)
    if repairable and settings().llm_provider != "mock" and not _within_budget(usage, repair_chars):
        logger.warning("llm repair skipped: cost budget", extra={"job_id": str(claim.job_id)})
    elif repairable and settings().llm_provider != "mock":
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
            fields, confidence_by_field, issues, accepted = merge_repair(
                json_schema, fields, confidence_by_field, issues, repaired["fields"], r_conf
            )
            logger.info("llm repair merged", extra={"job_id": str(claim.job_id), "accepted_fields": accepted})
    if ocr_used and ocr_confidences:
        issues.extend(ocr_issues(ocr_confidences))
    # Evidence: only text the pipeline really extracted can support a value (never generated).
    evidence = evidence_for(fields, pages_text)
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


def _commit_success(claim: _Claim, computed: _Computed, log: _StepLog) -> bool:
    """Phase 3 (one atomic transaction): persist results and the COMPLETED state."""
    with SessionLocal.begin() as db:
        # Fence: only the current owner may finish the job. Doing it as one conditional
        # UPDATE (not read-then-write) keeps this safe without row locks.
        finished = cast(CursorResult[Any], db.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.id == claim.job_id,
                ProcessingJob.status.in_(ACTIVE_STATUSES),
                ProcessingJob.started_at == claim.started_at,
            )
            .values(status=JobStatus.completed, completed_at=utcnow(), failure_code=None, failure_message=None)
        )).rowcount
        if finished != 1:
            return False  # recovered, taken over or already finished: drop our result
        job = db.get(ProcessingJob, claim.job_id)
        assert job is not None
        document = db.get(Document, claim.document_id)
        if document is None or document.deleted_at is not None:
            # Never create derived data for a document the user already deleted.
            job.status = JobStatus.cancelled
            job.failure_code = "DOCUMENT_DELETED"
            job.failure_message = _failure_message("DOCUMENT_DELETED")
            job.completed_at = utcnow()
            return False
        # What earlier failed attempts paid is now part of this run's tokens and cost (the attempt
        # started from it): the job owes nothing more, and a later reprocess must not count it again.
        job.spent_usage = None
        pages = len(computed.pages_text)
        document.page_count = pages
        document.tables_detected = computed.tables_detected
        auto_category, auto_tags = intelligence.classify_document(
            document.filename,
            computed.pages_text,
            format_name=computed.format_name,
            ocr_used=computed.ocr_used,
            tables_detected=computed.tables_detected,
        )
        if not document.category:
            document.category = auto_category
        existing_tags = list(document.tags or [])
        document.tags = sorted(set(existing_tags) | set(auto_tags))[:16]
        db.execute(delete(DocumentPage).where(DocumentPage.document_id == document.id))
        for number, page_text in enumerate(computed.pages_text, start=1):
            db.add(
                DocumentPage(
                    document_id=document.id,
                    page_number=number,
                    text=page_text,
                    ocr_used=computed.ocr_used
                    and (computed.ocr_page_numbers is None or number in computed.ocr_page_numbers),
                    ocr_confidence=(
                        computed.ocr_confidences[number - 1]
                        if number - 1 < len(computed.ocr_confidences)
                        else None
                    ),
                )
            )
        provider = settings().llm_provider
        prompt_tokens = computed.usage.get("prompt_tokens")
        completion_tokens = computed.usage.get("completion_tokens")
        run = ExtractionRun(
            job_id=job.id,
            organization_id=job.organization_id,
            document_id=document.id,
            provider=provider,
            model=llm_model(),
            result=computed.result,
            schema_version_id=computed.schema_version_id,
            status=RunStatus.completed,
            validation_issues=computed.issues,
            requires_review=bool(computed.issues),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            estimated_cost=(
                estimate_cost(prompt_tokens, completion_tokens)
                if provider in ("openai", "gemini", "vertex")
                else 0.0
            ),
        )
        db.add(run)
        db.flush()
        if run.estimated_cost:
            LLM_ESTIMATED_COST_TOTAL.labels(provider).inc(run.estimated_cost)
        if computed.issues:
            EXTRACTION_REQUIRES_REVIEW_TOTAL.inc()
            logger.info(
                "extraction requires review",
                extra={"document_id": str(document.id), "run_id": str(run.id), "issue_count": len(computed.issues)},
            )
        for name, value in computed.fields.items():
            found = computed.evidence.get(name) or Evidence("not_applicable")
            db.add(
                ExtractionField(
                    extraction_run_id=run.id,
                    name=name,
                    original_value=value,
                    value=value,
                    confidence=computed.confidence_by_field.get(name),
                    evidence_status=found.status,
                    page_number=found.page,
                    source_text=found.snippet,
                )
            )
        db.add(UsageRecord(organization_id=job.organization_id, metric="documents_processed", quantity=1, document_id=document.id))
        db.add(UsageRecord(organization_id=job.organization_id, metric="pages_processed", quantity=pages, document_id=document.id))
        total_tokens = int(prompt_tokens or 0) + int(completion_tokens or 0)
        if total_tokens > 0 and provider in ("openai", "gemini", "vertex"):
            db.add(UsageRecord(organization_id=job.organization_id, metric="ai_tokens_used", quantity=total_tokens, document_id=document.id))
        if run.estimated_cost and run.estimated_cost > 0:
            db.add(UsageRecord(
                organization_id=job.organization_id,
                metric="ai_cost_microusd",
                quantity=max(1, round(run.estimated_cost * 1_000_000)),
                document_id=document.id,
            ))
        # Same transaction: the outbox row exists if and only if the new content is committed.
        _persist_steps(db, job.id, log, None)
        return True


def _commit_failure(claim: _Claim, error: ProcessingError, log: _StepLog) -> str:
    """Record a failed attempt. Returns ``retry``, ``failed`` or ``ignored``."""
    with SessionLocal.begin() as db:
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.id == claim.job_id).with_for_update())
        if not _owns(job, claim):
            return "ignored"  # someone else owns (or already finished) the job
        assert job is not None
        retry = error.retryable and job.retry_count < MAX_RETRIES
        _persist_steps(db, job.id, log, error.code)
        if error.usage:
            # Cumulative for this job (the attempt started from spent_usage), never reset by a
            # failure that happened before any LLM call.
            job.spent_usage = dict(error.usage)
        if retry:
            job.status = JobStatus.queued
            job.retry_count += 1
            job.enqueued_at = utcnow()
            job.failure_code = "PROCESSING_RETRY"
            job.failure_message = _failure_message("PROCESSING_RETRY")
            return "retry"
        job.status = JobStatus.failed
        job.failure_code = error.code
        job.failure_message = _failure_message(error.code)
        job.completed_at = utcnow()
        spent = job.spent_usage or {}
        if error.code in ("LLM_SCHEMA_INVALID", "COST_BUDGET_EXCEEDED") or int(spent.get("llm_calls") or 0) > 0:
            # Tokens of rejected answers, of windows answered before the provider failed, and of
            # earlier attempts were all paid for: keep them on the failed run.
            provider = settings().llm_provider
            prompt_tokens = spent.get("prompt_tokens")
            completion_tokens = spent.get("completion_tokens")
            cost = (
                estimate_cost(prompt_tokens, completion_tokens)
                if provider in ("openai", "gemini", "vertex")
                else 0.0
            )
            db.add(
                ExtractionRun(
                    job_id=job.id,
                    organization_id=job.organization_id,
                    document_id=claim.document_id,
                    provider=provider,
                    model=llm_model(),
                    status=RunStatus.failed,
                    error=error.code,
                    result={},
                    requires_review=True,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    estimated_cost=cost,
                )
            )
            if cost:
                LLM_ESTIMATED_COST_TOTAL.labels(provider).inc(cost)
        return "failed"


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
    failed: list[tuple[uuid.UUID, uuid.UUID]] = []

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
                failed.append((job.organization_id, job.document_id))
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
    for organization_id, document_id in failed:
        _notify("failed", organization_id, document_id, time.perf_counter())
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


def _dispatch_webhooks(organization_id: str, event: str, payload: dict[str, object], attempt: int) -> int:
    delivered = 0
    with SessionLocal.begin() as db:
        rls.set_context(db, organization_id)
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
        webhooks = db.scalars(
            select(Webhook).where(
                Webhook.organization_id == uuid.UUID(organization_id), Webhook.active.is_(True)
            )
        ).all()
        for webhook in webhooks:
            if event not in (webhook.events or []):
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

