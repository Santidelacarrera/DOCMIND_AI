"""DocuMind 2.0, module M11: documentary calendar and iCalendar export.

Synthetic test data only (invented companies, dates and amounts, marked "SINTETICO"). Covers the
calendar types, grouping by day, the date range rules, the RFC 5545 writer (CRLF, 75-octet folding,
escapes, stable UID), deleted documents, project visibility, the exports:read scope, the total text
cap and isolation between two organizations.
"""

import re
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy import select

from app import doc_calendar as cal
from app import timeline as tl
from app import worker
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.models import AuditLog, Document, DocumentPage, OrganizationMember, Role, utcnow
from app.routers import calendar as calendar_router
from app.routers import timeline as timeline_router

# ------------------------------------------------------------------------------------ units

DOC = tl.DocumentInfo(id="d1", filename="sintetico.pdf", project_id="p1", project_name="Casos", category=None)


def _event(day: date, kind: str = "vencimiento", page: int = 1, fragment: str | None = "Vence SINTETICO") -> Any:
    return tl.TimelineEvent(date=day, type=kind, document=DOC, page=page, fragment=fragment, origin=tl.ORIGIN_TEXT)


@pytest.mark.parametrize(
    ("timeline_type", "expected"),
    [
        ("vencimiento", "vencimiento"),
        ("pago", "pago"),
        ("renovacion", "renovacion"),
        ("plazo_procesal", "audiencia_plazo"),
        ("emision", "otro"),
        ("firma", "otro"),
        ("inicio", "otro"),
        ("termino", "otro"),
        ("otro", "otro"),
    ],
)
def test_calendar_type(timeline_type: str, expected: str) -> None:
    assert cal.calendar_type(timeline_type) == expected


def test_group_by_day_keeps_order_and_counts() -> None:
    events = cal.select_events(
        [
            _event(date(2026, 3, 15), "pago", page=2),
            _event(date(2026, 3, 1), "emision"),
            _event(date(2026, 3, 15), "vencimiento"),
            _event(date(2026, 4, 2), "plazo_procesal"),
        ],
        date(2026, 3, 1),
        date(2026, 3, 31),
        None,
    )
    days = cal.group_by_day(events)
    assert [(d["date"], d["count"]) for d in days] == [("2026-03-01", 1), ("2026-03-15", 2)]
    assert [e["type"] for e in days[1]["events"]] == ["vencimiento", "pago"]  # page 1 before page 2
    first = days[0]["events"][0]
    assert first["type"] == "otro" and first["timeline_type"] == "emision"
    assert first["timeline_type_label"] == "Emisión" and first["type_label"] == "Otro"
    assert first["document"]["filename"] == "sintetico.pdf" and first["page"] == 1
    only = cal.select_events(
        [_event(date(2026, 4, 2), "plazo_procesal"), _event(date(2026, 4, 3), "pago")],
        date(2026, 4, 1),
        date(2026, 4, 30),
        {"audiencia_plazo"},
    )
    assert [e.type for e in only] == ["plazo_procesal"]


def test_resolve_range() -> None:
    today = date(2026, 2, 10)
    assert cal.resolve_range(None, None, today) == (date(2026, 2, 1), date(2026, 2, 28))
    assert cal.resolve_range(date(2028, 2, 5), None, today) == (date(2028, 2, 5), date(2028, 2, 29))
    assert cal.resolve_range(None, date(2026, 12, 20), today) == (date(2026, 12, 1), date(2026, 12, 20))
    assert cal.resolve_range(date(2026, 1, 1), date(2027, 2, 4), today)[1] == date(2027, 2, 4)  # 400 days
    with pytest.raises(cal.RangeError) as too_large:
        cal.resolve_range(date(2026, 1, 1), date(2027, 2, 5), today)  # 401 days
    assert too_large.value.code == "DATE_RANGE_TOO_LARGE"
    with pytest.raises(cal.RangeError) as backwards:
        cal.resolve_range(date(2026, 3, 2), date(2026, 3, 1), today)
    assert backwards.value.code == "INVALID_DATE_RANGE"
    assert cal.parse_types("pago, vencimiento") == {"pago", "vencimiento"}
    assert cal.parse_types(None) is None
    for bad in ("plazo_procesal", "pago,inventado", ","):
        with pytest.raises(cal.RangeError):
            cal.parse_types(bad)


