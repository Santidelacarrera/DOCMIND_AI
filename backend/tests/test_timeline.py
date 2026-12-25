"""DocuMind 2.0, module M5: documentary timeline.

Synthetic test data only (invented companies, dates and amounts, marked "SINTETICO"). Covers the
date parser, the Spanish type rules, deduplication of field and text dates, human corrections,
filters, deleted documents, project visibility and isolation between two organizations.
"""

import uuid
from datetime import date
from typing import Any

import pytest
from sqlalchemy import select

from app import timeline as tl
from app import worker
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.models import (
    Document,
    ExtractionField,
    ExtractionRun,
    OrganizationMember,
    Role,
    RunStatus,
    utcnow,
)
from app.routers import timeline as timeline_router

# ------------------------------------------------------------------------------------- parser


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-03-15", date(2026, 3, 15)),
        (" 2026-03-15 ", date(2026, 3, 15)),
        ("2026-03-15T10:30:00Z", date(2026, 3, 15)),
        ("2026-03-15 10:30", date(2026, 3, 15)),
        ("15-03-2026", date(2026, 3, 15)),
        ("15/03/2026", date(2026, 3, 15)),
        ("15.03.2026", date(2026, 3, 15)),
        ("5/3/2026", date(2026, 3, 5)),
        ("15 de marzo de 2026", date(2026, 3, 15)),
        ("15 DE MARZO DE 2026", date(2026, 3, 15)),
        ("1° de febrero de 2027", date(2027, 2, 1)),
        ("3 de septiembre del año 2026", date(2026, 9, 3)),
        ("3 de setiembre de 2026", date(2026, 9, 3)),
        ("15 mar. 2026", date(2026, 3, 15)),
        ("29 de febrero de 2028", date(2028, 2, 29)),
        ("15 March 2026", date(2026, 3, 15)),
    ],
)
def test_parse_date_accepts_complete_dates(raw: str, expected: date) -> None:
    assert tl.parse_date(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        20260315,
        15.3,
        {"date": "2026-03-15"},
        "",
        "marzo de 2026",  # no day: never guessed
        "15 de marzo",  # no year: never guessed
        "15/03",  # no year
        "15/03/26",  # two-digit year: century not invented
        "31/02/2026",  # impossible day
        "29 de febrero de 2026",  # 2026 is not a leap year
        "2026-13-01",
        "2026-3-5",  # ISO needs two digits
        "15/03-2026",  # mixed separators
        "15 de brumario de 2026",  # unknown month
        "0026-01-01",  # outside 1900-2199
        "15/03/2300",
        "Santiago, 15/03/2026",  # a date inside other text is not a date value
        "2026-03-15 y 2026-04-15",
        "x" * 200,
    ],
)
def test_parse_date_rejects_incomplete_or_invalid(raw: Any) -> None:
    assert tl.parse_date(raw) is None


# ------------------------------------------------------------------------------- event types


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("fecha_emision", "emision"),
        ("FchEmis", "emision"),
        ("issue_date", "emision"),
        ("fecha_vencimiento", "vencimiento"),
        ("dueDate", "vencimiento"),
        ("FchVenc", "vencimiento"),
        ("expiration_date", "vencimiento"),
        ("payment_due_date", "vencimiento"),  # priority: vencimiento over pago
        ("fecha_pago", "pago"),
        ("plazo_pago", "pago"),  # "plazo" is weak
        ("fecha_firma", "firma"),
        ("signature_date", "firma"),
        ("effective_date", "inicio"),
        ("fecha_vigencia", "inicio"),
        ("start_date", "inicio"),
        ("fin_vigencia", "termino"),  # "vigencia" is weak, "fin" decides
        ("vigencia_hasta", "termino"),
        ("end_date", "termino"),
        ("fecha_renovacion", "renovacion"),
        ("renewal_date", "renovacion"),
        ("fecha_audiencia", "plazo_procesal"),
        ("date", "otro"),
        ("fecha", "otro"),
    ],
)
def test_type_from_field_name(name: str, expected: str) -> None:
    assert tl.type_from_field_name(name) == expected


