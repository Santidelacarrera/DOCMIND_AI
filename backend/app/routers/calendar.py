"""Documentary calendar endpoints (DocuMind 2.0, module M11). See :mod:`app.doc_calendar`.

Both endpoints read the same events as the timeline, through :func:`app.routers.timeline.scan_events`:
documents of this organization only, alive (``deleted_at IS NULL``), in projects visible to the
caller, at most ``MAX_DOCUMENTS`` documents and ``MAX_TOTAL_TEXT_CHARS`` characters of page text per
request (the response says when either cap applied). On top of that a request covers at most
``MAX_RANGE_DAYS`` days and returns at most ``MAX_EVENTS`` events.

``GET /api/v1/calendar.ics`` is an authenticated download (``exports:read``), audited; it writes
no link and no token, and nothing is published.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app import api_support, doc_calendar
from app.api_support import audit, content_disposition
from app.core import settings
from app.db import get_db
from app.models import User
from app.project_access import require_project
from app.rate_limit import enforce
from app.routers import timeline as timeline_router
from app.security import ApiPrincipal, current_user, membership
from app.timeline import TimelineEvent

router = APIRouter()

MAX_EVENTS = 5_000
ICS_FILENAME = "documind-calendario.ics"


def _today() -> date:
    return datetime.now(UTC).date()


def _selection(
    db: Session,
    user: User | ApiPrincipal,
    org_id: uuid.UUID,
    date_from: str | None,
    date_to: str | None,
    project_id: uuid.UUID | None,
    event_type: str | None,
) -> tuple[date, date, list[TimelineEvent], timeline_router.EventScan, bool]:
    """Validated range and the events in it (capped at ``MAX_EVENTS``); runs after membership."""
    day_from = timeline_router._iso_day(date_from)
    day_to = timeline_router._iso_day(date_to)
    try:
        start, end = doc_calendar.resolve_range(day_from, day_to, _today())
        types = doc_calendar.parse_types(event_type)
    except doc_calendar.RangeError as exc:
        raise HTTPException(422, exc.code) from None
    if project_id is not None:
        require_project(db, org_id, user, project_id)
    scan = timeline_router.scan_events(db, org_id, user, project_id=project_id)
    selected = doc_calendar.select_events(scan.events, start, end, types)
    truncated = len(selected) > MAX_EVENTS
    return start, end, selected[:MAX_EVENTS], scan, truncated


@router.get("/api/v1/calendar")
def document_calendar(
    organization_id: str,
    request: Request,
    date_from: str | None = Query(default=None, alias="from", max_length=32),
    date_to: str | None = Query(default=None, alias="to", max_length=32),
    project_id: uuid.UUID | None = None,
    event_type: str | None = Query(default=None, max_length=200),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Dated events of the caller's visible documents between ``from`` and ``to``, grouped by day."""
    enforce(request, "calendar", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="documents:read")
    start, end, events, scan, truncated = _selection(
        db, user, org_id, date_from, date_to, project_id, event_type
    )
    return {
        "organization_id": str(org_id),
        "from": start.isoformat(),
        "to": end.isoformat(),
        "days": doc_calendar.group_by_day(events),
        "total": len(events),
        "events_truncated": truncated,
        "max_events": MAX_EVENTS,
        "max_range_days": doc_calendar.MAX_RANGE_DAYS,
        "documents_scanned": scan.documents_scanned,
        "documents_truncated": scan.documents_truncated,
        "max_documents": scan.max_documents,
        "text_truncated": scan.text_truncated,
        "max_text_chars": scan.max_text_chars,
        "event_types": [{"code": code, "label": label} for code, label in doc_calendar.CALENDAR_TYPES.items()],
    }


@router.get("/api/v1/calendar.ics", response_class=Response)
def document_calendar_ics(
    organization_id: str,
    request: Request,
    date_from: str | None = Query(default=None, alias="from", max_length=32),
    date_to: str | None = Query(default=None, alias="to", max_length=32),
    project_id: uuid.UUID | None = None,
    event_type: str | None = Query(default=None, max_length=200),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """The same events as ``GET /calendar``, as an iCalendar (RFC 5545) file download."""
    enforce(request, "calendar_ics", settings().rate_limit_api)
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="exports:read")
    _start, _end, events, _scan, _truncated = _selection(
        db, user, org_id, date_from, date_to, project_id, event_type
    )
    body = doc_calendar.to_ics(str(org_id), events)
    audit(db, "calendar.export_ics", "organization", str(org_id), user, org_id)
    db.commit()
    return Response(
        body.encode("utf-8"),
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": content_disposition(ICS_FILENAME),
            "Cache-Control": "no-store",
            "X-Calendar-Events-Truncated": "true" if _truncated else "false",
        },
    )