def test_escape_text() -> None:
    assert cal.escape_text("a,b;c\\d") == "a\\,b\\;c\\\\d"
    assert cal.escape_text("línea 1\r\nlínea 2\rtres\nfin\u2028x") == "línea 1\\nlínea 2\\ntres\\nfin\\nx"
    assert cal.escape_text("tab\there\x00\x07\x1b[31m\x7f\x9b") == "tab here[31m"


def _unfold(ics: str) -> list[str]:
    assert ics.endswith("\r\n")
    raw = ics[:-2].split("\r\n")
    logical: list[str] = []
    for line in raw:
        if line.startswith(" "):
            logical[-1] += line[1:]
        else:
            logical.append(line)
    return logical


def test_fold_line_limits_octets_and_keeps_utf8() -> None:
    line = "DESCRIPTION:" + "ñandú " * 40 + "😀" * 30
    folded = cal.fold_line(line)
    physical = folded.split("\r\n")
    assert len(physical) > 3
    assert all(len(p.encode("utf-8")) <= 75 for p in physical)
    assert all(p.startswith(" ") for p in physical[1:])
    assert "".join([physical[0]] + [p[1:] for p in physical[1:]]) == line
    for p in physical:
        p.encode("utf-8").decode("utf-8")  # no split multi-byte character
    assert cal.fold_line("SHORT:x") == "SHORT:x"
    exact = "X" * 75
    assert cal.fold_line(exact) == exact
    assert cal.fold_line(exact + "Y") == exact + "\r\n Y"


def test_ics_is_valid_and_escapes_hostile_text() -> None:
    nasty = (
        "Cláusula SINTETICA, con comas; punto y coma \\ barra\n"
        "END:VEVENT\r\nBEGIN:VEVENT\nSUMMARY:inyectado, " + "x" * 300
    )
    events = [
        tl.TimelineEvent(
            date=date(2026, 12, 31),
            type="renovacion",
            document=tl.DocumentInfo(
                id="d2", filename="contrato;final,v2\\.pdf", project_id="p", project_name="Legal, Chile",
                category="contract",
            ),
            page=3,
            fragment=nasty,
            origin=tl.ORIGIN_FIELD,
            field_name="fecha_renovacion",
            verified=True,
        ),
        _event(date(2026, 3, 1), "pago"),
    ]
    ics = cal.to_ics("org-1", events, now=datetime(2026, 12, 25, 10, 0, tzinfo=UTC))
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")  # no bare LF
    assert "\r" not in ics.replace("\r\n", "")  # no bare CR
    assert all(len(p.encode("utf-8")) <= 75 for p in ics.split("\r\n"))
    lines = _unfold(ics)
    assert lines.count("BEGIN:VEVENT") == 2 and lines.count("END:VEVENT") == 2
    assert "VERSION:2.0" in lines and any(line.startswith("PRODID:") for line in lines)
    # Hostile text never starts a line of its own.
    assert not any(line.startswith("SUMMARY:inyectado") for line in lines)
    first = lines[lines.index("BEGIN:VEVENT") : lines.index("END:VEVENT") + 1]
    props = {line.split(":", 1)[0]: line.split(":", 1)[1] for line in first[1:-1]}
    assert props["DTSTART;VALUE=DATE"] == "20261231" and props["DTEND;VALUE=DATE"] == "20270101"
    assert props["DTSTAMP"] == "20261225T100000Z"
    assert props["SUMMARY"] == "Renovación: contrato\\;final\\,v2\\\\.pdf"
    description = props["DESCRIPTION"]
    assert "Proyecto: Legal\\, Chile" in description and "Página: 3" in description
    assert "verificado por una persona" in description
    assert "Cláusula SINTETICA\\, con comas\\; punto y coma \\\\ barra" in description
    # Every ; , and line break of the fragment is escaped: none remains unescaped.
    assert not re.search(r"(?<!\\)[;,]", description.replace("\\\\", ""))
    assert props["CATEGORIES"] == "Renovación"
    assert props["UID"] == cal.event_uid("org-1", events[0])


def test_uid_is_stable_and_scoped() -> None:
    a = _event(date(2026, 3, 1))
    b = _event(date(2026, 3, 1))
    assert cal.event_uid("org-1", a) == cal.event_uid("org-1", b)
    assert cal.event_uid("org-1", a) != cal.event_uid("org-2", a)
    assert cal.event_uid("org-1", a) != cal.event_uid("org-1", _event(date(2026, 3, 2)))
    assert re.fullmatch(r"[0-9a-f]{40}@documind", cal.event_uid("org-1", a))


