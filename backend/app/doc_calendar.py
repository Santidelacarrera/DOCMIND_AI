"""Documentary calendar (DocuMind 2.0, module M11): timeline events by day, and iCalendar export.

The calendar reuses the timeline's events (:mod:`app.timeline`): the same date parser, the same
Spanish type rules and the same evidence. Every calendar event keeps the document, the page and the
literal fragment that supports it; nothing is added here that the timeline did not find.

Calendar types
--------------
The calendar shows five kinds of day, folded from the timeline's types:

* ``vencimiento``     -- timeline ``vencimiento``.
* ``pago``            -- timeline ``pago``.
* ``renovacion``      -- timeline ``renovacion``.
* ``audiencia_plazo`` -- timeline ``plazo_procesal`` (hearings, court and procedural deadlines).
* ``otro``            -- every other timeline type (emisión, firma, inicio, término, otro). The
  timeline type is kept on the event (``timeline_type``) so nothing is lost.

iCalendar
---------
:func:`to_ics` writes RFC 5545 by hand (no dependency): one all-day ``VEVENT`` per event
(``DTSTART;VALUE=DATE`` and the next day as ``DTEND``), a stable ``UID`` (a hash of the organization
and the event's own key, so the same event keeps its UID between downloads), text values escaped
(backslash, semicolon, comma and line breaks, section 3.3.11), lines folded at 75 octets without
splitting a UTF-8 character (section 3.1) and CRLF line endings. Document text is untrusted: control
characters are dropped and line breaks can only appear escaped, so a fragment cannot start a property
or a component of its own. No URL or link is written: the file is a private, authenticated download.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app import timeline

CALENDAR_TYPES: dict[str, str] = {
    "vencimiento": "Vencimiento",
    "pago": "Pago",
    "renovacion": "Renovación",
    "audiencia_plazo": "Audiencia / plazo",
    "otro": "Otro",
}

_FROM_TIMELINE = {
    "vencimiento": "vencimiento",
    "pago": "pago",
    "renovacion": "renovacion",
    "plazo_procesal": "audiencia_plazo",
}

MAX_RANGE_DAYS = 400


def calendar_type(timeline_type: str) -> str:
    """The calendar type of a timeline type (see the module docstring)."""
    return _FROM_TIMELINE.get(timeline_type, "otro")


class RangeError(ValueError):
    """A date range the calendar does not accept; ``code`` is the API error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _last_day_of_month(day: date) -> date:
    first_next = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first_next - timedelta(days=1)


def resolve_range(date_from: date | None, date_to: date | None, today: date) -> tuple[date, date]:
    """The inclusive range to show. Missing ends default to the month of the other end (or of
    ``today`` when both are missing). ``to`` before ``from`` and more than ``MAX_RANGE_DAYS`` days
    raise :class:`RangeError`."""
    if date_from is None and date_to is None:
        date_from = today.replace(day=1)
        date_to = _last_day_of_month(today)
    elif date_from is None:
        assert date_to is not None
        date_from = date_to.replace(day=1)
    elif date_to is None:
        date_to = _last_day_of_month(date_from)
    if date_to < date_from:
        raise RangeError("INVALID_DATE_RANGE")
    if (date_to - date_from).days + 1 > MAX_RANGE_DAYS:
        raise RangeError("DATE_RANGE_TOO_LARGE")
    return date_from, date_to


def parse_types(raw: str | None) -> set[str] | None:
    """Comma-separated calendar types, or None for all. Unknown codes raise :class:`RangeError`."""
    if not raw:
        return None
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    if not wanted or any(code not in CALENDAR_TYPES for code in wanted):
        raise RangeError("UNKNOWN_EVENT_TYPE")
    return wanted


def select_events(
    events: Iterable[timeline.TimelineEvent],
    date_from: date,
    date_to: date,
    types: set[str] | None,
) -> list[timeline.TimelineEvent]:
    """Events inside the range (both ends included) and of the wanted calendar types, sorted."""
    inside = timeline.filter_events(events, date_from=date_from, date_to=date_to)
    if types:
        inside = [e for e in inside if calendar_type(e.type) in types]
    return timeline.sort_events(inside)


