"""Documentary timeline endpoint (DocuMind 2.0, module M5). See :mod:`app.timeline`.

The timeline is computed on request from the documents the caller may read: documents of this
organization, alive (not deleted) and in a project visible to the caller. To keep one request
bounded on a large organization, at most ``MAX_DOCUMENTS`` documents (the most recently uploaded
that match the filters) are read, one at a time, and the response says when more matched
(``documents_truncated``); events are then paginated with ``limit`` / ``offset``. The page text read
in one request is capped too (``MAX_TOTAL_TEXT_CHARS`` characters across all documents, measured in
the database before any text is loaded): once the budget is spent the remaining pages are not read
(their dated fields still count) and the response says so (``text_truncated``).

:func:`scan_events` is shared with the calendar (:mod:`app.routers.calendar`), so both apply the
same organization, visibility, deletion and size rules.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import api_support, timeline
from app.core import settings
from app.db import get_db
from app.models import (
    Document,
    DocumentPage,
    ExtractionField,
    ExtractionRun,
    Project,
    RunStatus,
    User,
)
from app.project_access import accessible_project_ids, require_project
from app.rate_limit import enforce
from app.security import ApiPrincipal, current_user, membership

router = APIRouter()

MAX_DOCUMENTS = 100
MAX_DOCUMENT_IDS = 100
DEFAULT_LIMIT = 200
MAX_LIMIT = 500
MAX_OFFSET = 50_000
# Page text read per request, across all documents (characters). A page that does not fit whole is
# cut at the last whitespace inside the budget, so no date is read half-written.
MAX_TOTAL_TEXT_CHARS = 2_000_000


def _iso_day(raw: str | None) -> date | None:
    if raw is None or raw == "":
        return None
    try:
        if len(raw) != 10:
            raise ValueError
        return date.fromisoformat(raw)
    except ValueError:
        raise HTTPException(422, "INVALID_DATE") from None


def _event_types(raw: str | None) -> set[str] | None:
    if not raw:
        return None
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    if not wanted or any(code not in timeline.EVENT_TYPES for code in wanted):
        raise HTTPException(422, "UNKNOWN_EVENT_TYPE")
    return wanted


def _document_ids(raw: list[str] | None) -> list[uuid.UUID] | None:
    if not raw:
        return None
    parts = [p.strip() for item in raw for p in item.split(",") if p.strip()]
    if not parts:
        return None
    if len(parts) > MAX_DOCUMENT_IDS:
        raise HTTPException(422, "TOO_MANY_DOCUMENT_IDS")
    try:
        return list(dict.fromkeys(uuid.UUID(p) for p in parts))
    except ValueError:
        raise HTTPException(422, "INVALID_DOCUMENT_ID") from None


def _latest_fields(
    db: Session, org_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[timeline.FieldInput]]:
    """Fields of each document's latest COMPLETED extraction run (``value`` includes corrections)."""
    if not document_ids:
        return {}
    runs = db.execute(
        select(ExtractionRun.id, ExtractionRun.document_id)
        .where(
            ExtractionRun.organization_id == org_id,
            ExtractionRun.document_id.in_(document_ids),
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())
    ).all()
    latest: dict[uuid.UUID, uuid.UUID] = {}
    for run_id, doc_id in runs:
        latest.setdefault(doc_id, run_id)
    if not latest:
        return {}
    run_to_doc = {run_id: doc_id for doc_id, run_id in latest.items()}
    rows = db.scalars(
        select(ExtractionField).where(ExtractionField.extraction_run_id.in_(list(run_to_doc)))
    ).all()
    out: dict[uuid.UUID, list[timeline.FieldInput]] = {}
    for f in rows:
        out.setdefault(run_to_doc[f.extraction_run_id], []).append(
            timeline.FieldInput(
                name=f.name,
                value=f.value,
                page=f.page_number,
                source_text=f.source_text,
                confidence=f.confidence,
                manually_verified=bool(f.manually_verified),
                evidence_status=f.evidence_status,
            )
        )
    return out


def _pages(db: Session, document_id: uuid.UUID, budget: int) -> tuple[list[str], bool]:
    """The document's page texts, in page order, within ``budget`` characters.

    Returns the texts read (a prefix of the document's pages) and whether any text was left out.
    Lengths are measured in the database first, so a page beyond the budget is never loaded whole.
    """
    lengths = db.execute(
        select(DocumentPage.page_number, func.coalesce(func.length(DocumentPage.text), 0))
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number.asc())
    ).all()
    whole: list[int] = []
    used = 0
    cut: tuple[int, int] | None = None
    for number, length in lengths:
        if used + int(length) <= budget:
            whole.append(number)
            used += int(length)
            continue
        cut = (number, budget - used)
        break
    texts: dict[int, str] = {}
    if whole:
        rows = db.execute(
            select(DocumentPage.page_number, DocumentPage.text).where(
                DocumentPage.document_id == document_id, DocumentPage.page_number.in_(whole)
            )
        ).all()
        texts = {number: text or "" for number, text in rows}
    out = [texts.get(number, "") for number in whole]
    if cut is not None and cut[1] > 0:
        partial = db.scalar(
            select(func.substr(DocumentPage.text, 1, cut[1])).where(
                DocumentPage.document_id == document_id, DocumentPage.page_number == cut[0]
            )
        )
        head = (partial or "")[: cut[1]]
        boundary = max(head.rfind(" "), head.rfind("\n"), head.rfind("\t"))
        out.append(head[:boundary] if boundary >= 0 else "")
    return out, cut is not None