@pytest.mark.parametrize(
    ("text", "date_text", "expected"),
    [
        ("Fecha de emisión: 01/03/2026. Vence: 31/03/2026.", "01/03/2026", "emision"),
        ("Fecha de emisión: 01/03/2026. Vence: 31/03/2026.", "31/03/2026", "vencimiento"),
        ("Vigente desde el 01/03/2026 hasta el 28/02/2027", "01/03/2026", "inicio"),
        ("Vigente desde el 01/03/2026 hasta el 28/02/2027", "28/02/2027", "termino"),
        ("Fecha de vencimiento del pago: 30/04/2026", "30/04/2026", "vencimiento"),
        ("Pagado el 15 de marzo de 2026 mediante transferencia", "15 de marzo de 2026", "pago"),
        ("Contrato firmado el 1 de marzo de 2026 con vigencia anual", "1 de marzo de 2026", "firma"),
        ("Audiencia de conciliación fijada para el 15/03/2026", "15/03/2026", "plazo_procesal"),
        ("La renovación automática opera el 01-01-2027", "01-01-2027", "renovacion"),
        ("Santiago, 15/03/2026 (fecha de emisión)", "15/03/2026", "emision"),
        ("fin de vigencia: 15/03/2026", "15/03/2026", "termino"),
        ("Santiago, 15/03/2026. Señores Comercial SINTETICO", "15/03/2026", "otro"),
        # A keyword that belongs to another date is not borrowed.
        ("Emitida 01/02/2026 y recibida 05/02/2026", "05/02/2026", "otro"),
    ],
)
def test_type_from_context(text: str, date_text: str, expected: str) -> None:
    start = text.index(date_text)
    assert tl.type_from_context(text, start, start + len(date_text)) == expected


# ------------------------------------------------------------------------------ dedup (unit)

DOC = tl.DocumentInfo(id="d1", filename="sintetico.pdf", project_id="p1", project_name="Casos", category="invoice")


def _field(name: str, value: Any, **kw: Any) -> tl.FieldInput:
    base: dict[str, Any] = {
        "page": 1,
        "source_text": f"{name}: {value}",
        "confidence": 0.9,
        "manually_verified": False,
        "evidence_status": "exact",
    }
    base.update(kw)
    return tl.FieldInput(name=name, value=value, **base)


def test_field_and_text_date_are_one_event() -> None:
    pages = ["Factura SINTETICA. Fecha de vencimiento: 30/04/2026. Emitida el 01/04/2026."]
    events = tl.document_events(DOC, [_field("fecha_vencimiento", "2026-04-30")], pages)
    by_date = {(e.date, e.origin) for e in events}
    assert (date(2026, 4, 30), tl.ORIGIN_FIELD) in by_date
    assert (date(2026, 4, 30), tl.ORIGIN_TEXT) not in by_date  # deduplicated
    assert (date(2026, 4, 1), tl.ORIGIN_TEXT) in by_date  # only in the text: kept
    field_event = next(e for e in events if e.origin == tl.ORIGIN_FIELD)
    assert field_event.also_in_text and field_event.text_pages == [1]
    assert field_event.to_dict()["type"] == "vencimiento"


def test_same_text_date_twice_in_one_document_is_listed_once() -> None:
    pages = ["Vence el 30/04/2026.", "Recuerde: vence el 30-04-2026."]
    events = tl.document_events(DOC, [], pages)
    assert [(e.date, e.type, e.page) for e in events] == [(date(2026, 4, 30), "vencimiento", 1)]


def test_unverified_field_without_evidence_is_not_an_event() -> None:
    fields = [
        _field("fecha_pago", "2026-05-10", evidence_status="not_found"),
        _field("fecha_firma", "2026-05-11", page=None, source_text=None),
        _field("fecha_inicio", "2026-05-12", evidence_status="not_found", manually_verified=True),
        _field("monto", 15000),
        _field("fecha_emision", "no es fecha"),
    ]
    events = tl.document_events(DOC, fields, [])
    assert [(e.field_name, e.verified) for e in events] == [("fecha_inicio", True)]