def event_dict(event: timeline.TimelineEvent) -> dict[str, Any]:
    kind = calendar_type(event.type)
    return {
        "id": event.key(),
        "date": event.date.isoformat(),
        "type": kind,
        "type_label": CALENDAR_TYPES[kind],
        "timeline_type": event.type,
        "timeline_type_label": timeline.EVENT_TYPES[event.type],
        "document": {
            "id": event.document.id,
            "filename": event.document.filename,
            "project_id": event.document.project_id,
            "project_name": event.document.project_name,
            "category": event.document.category,
        },
        "page": event.page,
        "fragment": event.fragment,
        "origin": event.origin,
        "origin_label": timeline.ORIGIN_LABELS[event.origin],
        "field_name": event.field_name,
        "verified": event.verified,
    }


def group_by_day(events: Sequence[timeline.TimelineEvent]) -> list[dict[str, Any]]:
    """Sorted events grouped by day: ``[{date, count, events}]``, days in order, empty days left out."""
    days: list[dict[str, Any]] = []
    for event in events:
        iso = event.date.isoformat()
        if not days or days[-1]["date"] != iso:
            days.append({"date": iso, "count": 0, "events": []})
        days[-1]["events"].append(event_dict(event))
        days[-1]["count"] += 1
    return days


# ---------------------------------------------------------------------------------------------
# iCalendar (RFC 5545)
# ---------------------------------------------------------------------------------------------

CRLF = "\r\n"
MAX_LINE_OCTETS = 75
PRODID = "-//DocuMind//Calendario documental//ES"
# C0 controls (tab and line breaks included: they are handled before), DEL and C1 controls.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_LINE_BREAK = re.compile(r"\r\n|\r|\n|\u2028|\u2029|\x85")


def escape_text(value: str) -> str:
    """An RFC 5545 TEXT value (section 3.3.11): ``\\\\``, ``\\;``, ``\\,`` and ``\\n`` for line
    breaks. Tabs become spaces; every other control character is dropped."""
    value = _LINE_BREAK.sub("\n", value.replace("\t", " "))
    out: list[str] = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == ";":
            out.append("\\;")
        elif ch == ",":
            out.append("\\,")
        elif ch == "\n":
            out.append("\\n")
        elif _CONTROL.match(ch):
            continue
        else:
            out.append(ch)
    return "".join(out)


def fold_line(line: str) -> str:
    """Fold one content line to at most 75 octets per physical line (section 3.1): continuation
    lines start with one space, which counts towards their 75 octets. A UTF-8 character is never
    split across lines."""
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    limit = MAX_LINE_OCTETS
    for ch in line:
        width = len(ch.encode("utf-8"))
        if size + width > limit:
            pieces.append("".join(current))
            current, size = [ch], width
            limit = MAX_LINE_OCTETS - 1  # the leading space of the continuation line
            continue
        current.append(ch)
        size += width
    pieces.append("".join(current))
    return (CRLF + " ").join(pieces)


def event_uid(organization_id: str, event: timeline.TimelineEvent) -> str:
    """Stable across downloads: the same organization and event key give the same UID."""
    digest = hashlib.sha256(f"documind-calendar:{organization_id}:{event.key()}".encode()).hexdigest()
    return f"{digest[:40]}@documind"


def _ics_date(day: date) -> str:
    return day.strftime("%Y%m%d")


def _description(event: timeline.TimelineEvent) -> str:
    lines = [f"Documento: {event.document.filename}"]
    if event.document.project_name:
        lines.append(f"Proyecto: {event.document.project_name}")
    lines.append(f"Página: {event.page}" if event.page else "Página: sin página")
    lines.append(f"Tipo: {timeline.EVENT_TYPES[event.type]}")
    origin = timeline.ORIGIN_LABELS[event.origin]
    if event.field_name:
        origin += f" «{event.field_name}»"
    if event.verified:
        origin += " (verificado por una persona)"
    lines.append(f"Origen: {origin}")
    if event.fragment:
        lines.append(f"Fragmento literal: «{event.fragment}»")
    return "\n".join(lines)


def to_ics(
    organization_id: str,
    events: Sequence[timeline.TimelineEvent],
    *,
    now: datetime | None = None,
) -> str:
    """The events as one iCalendar object (text with CRLF line endings)."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_text('DocuMind – calendario documental')}",
    ]
    for event in events:
        kind = calendar_type(event.type)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{event_uid(organization_id, event)}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{_ics_date(event.date)}",
            f"DTEND;VALUE=DATE:{_ics_date(event.date + timedelta(days=1))}",
            f"SUMMARY:{escape_text(f'{CALENDAR_TYPES[kind]}: {event.document.filename}')}",
            f"DESCRIPTION:{escape_text(_description(event))}",
            f"CATEGORIES:{escape_text(CALENDAR_TYPES[kind])}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(fold_line(line) + CRLF for line in lines)
