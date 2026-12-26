"""Persisting a processing attempt: the completed run with its fields, or the failed attempt."""

import logging
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, update

from app import alerts, approvals, automations, classification, duplicates, field_index
from app.core import settings
from app.db import SessionLocal
from app.extraction_merge import _Computed
from app.job_state import (
    ACTIVE_STATUSES,
    MAX_RETRIES,
    _Claim,
    _failure_message,
    _owns,
    _persist_steps,
    _StepLog,
)
from app.metrics import (
    EXTRACTION_REQUIRES_REVIEW_TOTAL,
    LLM_ESTIMATED_COST_TOTAL,
)
from app.models import (
    AuditLog,
    Document,
    DocumentPage,
    ExtractionField,
    ExtractionRun,
    JobStatus,
    ProcessingJob,
    RunStatus,
    UsageRecord,
    utcnow,
)
from app.processing import (
    ProcessingError,
    estimate_cost,
    llm_model,
)
from app.provenance import (
    Evidence,
)
from app.validation import issues_require_review

logger = logging.getLogger("docmind.worker")


def _commit_success(claim: _Claim, computed: _Computed, log: _StepLog) -> bool:
    """Phase 3: persist results and the COMPLETED state, then evaluate the organization's alert rules.

    The alerts run in their own transaction after the commit: they can never undo or delay the result."""
    committed = _commit_success_tx(claim, computed, log)
    if committed:
        alerts.after_extraction(claim.organization_id, claim.document_id)
        # Automations (M18): own transaction, after the commit; never raises.
        automations.emit(automations.DOCUMENT_PROCESSED, claim.organization_id, claim.document_id, claim.job_id)
    return committed


def _commit_success_tx(claim: _Claim, computed: _Computed, log: _StepLog) -> bool:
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
        # The organization's own rules first, then the built-in ones (app.classification). A category a
        # person chose (source "manual") is never replaced; nor is one that predates the source column.
        result = classification.classify(
            db,
            job.organization_id,
            document.filename,
            computed.pages_text,
            format_name=computed.format_name,
            ocr_used=computed.ocr_used,
            tables_detected=computed.tables_detected,
        )
        if classification.may_replace(document.category, document.category_source):
            if approvals.automatic_category_blocked(db, job.organization_id, document, result.category):
                # M13: reprocessing never moves a document to another approval flow or out of one, and
                # never under a pending request (which stays pending and in charge). The category stays;
                # the document goes to the classification review queue, where only an admin may change
                # it (audited), and the decision is recorded here.
                document.category_needs_review = True
                db.add(
                    AuditLog(
                        organization_id=job.organization_id,
                        actor_id=None,
                        action="document.category_kept_for_approval",
                        target_type="document",
                        target_id=str(document.id),
                        metadata_={"kept_category": document.category, "suggested_category": result.category},
                    )
                )
            else:
                document.category = result.category
                document.category_source = result.source
                document.category_needs_review = result.needs_review
        existing_tags = list(document.tags or [])
        document.tags = sorted(set(existing_tags) | set(result.tags))[:16]
        document.text_simhash = duplicates.simhash(computed.pages_text)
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
            requires_review=issues_require_review(computed.issues),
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
        if run.requires_review:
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
        # The new run's fields become the document's searchable values (filters of GET /documents).
        db.flush()
        field_index.index_run(db, run)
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
    """Record a failed attempt. Returns ``retry``, ``failed`` or ``ignored``.

    A final failure then raises the ``failed_processing`` alerts, in their own transaction."""
    outcome = _commit_failure_tx(claim, error, log)
    if outcome == "failed":
        alerts.after_failure(claim.organization_id, claim.document_id, claim.job_id)
        automations.emit(automations.DOCUMENT_FAILED, claim.organization_id, claim.document_id, claim.job_id)
    return outcome


def _commit_failure_tx(claim: _Claim, error: ProcessingError, log: _StepLog) -> str:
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