@dataclass
class EventScan:
    """Events of the documents one request may read, and how the size caps applied."""

    events: list[timeline.TimelineEvent]
    documents_scanned: int
    documents_truncated: bool
    text_truncated: bool
    max_documents: int
    max_text_chars: int


def scan_events(
    db: Session,
    org_id: uuid.UUID,
    user: User | ApiPrincipal,
    *,
    project_id: uuid.UUID | None = None,
    category: str | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> EventScan:
    """Unsorted, unfiltered events of the caller's readable documents (see the module docstring).

    The caller has already checked the membership and, when ``project_id`` is given,
    ``require_project``. Only live documents of ``org_id`` in projects visible to ``user`` are read.
    """
    max_documents, max_text = MAX_DOCUMENTS, MAX_TOTAL_TEXT_CHARS
    visible = accessible_project_ids(db, org_id, user)
    if project_id is not None:
        visible = [p for p in visible if p == project_id]

    docs: list[Document] = []
    if visible:
        query = select(Document).where(
            Document.organization_id == org_id,
            Document.project_id.in_(visible),
            Document.deleted_at.is_(None),
        )
        if category:
            query = query.where(Document.category == category.strip().lower())
        if document_ids is not None:
            query = query.where(Document.id.in_(document_ids))
        docs = list(
            db.scalars(query.order_by(Document.created_at.desc(), Document.id.desc()).limit(max_documents + 1)).all()
        )
    truncated = len(docs) > max_documents
    docs = docs[:max_documents]

    project_names: dict[uuid.UUID, str] = {}
    if docs:
        rows = db.execute(
            select(Project.id, Project.name).where(
                Project.organization_id == org_id, Project.id.in_({d.project_id for d in docs})
            )
        ).all()
        project_names = {project: name for project, name in rows}
    fields_by_doc = _latest_fields(db, org_id, [d.id for d in docs])

    events: list[timeline.TimelineEvent] = []
    budget = max_text
    text_truncated = False
    for doc in docs:
        info = timeline.DocumentInfo(
            id=str(doc.id),
            filename=doc.filename,
            project_id=str(doc.project_id),
            project_name=project_names.get(doc.project_id),
            category=doc.category,
        )
        pages: list[str] = []
        if budget > 0:
            pages, cut = _pages(db, doc.id, budget)
            # Once a page is cut, nothing more is read in this request, even if some budget is left.
            budget = 0 if cut else budget - sum(len(p) for p in pages)
            text_truncated = text_truncated or cut
        elif not text_truncated:
            # Budget spent exactly: this document's text is not read (its dated fields still count).
            text_truncated = (
                db.scalar(
                    select(DocumentPage.id)
                    .where(DocumentPage.document_id == doc.id, func.length(DocumentPage.text) > 0)
                    .limit(1)
                )
                is not None
            )
        events.extend(timeline.document_events(info, fields_by_doc.get(doc.id, []), pages))
    return EventScan(
        events=events,
        documents_scanned=len(docs),
        documents_truncated=truncated,
        text_truncated=text_truncated,
        max_documents=max_documents,
        max_text_chars=max_text,
    )


@router.get("/api/v1/timeline")
def document_timeline(
    organization_id: str,
    request: Request,
    project_id: uuid.UUID | None = None,
    category: str | None = Query(default=None, max_length=64),
    document_ids: list[str] | None = Query(default=None),
    date_from: str | None = None,
    date_to: str | None = None,
    event_type: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Dated events of the caller's visible documents, in chronological order, with their evidence."""
    enforce(request, "timeline", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")

    day_from, day_to = _iso_day(date_from), _iso_day(date_to)
    if day_from and day_to and day_from > day_to:
        raise HTTPException(422, "INVALID_DATE_RANGE")
    types = _event_types(event_type)
    ids = _document_ids(document_ids)
    if project_id is not None:
        require_project(db, org_id, user, project_id)

    scan = scan_events(db, org_id, user, project_id=project_id, category=category, document_ids=ids)

    selected = timeline.sort_events(
        timeline.filter_events(scan.events, date_from=day_from, date_to=day_to, types=types)
    )
    page = selected[offset : offset + limit]
    return {
        "organization_id": str(org_id),
        "events": [e.to_dict() for e in page],
        "total": len(selected),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(page) < len(selected),
        "documents_scanned": scan.documents_scanned,
        "documents_truncated": scan.documents_truncated,
        "max_documents": scan.max_documents,
        "text_truncated": scan.text_truncated,
        "max_text_chars": scan.max_text_chars,
        "event_types": [{"code": code, "label": label} for code, label in timeline.EVENT_TYPES.items()],
    }
