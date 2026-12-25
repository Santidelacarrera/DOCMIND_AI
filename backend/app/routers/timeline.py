"""Documentary timeline endpoint (DocuMind 2.0, module M5). See :mod:`app.timeline`.

The timeline is computed on request from the documents the caller may read: documents of this
organization, alive (not deleted) and in a project visible to the caller. To keep one request
bounded on a large organization, at most ``MAX_DOCUMENTS`` documents (the most recently uploaded
that match the filters) are read, one at a time, and the response says when more matched
(``documents_truncated``); events are then paginated with ``limit`` / ``offset``.
"""

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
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


def _pages(db: Session, document_id: uuid.UUID) -> list[str]:
    rows = db.scalars(
        select(DocumentPage.text)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number.asc())
    ).all()
    return [t or "" for t in rows]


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
        if ids is not None:
            query = query.where(Document.id.in_(ids))
        docs = list(
            db.scalars(query.order_by(Document.created_at.desc(), Document.id.desc()).limit(MAX_DOCUMENTS + 1)).all()
        )
    truncated = len(docs) > MAX_DOCUMENTS
    docs = docs[:MAX_DOCUMENTS]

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
    for doc in docs:
        info = timeline.DocumentInfo(
            id=str(doc.id),
            filename=doc.filename,
            project_id=str(doc.project_id),
            project_name=project_names.get(doc.project_id),
            category=doc.category,
        )
        events.extend(timeline.document_events(info, fields_by_doc.get(doc.id, []), _pages(db, doc.id)))

    selected = timeline.sort_events(
        timeline.filter_events(events, date_from=day_from, date_to=day_to, types=types)
    )
    page = selected[offset : offset + limit]
    return {
        "organization_id": str(org_id),
        "events": [e.to_dict() for e in page],
        "total": len(selected),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(page) < len(selected),
        "documents_scanned": len(docs),
        "documents_truncated": truncated,
        "max_documents": MAX_DOCUMENTS,
        "event_types": [{"code": code, "label": label} for code, label in timeline.EVENT_TYPES.items()],
    }