def test_generic_field_name_reads_the_snippet() -> None:
    fields = [_field("date", "2026-03-15", source_text="Fecha de pago: 15/03/2026")]
    (event,) = tl.document_events(DOC, fields, [])
    assert event.type == "pago"


def test_filter_and_sort() -> None:
    events = tl.document_events(
        DOC, [], ["Emitida el 01/03/2026. Vence el 31/03/2026. Pago recibido el 15/03/2026."]
    )
    ordered = tl.sort_events(events)
    assert [e.date for e in ordered] == [date(2026, 3, 1), date(2026, 3, 15), date(2026, 3, 31)]
    assert [e.type for e in ordered] == ["emision", "pago", "vencimiento"]
    window = tl.filter_events(ordered, date_from=date(2026, 3, 2), date_to=date(2026, 3, 31))
    assert [e.type for e in window] == ["pago", "vencimiento"]
    assert [e.type for e in tl.filter_events(ordered, types={"emision"})] == ["emision"]


# ---------------------------------------------------------------------------------- API

INVOICE_LINES = [
    "Factura SINTETICA N 501 de Comercial Ficticia Ltda.",
    "Fecha de emision: 01/03/2026.",
    "Fecha de vencimiento: 30/04/2026.",
    "Total a pagar: 15.000 CLP.",
]
CONTRACT_LINES = [
    "Contrato SINTETICO de arriendo entre partes ficticias.",
    "Firmado el 10 de enero de 2026 en Santiago.",
    "Vigente desde el 01/02/2026 hasta el 31/01/2027.",
]


def _upload(acct: Any, project: str, lines: list[str], filename: str) -> str:
    up = acct.upload(project, digital_pdf([lines]), filename)
    assert up.status_code == 202, up.text
    worker.process_document.run(up.json()["job_id"])  # type: ignore[attr-defined]
    return str(up.json()["document_id"])


def _add_field(doc_id: str, name: str, value: str, snippet: str, evidence: str = "exact") -> str:
    """Add a date field to the document's latest completed run, as the extractor would have."""
    with SessionLocal.begin() as db:
        run = db.scalar(
            select(ExtractionRun)
            .where(ExtractionRun.document_id == uuid.UUID(doc_id), ExtractionRun.status == RunStatus.completed)
            .order_by(ExtractionRun.created_at.desc())
        )
        assert run is not None
        row = ExtractionField(
            extraction_run_id=run.id,
            name=name,
            original_value=value,
            value=value,
            confidence=0.88,
            page_number=1,
            source_text=snippet,
            evidence_status=evidence,
        )
        db.add(row)
        db.flush()
        return str(row.id)


def _timeline(acct: Any, query: str = "", headers: dict[str, str] | None = None, org: str | None = None) -> Any:
    return acct.client.get(
        f"/api/v1/timeline?organization_id={org or acct.org}{query}", headers=headers or acct.headers
    )


