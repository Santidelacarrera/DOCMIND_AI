"""Data retention and deletion (policy: docs/DATA_RETENTION.md).

Two independent clocks, both driven by the ``purge_expired_data`` Celery task:

* ``retention_deleted_days`` -- a document a user deleted keeps its (already blanked)
  database shell for this long, then everything derived from it is hard-deleted.
* ``retention_document_days`` -- optional: live documents older than this are
  soft-deleted automatically (0 disables it).

"Derived data" means the stored PDF and every version of it, extracted page text, OCR
output, extraction runs and fields (including manual corrections), processing jobs and
steps, and per-document usage rows (kept as anonymous totals). Audit-log rows are kept:
they hold only identifiers, never document content.
"""

import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import field_index, vector_index
from app.core import settings
from app.db import SystemSessionLocal
from app.metrics import RETENTION_PURGED_TOTAL
from app.models import (
    AlertNotification,
    ApprovalDecision,
    ApprovalRequest,
    AuditLog,
    AutomationRun,
    Conversation,
    ConversationMessage,
    Document,
    DocumentPage,
    DocumentVersion,
    ExtractionField,
    ExtractionFieldCorrection,
    ExtractionRun,
    ProcessingJob,
    ProcessingStep,
    QueryHistory,
    UsageRecord,
    utcnow,
)
from app.storage import StorageAccessError, owned_key, storage

logger = logging.getLogger("docmind.retention")


def scrub_derived_text(db: Session, document_id: uuid.UUID) -> None:
    """Immediately drop the extracted page text of a deleted document."""
    db.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
    # Searchable copies of extracted values (RUTs, amounts) are derived data too.
    field_index.drop_document(db, document_id)


def delete_objects(organization_id: uuid.UUID, keys: set[str]) -> int:
    """Delete stored objects; returns how many could not be removed (reconcile later)."""
    failures = 0
    for key in keys:
        try:
            storage.delete(owned_key(organization_id, key))
        except StorageAccessError:
            failures += 1
            logger.error("refusing to delete object outside organization prefix")
        except Exception:
            failures += 1
            logger.warning("storage cleanup failed", extra={"organization_id": str(organization_id)})
    return failures


def hard_delete_document(db: Session, document: Document) -> int:
    """Remove a document and everything derived from it. Returns storage failures."""
    keys = {document.storage_key} | set(
        db.scalars(select(DocumentVersion.storage_key).where(DocumentVersion.document_id == document.id))
    )
    failures = delete_objects(document.organization_id, keys)
    # Idempotent: a normal delete already queued it, but a purge must never skip the vectors
    # (e.g. documents deleted before indexing was enabled, or by direct database edits).
    vector_index.queue_deletion(db, document.organization_id, document.id)
    run_ids = select(ExtractionRun.id).where(ExtractionRun.document_id == document.id)
    job_ids = select(ProcessingJob.id).where(ProcessingJob.document_id == document.id)
    field_index.drop_document(db, document.id)
    db.execute(delete(AlertNotification).where(AlertNotification.document_id == document.id))
    # Automation history goes with its document too (cascades on PostgreSQL; explicit for SQLite).
    db.execute(delete(AutomationRun).where(AutomationRun.document_id == document.id))
    # Approval requests go with their document (cascades on PostgreSQL; explicit for SQLite).
    request_ids = select(ApprovalRequest.id).where(ApprovalRequest.document_id == document.id)
    db.execute(delete(ApprovalDecision).where(ApprovalDecision.request_id.in_(request_ids)))
    db.execute(delete(ApprovalRequest).where(ApprovalRequest.document_id == document.id))
    db.execute(delete(ExtractionFieldCorrection).where(ExtractionFieldCorrection.document_id == document.id))
    db.execute(delete(ExtractionField).where(ExtractionField.extraction_run_id.in_(run_ids)))
    db.execute(delete(ExtractionRun).where(ExtractionRun.document_id == document.id))
    db.execute(delete(ProcessingStep).where(ProcessingStep.job_id.in_(job_ids)))
    db.execute(delete(ProcessingJob).where(ProcessingJob.document_id == document.id))
    db.execute(delete(DocumentPage).where(DocumentPage.document_id == document.id))
    db.execute(delete(DocumentVersion).where(DocumentVersion.document_id == document.id))
    # Usage is billing data: keep the totals, drop the link to the document.
    db.execute(update(UsageRecord).where(UsageRecord.document_id == document.id).values(document_id=None))
    db.execute(delete(Document).where(Document.id == document.id))
    return failures


