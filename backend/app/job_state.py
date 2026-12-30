"""Processing-job state: claiming a job, the ownership fence, status, step log and failure messages.

Every write after the claim is fenced on the ``started_at`` the claiming worker wrote, so a worker
that was taken over can never overwrite the state of whoever owns the job now.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, and_, or_, update
from sqlalchemy.orm import Session

from app.core import settings
from app.db import SessionLocal
from app.models import (
    Document,
    JobStatus,
    ProcessingJob,
    ProcessingStep,
    as_aware_utc,
    utcnow,
)
from app.processing import (
    ProcessingError,
)
from app.storage import StorageAccessError, owned_key, storage

MAX_RETRIES = 3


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
    "OCR_LANGUAGE_MISSING": "A configured text recognition (OCR) language is not installed on the server.",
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