def test_timeline_endpoint_fields_text_dedup_and_correction(register: Any) -> None:
    acct = register("linea")
    project = acct.project("contabilidad")
    doc_id = _upload(acct, project, INVOICE_LINES, "factura_sintetica.pdf")
    field_id = _add_field(doc_id, "fecha_vencimiento", "2026-04-30", "Fecha de vencimiento: 30/04/2026.")

    res = _timeline(acct)
    assert res.status_code == 200, res.text
    body = res.json()
    events = body["events"]
    assert [e["date"] for e in events] == ["2026-03-01", "2026-04-30"]
    emision, vencimiento = events
    assert emision["type"] == "emision" and emision["origin"] == "texto" and emision["page"] == 1
    assert "01/03/2026" in emision["fragment"]
    assert emision["document"]["id"] == doc_id
    assert emision["document"]["project_name"] == "contabilidad"
    assert emision["document"]["category"] == "invoice"
    assert vencimiento["origin"] == "campo_extraido" and vencimiento["field_name"] == "fecha_vencimiento"
    assert vencimiento["type"] == "vencimiento" and vencimiento["verified"] is False
    assert vencimiento["also_in_text"] is True  # the text mention was folded into the field event
    assert vencimiento["confidence"] == pytest.approx(0.88)
    assert body["total"] == 2 and body["documents_scanned"] == 1 and body["documents_truncated"] is False
    assert {t["code"] for t in body["event_types"]} == set(tl.EVENT_TYPES)
    # The mock extractor's own fields (names, numbers) are not dates and give no events.
    assert all(e["field_name"] in (None, "fecha_vencimiento") for e in events)

    # A person corrects the due date: the event moves and is marked verified.
    fixed = acct.client.patch(
        f"/api/v1/extraction-fields/{field_id}?organization_id={acct.org}&reason=prorroga",
        json="2026-05-31",
        headers=acct.headers,
    )
    assert fixed.status_code == 200, fixed.text
    after = _timeline(acct).json()["events"]
    field_events = [e for e in after if e["origin"] == "campo_extraido"]
    assert [(e["date"], e["verified"]) for e in field_events] == [("2026-05-31", True)]
    # The old date is still literally in the text, so it stays as a text event (never as the field).
    assert ("2026-04-30", "texto") in {(e["date"], e["origin"]) for e in after}


def test_timeline_filters_and_validation(register: Any) -> None:
    acct = register("filtros")
    p1 = acct.project("facturas")
    p2 = acct.project("contratos")
    invoice = _upload(acct, p1, INVOICE_LINES, "factura.pdf")
    contract = _upload(acct, p2, CONTRACT_LINES, "contrato.pdf")

    all_events = _timeline(acct).json()["events"]
    assert {e["document"]["id"] for e in all_events} == {invoice, contract}
    assert [e["date"] for e in all_events] == sorted(e["date"] for e in all_events)
    contract_types = {e["date"]: e["type"] for e in all_events if e["document"]["id"] == contract}
    assert contract_types == {"2026-01-10": "firma", "2026-02-01": "inicio", "2027-01-31": "termino"}

    def ids(query: str) -> set[str]:
        res = _timeline(acct, query)
        assert res.status_code == 200, res.text
        return {e["document"]["id"] for e in res.json()["events"]}

    assert ids(f"&project_id={p2}") == {contract}
    assert ids("&category=invoice") == {invoice}
    assert ids(f"&document_ids={invoice}") == {invoice}
    assert ids(f"&document_ids={invoice},{contract}") == {invoice, contract}
    assert ids(f"&document_ids={invoice}&document_ids={contract}") == {invoice, contract}

    window = _timeline(acct, "&date_from=2026-02-01&date_to=2026-03-31").json()["events"]
    assert [e["date"] for e in window] == ["2026-02-01", "2026-03-01"]
    typed = _timeline(acct, "&event_type=firma,termino").json()["events"]
    assert [(e["date"], e["type"]) for e in typed] == [("2026-01-10", "firma"), ("2027-01-31", "termino")]

    # Pagination.
    first = _timeline(acct, "&limit=2").json()
    second = _timeline(acct, "&limit=2&offset=2").json()
    assert first["has_more"] is True and len(first["events"]) == 2
    assert [e["id"] for e in first["events"] + second["events"]] == [e["id"] for e in all_events[:4]]

    for query, code in (
        ("&date_from=2026-13-01", "INVALID_DATE"),
        ("&date_to=15/03/2026", "INVALID_DATE"),
        ("&date_from=" + "2026-03-01" * 20, "INVALID_DATE"),
        ("&date_from=2026-04-01&date_to=2026-03-01", "INVALID_DATE_RANGE"),
        ("&event_type=cumpleanos", "UNKNOWN_EVENT_TYPE"),
        ("&event_type=firma,inventado", "UNKNOWN_EVENT_TYPE"),
        ("&document_ids=no-es-uuid", "INVALID_DOCUMENT_ID"),
        ("&document_ids=" + ",".join(str(uuid.uuid4()) for _ in range(101)), "TOO_MANY_DOCUMENT_IDS"),
    ):
        res = _timeline(acct, query)
        assert res.status_code == 422, (query, res.text)
        assert res.json()["detail"] == code, query
    assert _timeline(acct, "&limit=0").status_code == 422
    assert _timeline(acct, "&limit=501").status_code == 422