def purge_expired(now: datetime | None = None) -> dict[str, int]:
    now = now or utcnow()
    cfg = settings()
    summary = {"expired": 0, "purged": 0, "storage_failures": 0}

    if cfg.retention_document_days > 0:
        cutoff = now - timedelta(days=cfg.retention_document_days)
        with SystemSessionLocal.begin() as db:
            # Locked, skipping what another transaction holds: a document that is going away with its
            # organization (app.offboarding) would otherwise make this whole run fail. Next run takes the rest.
            expired = db.scalars(
                select(Document)
                .where(Document.deleted_at.is_(None), Document.created_at < cutoff)
                .with_for_update(skip_locked=True)
            ).all()
            for document in expired:
                document.deleted_at = now
                scrub_derived_text(db, document.id)
                vector_index.queue_deletion(db, document.organization_id, document.id)
                db.add(
                    AuditLog(
                        organization_id=document.organization_id,
                        actor_id=None,
                        action="document.expire",
                        target_type="document",
                        target_id=str(document.id),
                        metadata_={"reason": "retention_document_days"},
                    )
                )
                # Keep the original out of storage as soon as it expires.
                delete_objects(document.organization_id, {document.storage_key})
            summary["expired"] = len(expired)

    cutoff = now - timedelta(days=cfg.retention_deleted_days)
    with SystemSessionLocal.begin() as db:
        due = db.scalars(
            select(Document)
            .where(Document.deleted_at.is_not(None), Document.deleted_at <= cutoff)
            .with_for_update(skip_locked=True)
        ).all()
        for document in due:
            summary["storage_failures"] += hard_delete_document(db, document)
            db.add(
                AuditLog(
                    organization_id=document.organization_id,
                    actor_id=None,
                    action="document.purge",
                    target_type="document",
                    target_id=str(document.id),
                    metadata_={"reason": "retention_deleted_days"},
                )
            )
        summary["purged"] = len(due)

    # Conversations idle longer than CONVERSATION_RETENTION_DAYS: turns and conversation, hard-deleted.
    summary["conversations"] = 0
    conversation_cutoff = now - timedelta(days=cfg.conversation_retention_days)
    with SystemSessionLocal.begin() as db:
        stale = db.scalars(select(Conversation).where(Conversation.updated_at < conversation_cutoff)).all()
        for conv in stale:
            db.execute(delete(ConversationMessage).where(ConversationMessage.conversation_id == conv.id))
            db.delete(conv)
        summary["conversations"] = len(stale)
        db.execute(delete(QueryHistory).where(QueryHistory.created_at < conversation_cutoff))

    # Agent plans (M8) older than PLAN_RETENTION_DAYS: order, steps, sealed results and the
    # confirmations their steps proposed, hard-deleted whatever the plan's status.
    from app.agent import plan_runner

    plan_cutoff = now - timedelta(days=cfg.plan_retention_days)
    with SystemSessionLocal.begin() as db:
        summary["agent_plans"] = plan_runner.purge_older_than(db, plan_cutoff)

    # Automation history (M18) older than AUTOMATION_RUN_RETENTION_DAYS, one organization at a time, each in
    # its own transaction (QA, nota 147: it only went with its document before, so it grew without bound).
    summary["automation_runs"] = purge_automation_runs(now - timedelta(days=cfg.automation_run_retention_days))

    RETENTION_PURGED_TOTAL.labels("documents").inc(summary["purged"])
    RETENTION_PURGED_TOTAL.labels("conversations").inc(summary["conversations"])
    RETENTION_PURGED_TOTAL.labels("expired").inc(summary["expired"])
    RETENTION_PURGED_TOTAL.labels("agent_plans").inc(summary["agent_plans"])
    RETENTION_PURGED_TOTAL.labels("automation_runs").inc(summary["automation_runs"])
    return summary


def purge_automation_runs(cutoff: datetime) -> int:
    """Delete automation runs created before ``cutoff``, organization by organization (see
    :func:`app.automations.purge_runs`). Returns how many were deleted."""
    from app import automations

    with SystemSessionLocal() as db:
        organizations = list(db.scalars(
            select(AutomationRun.organization_id).where(AutomationRun.created_at < cutoff).distinct()
        ).all())
    removed = 0
    for organization_id in organizations:
        with SystemSessionLocal.begin() as db:
            removed += automations.purge_runs(db, organization_id, cutoff)
    return removed
