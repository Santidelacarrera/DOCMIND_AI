"""Loads what a report may show: live documents of one organization, in projects the caller can see.

Callers authorize the organization (``membership``) first. Every query here filters by
``organization_id`` and by live documents (``deleted_at IS NULL``); the project dimension comes from
:mod:`app.project_access`, never from the request alone.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Document,
    DocumentPage,
    ExtractionField,
    ExtractionRun,
    ProcessingJob,
    Project,
    RunStatus,
    User,
)
from app.project_access import require_document, require_project
from app.security import ApiPrincipal

# Most documents one report reads. Explicit lists above it are refused; a project with more
# documents is reported on its most recent ones, and the report says so.
MAX_REPORT_DOCUMENTS = 50
MAX_PROJECT_DOCUMENTS = 200
# Bounds on the text scanned for dates: per document, per page and for the whole report. A document
# whose text was cut is listed in the report (``scope.text_partial_documents``), never hidden.
MAX_PAGES_SCANNED = 200
MAX_PAGE_CHARS = 50_000
MAX_TOTAL_TEXT_CHARS = 2_000_000


@dataclass
class FieldData:
    name: str
    value: Any
    original_value: Any
    confidence: float | None
    page: int | None
    snippet: str | None
    evidence_status: str
    manually_verified: bool
    needs_review: bool
    trust: str
    correction_reason: str | None
    corrected_at: str | None


@dataclass
class DocData:
    id: str
    filename: str
    project_id: str
    project_name: str
    category: str | None
    page_count: int | None
    created_at: str
    status: str | None
    failure_code: str | None
    run_id: str | None = None
    provider: str | None = None
    model: str | None = None
    review_status: str = "sin_extraccion"
    validation_issues: list[dict[str, Any]] = field(default_factory=list)
    fields: list[FieldData] = field(default_factory=list)
    pages: list[tuple[int, str]] = field(default_factory=list)
    text_partial: bool = False


@dataclass
class Scope:
    kind: str  # "project" | "documents"
    project_id: str | None
    project_name: str | None
    documents: list[Document]
    truncated: bool
    limit: int

    def describe(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "documents": len(self.documents),
            "document_ids": [str(d.id) for d in self.documents],
            "truncated": self.truncated,
            "limit": self.limit,
        }


def resolve_scope(
    db: Session,
    org_id: uuid.UUID,
    principal: User | ApiPrincipal,
    *,
    project_id: uuid.UUID | None,
    document_ids: Sequence[uuid.UUID] | None,
) -> Scope:
    """The live documents a report covers. Exactly one of ``project_id``/``document_ids``.

    A project the caller may not see, or a document of another organization, a hidden project or
    already deleted, is a 404 indistinguishable from a missing one.
    """
    if (project_id is None) == (not document_ids):
        raise HTTPException(422, "REPORT_SCOPE_REQUIRED")
    if project_id is not None:
        require_project(db, org_id, principal, project_id)
        project_name = db.scalar(
            select(Project.name).where(Project.id == project_id, Project.organization_id == org_id)
        )
        docs = list(
            db.scalars(
                select(Document)
                .where(
                    Document.organization_id == org_id,
                    Document.project_id == project_id,
                    Document.deleted_at.is_(None),
                )
                .order_by(Document.created_at.desc(), Document.id)
                .limit(MAX_PROJECT_DOCUMENTS + 1)
            ).all()
        )
        truncated = len(docs) > MAX_PROJECT_DOCUMENTS
        return Scope("project", str(project_id), project_name, docs[:MAX_PROJECT_DOCUMENTS], truncated,
                     MAX_PROJECT_DOCUMENTS)
    unique = list(dict.fromkeys(document_ids or []))
    if len(unique) > MAX_REPORT_DOCUMENTS:
        raise HTTPException(422, "REPORT_TOO_MANY_DOCUMENTS")
    docs = [require_document(db, org_id, principal, doc_id) for doc_id in unique]
    return Scope("documents", None, None, docs, False, MAX_REPORT_DOCUMENTS)


def _flagged(run: ExtractionRun) -> set[str]:
    # Same rule as the extraction view (app.routers.documents._flagged_fields): validation issues
    # name their field; a low-OCR-confidence issue taints the fields it lists, or every field.
    issues = run.validation_issues or []
    flagged = {str(i["field"]) for i in issues if isinstance(i, dict) and i.get("field")}
    for issue in issues:
        if not isinstance(issue, dict) or issue.get("rule") != "low_ocr_confidence":
            continue
        scope = issue.get("fields")
        if isinstance(scope, list):
            flagged |= {name for name in scope if isinstance(name, str)}
        else:
            flagged |= set((run.result or {}).get("fields", {}) or {})
    return flagged


def _trust(f: ExtractionField, flagged: set[str], ocr_pages: set[int]) -> str:
    if f.manually_verified:
        return "human_reviewed"
    if f.evidence_status in ("exact", "normalized") and f.name not in flagged:
        return "automatic_evidenced_ocr" if f.page_number in ocr_pages else "automatic_evidenced"
    return "automatic_unverified"


def load_documents(
    db: Session, org_id: uuid.UUID, scope: Scope, *, with_pages: bool
) -> list[DocData]:
    """Status, latest completed extraction and (optionally) page text of every scoped document."""
    docs = scope.documents
    if not docs:
        return []
    ids = [d.id for d in docs]
    project_names = dict(
        db.execute(
            select(Project.id, Project.name).where(
                Project.organization_id == org_id, Project.id.in_({d.project_id for d in docs})
            )
        ).all()
    )
    latest = (
        select(ProcessingJob.document_id, func.max(ProcessingJob.attempt).label("attempt"))
        .where(ProcessingJob.organization_id == org_id, ProcessingJob.document_id.in_(ids))
        .group_by(ProcessingJob.document_id)
        .subquery()
    )
    statuses = {
        doc_id: (status.value if status else None, code)
        for doc_id, status, code in db.execute(
            select(ProcessingJob.document_id, ProcessingJob.status, ProcessingJob.failure_code).join(
                latest,
                (ProcessingJob.document_id == latest.c.document_id)
                & (ProcessingJob.attempt == latest.c.attempt),
            ).where(ProcessingJob.organization_id == org_id)
        ).all()
    }
    out: list[DocData] = []
    budget = MAX_TOTAL_TEXT_CHARS
    for doc in docs:
        status, failure = statuses.get(doc.id, (None, None))
        data = DocData(
            id=str(doc.id),
            filename=doc.filename,
            project_id=str(doc.project_id),
            project_name=project_names.get(doc.project_id, ""),
            category=doc.category,
            page_count=doc.page_count,
            created_at=doc.created_at.date().isoformat() if doc.created_at else "",
            status=status,
            failure_code=failure,
        )
        _attach_extraction(db, org_id, doc, data)
        if with_pages:
            budget = _attach_pages(db, doc, data, budget)
        out.append(data)
    return out


def _attach_pages(db: Session, doc: Document, data: DocData, budget: int) -> int:
    """Load page text within the bounds above; returns the report-wide budget left."""
    if budget <= 0:
        data.text_partial = True
        return 0
    rows = db.execute(
        select(DocumentPage.page_number, func.substr(DocumentPage.text, 1, MAX_PAGE_CHARS + 1))
        .where(DocumentPage.document_id == doc.id)
        .order_by(DocumentPage.page_number.asc())
        .limit(MAX_PAGES_SCANNED + 1)
    ).all()
    if len(rows) > MAX_PAGES_SCANNED:
        data.text_partial = True
        rows = rows[:MAX_PAGES_SCANNED]
    for number, text in rows:
        text = text or ""
        allowed = min(MAX_PAGE_CHARS, budget)
        if len(text) > allowed:
            data.text_partial = True
            text = text[:allowed]
        budget -= len(text)
        data.pages.append((int(number), text))
        if budget <= 0:
            data.text_partial = data.text_partial or len(data.pages) < len(rows)
            break
    return budget


def _attach_extraction(db: Session, org_id: uuid.UUID, doc: Document, data: DocData) -> None:
    run = db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.document_id == doc.id,
            ExtractionRun.organization_id == org_id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc())
        .limit(1)
    )
    if run is None:
        return
    fields = list(
        db.scalars(
            select(ExtractionField)
            .where(ExtractionField.extraction_run_id == run.id)
            .order_by(ExtractionField.name.asc())
        ).all()
    )
    flagged = _flagged(run)
    ocr_pages = set(
        db.scalars(
            select(DocumentPage.page_number).where(
                DocumentPage.document_id == doc.id, DocumentPage.ocr_used.is_(True)
            )
        ).all()
    )
    data.run_id = str(run.id)
    data.provider = run.provider
    data.model = run.model
    data.validation_issues = [i for i in (run.validation_issues or []) if isinstance(i, dict)]
    if run.reviewed_at is not None:
        data.review_status = "approved"
    elif run.requires_review:
        data.review_status = "pending"
    else:
        data.review_status = "not_required"
    data.fields = [
        FieldData(
            name=f.name,
            value=f.value,
            original_value=f.original_value,
            confidence=f.confidence,
            page=f.page_number,
            snippet=f.source_text,
            evidence_status=f.evidence_status or "unavailable",
            manually_verified=bool(f.manually_verified),
            needs_review=f.name in flagged and not f.manually_verified,
            trust=_trust(f, flagged, ocr_pages),
            correction_reason=f.correction_reason,
            corrected_at=f.corrected_at.isoformat() if f.corrected_at else None,
        )
        for f in fields
    ]