def test_timeline_document_cap_is_reported(register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register("tope")
    project = acct.project("muchos")
    _upload(acct, project, INVOICE_LINES, "antigua.pdf")
    newest = _upload(acct, project, CONTRACT_LINES, "reciente.pdf")
    monkeypatch.setattr(timeline_router, "MAX_DOCUMENTS", 1)
    body = _timeline(acct).json()
    assert body["documents_scanned"] == 1 and body["documents_truncated"] is True and body["max_documents"] == 1
    assert {e["document"]["id"] for e in body["events"]} == {newest}


def test_deleted_documents_are_excluded(register: Any) -> None:
    acct = register("borrados")
    project = acct.project("archivo")
    kept = _upload(acct, project, INVOICE_LINES, "vigente.pdf")
    gone = _upload(acct, project, CONTRACT_LINES, "borrado.pdf")
    # Soft-delete only (pages kept), so the deleted_at filter itself is what hides it.
    with SessionLocal.begin() as db:
        doc = db.get(Document, uuid.UUID(gone))
        assert doc is not None
        doc.deleted_at = utcnow()
    body = _timeline(acct).json()
    assert {e["document"]["id"] for e in body["events"]} == {kept}
    assert _timeline(acct, f"&document_ids={gone}").json()["events"] == []

    # The real delete endpoint too.
    res = acct.client.delete(f"/api/v1/documents/{kept}?organization_id={acct.org}&confirm=true", headers=acct.headers)
    assert res.status_code == 204, res.text
    assert _timeline(acct).json()["events"] == []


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

    body = _timeline(owner, headers=reader.headers).json()
    assert body["events"] and {e["document"]["id"] for e in body["events"]} == {seen}
    assert _timeline(owner, f"&project_id={hidden}", headers=reader.headers).status_code == 404
    assert _timeline(owner, f"&project_id={hidden}", headers=reader.headers).json()["detail"] == "PROJECT_NOT_FOUND"
    # The owner sees both projects.
    assert len({e["document"]["id"] for e in _timeline(owner).json()["events"]}) == 2


def test_two_organizations_are_isolated(register: Any) -> None:
    alpha = register("alfa")
    beta = register("beta")
    a_project = alpha.project("privado")
    a_doc = _upload(alpha, a_project, INVOICE_LINES, "alfa.pdf")
    _add_field(a_doc, "fecha_vencimiento", "2026-04-30", "Fecha de vencimiento: 30/04/2026.")
    b_project = beta.project("propio")
    b_doc = _upload(beta, b_project, CONTRACT_LINES, "beta.pdf")

    # Each organization sees only its own events.
    assert {e["document"]["id"] for e in _timeline(alpha).json()["events"]} == {a_doc}
    assert {e["document"]["id"] for e in _timeline(beta).json()["events"]} == {b_doc}
    # B asking with A's organization id is refused.
    assert _timeline(beta, org=alpha.org).status_code in (403, 404)
    # B passing A's document or project ids with its own organization gets nothing of A.
    assert _timeline(beta, f"&document_ids={a_doc}").json()["events"] == []
    assert _timeline(beta, f"&project_id={a_project}").status_code == 404
    # Malformed organization id.
    assert _timeline(beta, org="no-es-uuid").status_code == 400
    # No token at all.
    assert beta.client.get(f"/api/v1/timeline?organization_id={beta.org}").status_code == 401