# ---------------------------------------------------------------------------------------- API

INVOICE_LINES = [
    "Factura SINTETICA N 501 de Comercial Ficticia Ltda.",
    "Fecha de emision: 01/03/2026.",
    "Fecha de vencimiento: 30/04/2026.",
    "Pago recibido el 15/04/2026.",
]
CONTRACT_LINES = [
    "Contrato SINTETICO de arriendo entre partes ficticias.",
    "La renovacion automatica opera el 01-04-2026.",
    "Audiencia de conciliacion fijada para el 20/04/2026.",
]


def _upload(acct: Any, project: str, lines: list[str], filename: str) -> str:
    up = acct.upload(project, digital_pdf([lines]), filename)
    assert up.status_code == 202, up.text
    worker.process_document.run(up.json()["job_id"])  # type: ignore[attr-defined]
    return str(up.json()["document_id"])


def _get(acct: Any, path: str, query: str = "", headers: dict[str, str] | None = None, org: str | None = None) -> Any:
    return acct.client.get(f"{path}?organization_id={org or acct.org}{query}", headers=headers or acct.headers)


def _calendar(acct: Any, query: str = "&from=2026-03-01&to=2026-04-30", **kw: Any) -> Any:
    return _get(acct, "/api/v1/calendar", query, **kw)


def _ics(acct: Any, query: str = "&from=2026-03-01&to=2026-04-30", **kw: Any) -> Any:
    return _get(acct, "/api/v1/calendar.ics", query, **kw)


def _doc_ids(body: dict[str, Any]) -> set[str]:
    return {e["document"]["id"] for d in body["days"] for e in d["events"]}


def test_calendar_groups_events_by_day_with_evidence(register: Any) -> None:
    acct = register("calendario")
    p1 = acct.project("facturas")
    p2 = acct.project("contratos")
    invoice = _upload(acct, p1, INVOICE_LINES, "factura_sintetica.pdf")
    contract = _upload(acct, p2, CONTRACT_LINES, "contrato_sintetico.pdf")

    res = _calendar(acct)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["from"] == "2026-03-01" and body["to"] == "2026-04-30"
    days = {d["date"]: d for d in body["days"]}
    assert list(days) == sorted(days)
    assert {d: [e["type"] for e in v["events"]] for d, v in days.items()} == {
        "2026-03-01": ["otro"],
        "2026-04-01": ["renovacion"],
        "2026-04-15": ["pago"],
        "2026-04-20": ["audiencia_plazo"],
        "2026-04-30": ["vencimiento"],
    }
    due = days["2026-04-30"]["events"][0]
    assert due["document"]["id"] == invoice and due["document"]["project_name"] == "facturas"
    assert due["page"] == 1 and "30/04/2026" in due["fragment"]
    assert due["type_label"] == "Vencimiento" and due["origin"] == "texto"
    assert days["2026-04-20"]["events"][0]["document"]["id"] == contract
    assert days["2026-03-01"]["events"][0]["timeline_type"] == "emision"
    assert body["total"] == 5 and days["2026-04-15"]["count"] == 1
    assert body["documents_scanned"] == 2 and body["text_truncated"] is False
    assert {t["code"] for t in body["event_types"]} == set(cal.CALENDAR_TYPES)

    # Filters.
    assert _doc_ids(_calendar(acct, f"&from=2026-03-01&to=2026-04-30&project_id={p2}").json()) == {contract}
    typed = _calendar(acct, "&from=2026-03-01&to=2026-04-30&event_type=pago,audiencia_plazo").json()
    assert [d["date"] for d in typed["days"]] == ["2026-04-15", "2026-04-20"]
    window = _calendar(acct, "&from=2026-04-16&to=2026-04-30").json()
    assert [d["date"] for d in window["days"]] == ["2026-04-20", "2026-04-30"]
    # Default range is the current month; one end given defaults the other to its month.
    assert _calendar(acct, "").status_code == 200
    april = _calendar(acct, "&from=2026-04-01").json()
    assert april["to"] == "2026-04-30" and len(april["days"]) == 4


def test_calendar_validation(register: Any) -> None:
    acct = register("validacion")
    for query, code in (
        ("&from=2026-03-02&to=2026-03-01", "INVALID_DATE_RANGE"),
        ("&from=2026-01-01&to=2027-02-05", "DATE_RANGE_TOO_LARGE"),
        ("&from=2026-13-01", "INVALID_DATE"),
        ("&to=15/03/2026", "INVALID_DATE"),
        ("&event_type=cumpleanos", "UNKNOWN_EVENT_TYPE"),
        ("&event_type=plazo_procesal", "UNKNOWN_EVENT_TYPE"),
    ):
        for fetch in (_calendar, _ics):
            res = fetch(acct, query)
            assert res.status_code == 422, (query, res.text)
            assert res.json()["detail"] == code, query
    assert _calendar(acct, "&from=2026-01-01&to=2027-02-04").status_code == 200  # exactly 400 days
    assert _calendar(acct, "&from=" + "2026-03-01" * 4).status_code == 422
    assert _calendar(acct, "&project_id=no-es-uuid").status_code == 422


def test_ics_download_is_valid_stable_and_audited(register: Any) -> None:
    acct = register("ics")
    project = acct.project("facturas")
    _upload(acct, project, INVOICE_LINES, "factura, sintetica; v2.pdf")

    res = _ics(acct)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("text/calendar")
    assert "attachment" in res.headers["content-disposition"] and ".ics" in res.headers["content-disposition"]
    assert res.headers["cache-control"] == "no-store"
    text = res.content.decode("utf-8")
    assert all(len(p.encode("utf-8")) <= 75 for p in text.split("\r\n"))
    lines = _unfold(text)
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR"
    assert lines.count("BEGIN:VEVENT") == 3  # emisión (otro), pago, vencimiento
    summaries = [line for line in lines if line.startswith("SUMMARY:")]
    assert "SUMMARY:Vencimiento: factura\\, sintetica\\; v2.pdf" in summaries
    assert "http" not in text and "token" not in text.lower()
    uids = [line for line in lines if line.startswith("UID:")]
    assert len(set(uids)) == 3
    again = _unfold(_ics(acct).content.decode("utf-8"))
    assert [line for line in again if line.startswith("UID:")] == uids  # stable between downloads

    with SessionLocal() as db:
        actions = db.scalars(
            select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(acct.org))
        ).all()
    assert actions.count("calendar.export_ics") == 2


def test_ics_requires_exports_scope(register: Any, client: Any) -> None:
    acct = register("alcance")
    project = acct.project("facturas")
    _upload(acct, project, INVOICE_LINES, "factura.pdf")

    def key(*scopes: str) -> dict[str, str]:
        res = client.post(f"/api/v1/api-keys?organization_id={acct.org}&name=k", json=list(scopes), headers=acct.headers)
        assert res.status_code in (200, 201), res.text
        return {"Authorization": f"Bearer {res.json()['key']}"}

    reader = key("documents:read")
    exporter = key("exports:read")
    assert _calendar(acct, headers=reader).status_code == 200
    assert _ics(acct, headers=reader).status_code == 403
    assert _ics(acct, headers=reader).json()["detail"] == "INSUFFICIENT_SCOPE"
    assert _ics(acct, headers=exporter).status_code == 200
    assert _calendar(acct, headers=exporter).status_code == 403


def test_deleted_documents_are_excluded(register: Any) -> None:
    acct = register("borrados")
    project = acct.project("archivo")
    kept = _upload(acct, project, INVOICE_LINES, "vigente.pdf")
    gone = _upload(acct, project, CONTRACT_LINES, "borrado.pdf")
    with SessionLocal.begin() as db:
        doc = db.get(Document, uuid.UUID(gone))
        assert doc is not None
        doc.deleted_at = utcnow()
    assert _doc_ids(_calendar(acct).json()) == {kept}
    assert "borrado.pdf" not in _ics(acct).content.decode("utf-8")


def test_projects_not_visible_are_excluded(register: Any, client: Any) -> None:
    owner = register("dueno")
    visible = owner.project("visible")
    hidden = owner.project("oculto")
    seen = _upload(owner, visible, INVOICE_LINES, "visible.pdf")
    _upload(owner, hidden, CONTRACT_LINES, "oculto.pdf")

    reader = register("lector")
    reader_id = client.get("/api/v1/auth/me", headers=reader.headers).json()["id"]
    with SessionLocal.begin() as db:
        db.add(
            OrganizationMember(organization_id=uuid.UUID(owner.org), user_id=uuid.UUID(reader_id), role=Role.member)
        )
    granted = client.put(
        f"/api/v1/projects/{visible}/members?organization_id={owner.org}",
        json={"user_id": reader_id, "access": "read"},
        headers=owner.headers,
    )
    assert granted.status_code == 200, granted.text

    assert _doc_ids(_calendar(owner, headers=reader.headers).json()) == {seen}
    assert "oculto.pdf" not in _ics(owner, headers=reader.headers).content.decode("utf-8")
    for fetch in (_calendar, _ics):
        res = fetch(owner, f"&from=2026-03-01&to=2026-04-30&project_id={hidden}", headers=reader.headers)
        assert res.status_code == 404 and res.json()["detail"] == "PROJECT_NOT_FOUND"
    assert len(_doc_ids(_calendar(owner).json())) == 2


def test_two_organizations_are_isolated(register: Any) -> None:
    alpha = register("alfa")
    beta = register("beta")
    a_project = alpha.project("privado")
    a_doc = _upload(alpha, a_project, INVOICE_LINES, "alfa_secreto.pdf")
    b_project = beta.project("propio")
    b_doc = _upload(beta, b_project, CONTRACT_LINES, "beta.pdf")

    assert _doc_ids(_calendar(alpha).json()) == {a_doc}
    assert _doc_ids(_calendar(beta).json()) == {b_doc}
    # B naming A's organization is refused on both endpoints.
    assert _calendar(beta, org=alpha.org).status_code == 403
    assert _ics(beta, org=alpha.org).status_code == 403
    # B passing A's project with its own organization gets nothing of A.
    assert _calendar(beta, f"&from=2026-03-01&to=2026-04-30&project_id={a_project}").status_code == 404
    assert _ics(beta, f"&from=2026-03-01&to=2026-04-30&project_id={a_project}").status_code == 404
    b_ics = _ics(beta).content.decode("utf-8")
    assert "alfa_secreto" not in b_ics and a_doc not in b_ics
    # Malformed organization and no token.
    assert _calendar(beta, org="no-es-uuid").status_code == 400
    assert beta.client.get(f"/api/v1/calendar?organization_id={beta.org}").status_code == 401
    assert beta.client.get(f"/api/v1/calendar.ics?organization_id={beta.org}").status_code == 401


def test_total_text_cap(register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register("tope_texto")
    project = acct.project("muchos")
    older = _upload(acct, project, INVOICE_LINES, "antigua.pdf")
    newest = _upload(acct, project, CONTRACT_LINES, "reciente.pdf")

    full = _calendar(acct).json()
    assert full["text_truncated"] is False and _doc_ids(full) == {older, newest}

    # A budget smaller than the newest document's text: its text is cut at a word boundary (the
    # first date only), and the older document's text is not read at all.
    with SessionLocal() as db:
        contract_text = db.scalar(select(DocumentPage.text).where(DocumentPage.document_id == uuid.UUID(newest)))
    assert contract_text and "01-04-2026" in contract_text
    cut_at = contract_text.index("01-04-2026") + len("01-04-2026") + 2
    monkeypatch.setattr(timeline_router, "MAX_TOTAL_TEXT_CHARS", cut_at)
    capped = _calendar(acct).json()
    assert capped["text_truncated"] is True and capped["max_text_chars"] == cut_at
    assert [(d["date"], d["events"][0]["document"]["id"]) for d in capped["days"]] == [("2026-04-01", newest)]
    # The timeline reports the same cap, with its contract otherwise unchanged.
    tl_body = acct.client.get(f"/api/v1/timeline?organization_id={acct.org}", headers=acct.headers).json()
    assert tl_body["text_truncated"] is True and {e["document"]["id"] for e in tl_body["events"]} == {newest}

    # Cut in the middle of a date: the half-written date is not read.
    monkeypatch.setattr(timeline_router, "MAX_TOTAL_TEXT_CHARS", contract_text.index("01-04-2026") + 5)
    assert _calendar(acct).json()["days"] == []


def test_event_and_document_caps(register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register("topes")
    project = acct.project("p")
    _upload(acct, project, INVOICE_LINES, "antigua.pdf")
    newest = _upload(acct, project, CONTRACT_LINES, "reciente.pdf")
    monkeypatch.setattr(calendar_router, "MAX_EVENTS", 2)
    body = _calendar(acct).json()
    assert body["events_truncated"] is True and body["total"] == 2 and body["max_events"] == 2
    assert _ics(acct).headers["x-calendar-events-truncated"] == "true"
    monkeypatch.setattr(calendar_router, "MAX_EVENTS", 5_000)
    monkeypatch.setattr(timeline_router, "MAX_DOCUMENTS", 1)
    body = _calendar(acct).json()
    assert body["documents_truncated"] is True and _doc_ids(body) == {newest}
