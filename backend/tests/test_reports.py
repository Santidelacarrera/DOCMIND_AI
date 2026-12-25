"""Module M7 (DocuMind 2.0): reports built only from stored data, each row backed by its document.

Synthetic documents only (generated with app.evaluation.pdfgen); every name and figure is invented.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from datetime import date
from decimal import Decimal
from typing import Any
from xml.etree import ElementTree

from pypdf import PdfReader
from sqlalchemy import select

from app import worker
from app.core import settings
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.models import AuditLog, Document, ExtractionField, ExtractionRun, OrganizationMember, Role

CUTOFF = "2026-12-25"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _process(acc: Any, project: str, pages: list[list[str]], filename: str) -> str:
    res = acc.upload(project, digital_pdf(pages), filename)
    assert res.status_code == 202, res.text
    body = res.json()
    worker.process_document.run(body["job_id"])  # type: ignore[attr-defined]
    return str(body["document_id"])


def _invoice(acc: Any, project: str, tag: str, extra: list[str] | None = None) -> str:
    """A synthetic invoice whose text holds the values the mock extractor returns."""
    lines = [
        f"FACTURA SINTETICA {tag} (documento de prueba)",
        "Numero de factura: TEST-001",
        "Cliente: Juan Pérez",
        "Total a pagar: 15000",
        *(extra or []),
    ]
    return _process(acc, project, [lines], f"factura-{tag}.pdf")


def _report(acc: Any, body: dict[str, Any], org: str | None = None, headers: dict[str, str] | None = None) -> Any:
    return acc.client.post(
        f"/api/v1/reports?organization_id={org or acc.org}",
        json={"cutoff_date": CUTOFF, **body},
        headers=headers or acc.headers,
    )


def _section(report: dict[str, Any], section_id: str) -> dict[str, Any]:
    return next(s for s in report["sections"] if s["id"] == section_id)


def _items(section: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for block in section["blocks"] if block["type"] == "table" for item in block["items"]]


def _set_fields(document_id: str, fields: dict[str, dict[str, Any]]) -> None:
    """Add or replace fields of the document's latest run (synthetic extraction results)."""
    with SessionLocal.begin() as db:
        run = db.scalar(
            select(ExtractionRun).where(ExtractionRun.document_id == uuid.UUID(document_id))
            .order_by(ExtractionRun.created_at.desc())
        )
        assert run is not None
        for name, attrs in fields.items():
            row = db.scalar(select(ExtractionField).where(
                ExtractionField.extraction_run_id == run.id, ExtractionField.name == name))
            if row is None:
                row = ExtractionField(extraction_run_id=run.id, name=name, original_value=attrs.get("value"))
                db.add(row)
            for key, value in attrs.items():
                setattr(row, key, value)


# ---------------------------------------------------------------- catalog and templates


def test_templates_catalog_lists_every_template_and_section(client, register):
    acc = register("cat")
    res = client.get(f"/api/v1/reports/templates?organization_id={acc.org}", headers=acc.headers)
    assert res.status_code == 200, res.text
    catalog = {t["id"]: [s["id"] for s in t["sections"]] for t in res.json()}
    assert catalog == {
        "ejecutivo": ["alcance", "categorias", "procesamiento", "campos_clave"],
        "vencimientos": ["proximos", "vencidos", "posteriores", "no_interpretadas"],
        "financiero": ["montos", "totales"],
        "auditoria": ["resumen", "campos", "correcciones", "pendientes"],
    }
    outsider = register("cat-outsider")
    denied = client.get(f"/api/v1/reports/templates?organization_id={acc.org}", headers=outsider.headers)
    assert denied.status_code in (403, 404)


def test_executive_report_cites_documents_pages_and_fragments(client, register):
    acc = register("exec")
    project = acc.project("Facturas")
    doc_a = _invoice(acc, project, "A")
    pending = acc.upload(project, digital_pdf([["FACTURA SINTETICA B sin procesar"]]), "pendiente.pdf")
    assert pending.status_code == 202
    res = _report(acc, {"template": "ejecutivo", "project_id": project, "title": "Informe mensual"})
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["title"] == "Informe mensual"
    assert report["scope"]["kind"] == "project" and report["scope"]["documents"] == 2
    alcance = _items(_section(report, "alcance"))
    assert {i["documento"] for i in alcance} == {"factura-A.pdf", "pendiente.pdf"}
    assert {i["estado"] for i in alcance} == {"Completado", "En cola"}
    procesamiento = _section(report, "procesamiento")
    unfinished = [i for i in _items(procesamiento) if "codigo" in i]
    assert [i["documento"] for i in unfinished] == ["pendiente.pdf"]
    categorias = _items(_section(report, "categorias"))
    assert sum(i["cantidad"] for i in categorias) == 2
    campos = _items(_section(report, "campos_clave"))
    customer = next(i for i in campos if i["campo"] == "customer_name")
    assert customer["document_id"] == doc_a
    assert customer["valor"] == "Juan Pérez"
    assert customer["pagina"] == 1
    assert "Juan Pérez" in customer["fragmento"]
    assert customer["verificacion"] == "Automático, con evidencia en el texto"
    # Every field row names its document; none is invented for the unprocessed one.
    assert {i["documento"] for i in campos} == {"factura-A.pdf"}


def test_deadlines_report_orders_dates_by_window_with_literal_evidence(client, register):
    acc = register("venc")
    project = acc.project("Contratos")
    doc = _process(acc, project, [
        ["CONTRATO SINTETICO DE PRUEBA", "Fecha de emisión: 01/12/2026", "Fecha de vencimiento: 10/01/2027"],
        ["Pago de la segunda cuota: 15 de marzo de 2027", "Término del contrato: 2027-09-30",
         "La póliza vence el 01/11/2026"],
    ], "contrato.pdf")
    _set_fields(doc, {
        "payment_date": {"value": "2027-02-01", "page_number": 2, "source_text": "cuota: 01/02/2027",
                         "evidence_status": "normalized", "confidence": 0.9},
        "due_date": {"value": "31/02/2027", "page_number": 1, "source_text": "vence 31/02/2027",
                     "evidence_status": "exact", "confidence": 0.9},
    })
    res = _report(acc, {"template": "vencimientos", "document_ids": [doc]})
    assert res.status_code == 200, res.text
    report = res.json()
    proximos = _items(_section(report, "proximos"))
    assert [(i["fecha"], i["ventana"], i["tipo"]) for i in proximos] == [
        ("2027-01-10", "0 a 30 días", "Vencimiento"),
        ("2027-02-01", "31 a 60 días", "Pago"),
        ("2027-03-15", "61 a 90 días", "Pago"),
    ]
    from_field = proximos[1]
    assert from_field["origen"] == "Campo extraído «payment_date»"
    assert from_field["verificacion"] == "Automático, con evidencia en el texto"
    assert from_field["pagina"] == 2 and from_field["fragmento"] == "cuota: 01/02/2027"
    from_text = proximos[0]
    assert from_text["origen"] == "Texto del documento" and from_text["pagina"] == 1
    assert "10/01/2027" in from_text["fragmento"] and from_text["dias"] == 16
    assert [i["fecha"] for i in _items(_section(report, "vencidos"))] == ["2026-11-01"]
    assert [i["fecha"] for i in _items(_section(report, "posteriores"))] == ["2027-09-30"]
    # The issue date has no deadline keyword before it: it is not reported as a deadline.
    every = [i.get("fecha") for s in report["sections"] for i in _items(s)]
    assert "2026-12-01" not in every
    unreadable = _items(_section(report, "no_interpretadas"))
    assert [(i["campo"], i["valor"]) for i in unreadable] == [("due_date", "31/02/2027")]
    summary = _section(report, "proximos")["blocks"][0]["text"]
    assert "1 en 0 a 30 días, 1 en 31 a 60 días y 1 en 61 a 90 días" in summary


def test_financial_report_totals_per_currency_and_marks_unverified(client, register):
    acc = register("fin")
    project = acc.project("Finanzas")
    clp_a = _invoice(acc, project, "CLP-A")
    clp_b = _invoice(acc, project, "CLP-B")
    usd = _invoice(acc, project, "USD")
    _set_fields(clp_a, {"currency": {"value": "CLP", "evidence_status": "exact"}})
    _set_fields(clp_b, {"total_amount": {"value": "$ 5.000", "source_text": "Total CLP 5.000"}})
    _set_fields(usd, {"total_amount": {"value": "USD 1.200,50", "manually_verified": True,
                                       "source_text": "Total USD 1.200,50", "page_number": 1}})
    res = _report(acc, {"template": "financiero", "project_id": project})
    assert res.status_code == 200, res.text
    report = res.json()
    assert "no es contabilidad oficial" in report["disclaimer"]
    montos = {i["documento"]: i for i in _items(_section(report, "montos"))}
    assert montos["factura-CLP-A.pdf"]["moneda"] == "CLP"
    assert montos["factura-CLP-A.pdf"]["moneda_origen"] == "campo de moneda del documento"
    assert montos["factura-CLP-A.pdf"]["verificacion"] == "No verificado"
    assert montos["factura-CLP-B.pdf"]["moneda"] == "$"  # written next to the value, not guessed
    assert montos["factura-USD.pdf"]["verificacion"] == "Verificado por una persona"
    assert montos["factura-USD.pdf"]["monto"] == "1.200,5"
    totals = {(i["moneda"], i["campo"]): i for i in _items(_section(report, "totales"))}
    assert set(totals) == {("CLP", "total_amount"), ("$", "total_amount"), ("USD", "total_amount")}
    assert totals[("CLP", "total_amount")]["suma"] == "15.000"
    assert totals[("CLP", "total_amount")]["suma_no_verificada"] == "15.000"
    assert totals[("USD", "total_amount")]["suma_verificada"] == "1.200,5"
    assert totals[("USD", "total_amount")]["suma_no_verificada"] == "0"


def test_extraction_audit_report_lists_corrections_and_pending(client, register):
    acc = register("aud")
    project = acc.project("Auditoria")
    doc = _invoice(acc, project, "AUD")
    extraction = client.get(f"/api/v1/documents/{doc}/extraction?organization_id={acc.org}", headers=acc.headers)
    field_id = next(f["id"] for f in extraction.json()["fields"] if f["name"] == "total_amount")
    fixed = client.patch(
        f"/api/v1/extraction-fields/{field_id}?organization_id={acc.org}&reason=monto%20revisado",
        json=15500, headers=acc.headers,
    )
    assert fixed.status_code == 200, fixed.text
    report = _report(acc, {"template": "auditoria", "document_ids": [doc]}).json()
    resumen = _items(_section(report, "resumen"))[0]
    assert resumen["campos"] == 4 and resumen["verificados"] == 1 and resumen["revision"] == "Pendiente"
    campos = {i["campo"]: i for i in _items(_section(report, "campos"))}
    assert campos["invoice_number"]["confianza"] == "0.99"
    assert campos["document_type"]["evidencia"] == "No encontrada en el texto"
    correcciones = _items(_section(report, "correcciones"))
    assert [(i["campo"], i["original"], i["actual"], i["motivo"]) for i in correcciones] == [
        ("total_amount", "15000", "15500", "monto revisado")
    ]
    pendientes = {i["campo"]: i for i in _items(_section(report, "pendientes"))}
    assert set(pendientes) == {"document_type"}  # total_amount was reviewed by a person
    assert pendientes["document_type"]["motivo"] == "value_not_in_document"


# ---------------------------------------------------------------- sections, empty data, limits


def test_sections_can_be_selected_and_unknown_ones_are_refused(client, register):
    acc = register("sec")
    project = acc.project("p")
    _invoice(acc, project, "S")
    only = _report(acc, {"template": "ejecutivo", "project_id": project, "sections": ["campos_clave", "alcance"]})
    assert only.status_code == 200
    assert [s["id"] for s in only.json()["sections"]] == ["alcance", "campos_clave"]  # template order
    assert _report(acc, {"template": "ejecutivo", "project_id": project, "sections": ["montos"]}).status_code == 422
    assert _report(acc, {"template": "ejecutivo", "project_id": project, "sections": []}).status_code == 422
    assert _report(acc, {"template": "otro", "project_id": project}).status_code == 422


def test_empty_sections_say_so_instead_of_inventing(client, register):
    acc = register("empty")
    project = acc.project("vacio")
    acc.upload(project, digital_pdf([["Documento sintetico sin procesar"]]), "crudo.pdf")
    for template, sections in {
        "ejecutivo": ["campos_clave"],
        "vencimientos": ["proximos", "vencidos", "posteriores", "no_interpretadas"],
        "financiero": ["montos", "totales"],
        "auditoria": ["campos", "correcciones", "pendientes"],
    }.items():
        report = _report(acc, {"template": template, "project_id": project, "sections": sections}).json()
        for section in report["sections"]:
            assert section["empty"] is True, (template, section)
            assert [b["type"] for b in section["blocks"]] == ["paragraph"]
            assert section["blocks"][0]["text"].startswith(("No hay", "Ningún", "Ninguna", "Todos"))
    empty_project = acc.project("sin-docs")
    report = _report(acc, {"template": "ejecutivo", "project_id": empty_project}).json()
    assert report["scope"]["documents"] == 0
    assert all(s["empty"] for s in report["sections"])


def test_request_limits_are_enforced(client, register):
    acc = register("lim")
    project = acc.project("p")
    doc = _invoice(acc, project, "L")
    too_many = [str(uuid.uuid4()) for _ in range(51)]
    assert _report(acc, {"template": "ejecutivo", "document_ids": too_many}).status_code == 422
    assert _report(acc, {"template": "ejecutivo"}).status_code == 422
    assert _report(acc, {"template": "ejecutivo", "project_id": project, "document_ids": [doc]}).status_code == 422
    assert _report(acc, {"template": "ejecutivo", "project_id": project, "title": "x" * 161}).status_code == 422
    assert _report(acc, {"template": "ejecutivo", "project_id": project, "notes": "x" * 4001}).status_code == 422
    assert _report(acc, {"template": "ejecutivo", "project_id": project, "format": "html"}).status_code == 422
    assert _report(acc, {"template": "ejecutivo", "project_id": project, "cutoff_date": "1800-01-01"}).status_code == 422
    duplicated = _report(acc, {"template": "ejecutivo", "document_ids": [doc, doc]})
    assert duplicated.status_code == 200 and duplicated.json()["scope"]["documents"] == 1


def test_project_scope_is_capped_and_says_so(client, register, monkeypatch):
    from app.reports import data

    monkeypatch.setattr(data, "MAX_PROJECT_DOCUMENTS", 2)
    acc = register("cap")
    project = acc.project("p")
    for n in range(3):
        acc.upload(project, digital_pdf([[f"Documento sintetico numero {n}"]]), f"d{n}.pdf")
    report = _report(acc, {"template": "ejecutivo", "project_id": project}).json()
    assert report["scope"]["truncated"] is True and report["scope"]["documents"] == 2


def test_rate_limit_applies(client, register, monkeypatch):
    acc = register("rate")
    project = acc.project("p")
    monkeypatch.setattr(settings(), "rate_limit_api", 2)
    codes = [_report(acc, {"template": "ejecutivo", "project_id": project}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_each_report_is_audited_with_ids_only(client, register):
    acc = register("audit")
    project = acc.project("p")
    doc = _invoice(acc, project, "AU")
    assert _report(acc, {"template": "financiero", "document_ids": [doc], "format": "pdf"}).status_code == 200
    with SessionLocal() as db:
        row = db.scalar(select(AuditLog).where(AuditLog.action == "report.generate"))
    assert row is not None and str(row.organization_id) == acc.org
    assert row.metadata_["template"] == "financiero" and row.metadata_["format"] == "pdf"
    assert row.metadata_["document_ids"] == [doc]
    assert "15000" not in str(row.metadata_)  # identifiers only, never document content


# ---------------------------------------------------------------- renderers


def _docx_text(content: bytes) -> tuple[zipfile.ZipFile, str]:
    archive = zipfile.ZipFile(io.BytesIO(content))
    root = ElementTree.fromstring(archive.read("word/document.xml"))  # fails if the XML is broken
    text = "\n".join("".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p"))
    return archive, text


def test_docx_is_a_valid_package_with_the_report_text(client, register):
    acc = register("docx")
    project = acc.project("p")
    _invoice(acc, project, "DX")
    res = _report(acc, {
        "template": "ejecutivo", "project_id": project, "format": "docx",
        "title": "Revisión de año: señal ñandú", "notes": "Primera nota\nSegunda nota",
    })
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument")
    disposition = res.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="informe-ejecutivo-revision-de-ano-senal-nandu-2026-12-25.docx"')
    archive, text = _docx_text(res.content)
    assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml",
            "word/_rels/document.xml.rels"} <= set(archive.namelist())
    assert "Revisión de año: señal ñandú" in text
    assert "Primera nota" in text and "Segunda nota" in text
    assert "factura-DX.pdf" in text and "Juan Pérez" in text
    assert "Campos clave por documento" in text


def test_pdf_is_readable_with_accents_and_spans_pages(client, register):
    acc = register("pdf")
    project = acc.project("p")
    doc = _invoice(acc, project, "PDF")
    _set_fields(doc, {f"campo_{n:03d}": {"value": f"valor número {n} con ñ", "page_number": 1,
                                         "source_text": f"línea {n}", "evidence_status": "exact"}
                      for n in range(120)})
    res = _report(acc, {"template": "auditoria", "document_ids": [doc], "format": "pdf",
                        "title": "Auditoría de extracción: año 2026", "notes": "Revisión pedida por ¿gerencia?"})
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "application/pdf"
    assert 'filename="informe-auditoria-auditoria-de-extraccion-ano-2026-2026-12-25.pdf"' in res.headers[
        "content-disposition"]
    reader = PdfReader(io.BytesIO(res.content))
    assert len(reader.pages) > 2
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "Auditoría de extracción: año 2026" in text
    assert "Revisión pedida por ¿gerencia?" in text
    assert "Juan Pérez" in text
    assert "valor número 119 con ñ" in text
    assert "Página 1 de" in text


def test_hostile_document_text_is_escaped_in_every_format(client, register):
    acc = register("hostile")
    project = acc.project("p")
    doc = _invoice(acc, project, "HX")
    hostile = 'X</w:t></w:r><w:r><w:t>INYECTADO") Tj ET BT (EVIL) Tj \\ \x07 \u202eoculto & <b>'
    _set_fields(doc, {"customer_name": {"value": hostile, "source_text": hostile, "page_number": 1}})
    title = '<script>alert(1)</script> ") Tj'
    report = _report(acc, {"template": "ejecutivo", "document_ids": [doc], "title": title}).json()
    customer = next(i for i in _items(_section(report, "campos_clave")) if i["campo"] == "customer_name")
    assert "\x07" not in customer["valor"] and "\u202e" not in customer["valor"]  # control and bidi dropped
    assert report["title"] == title  # JSON keeps the user's text; renderers escape it

    docx = _report(acc, {"template": "ejecutivo", "document_ids": [doc], "title": title, "format": "docx"})
    archive, text = _docx_text(docx.content)
    assert 'X</w:t></w:r><w:r><w:t>INYECTADO")' in text  # the markup arrives as text, not as XML
    assert "<script>alert(1)</script>" in text
    raw = archive.read("word/document.xml").decode()
    assert "<script>" not in raw and "INYECTADO</w:t>" not in raw

    pdf = _report(acc, {"template": "ejecutivo", "document_ids": [doc], "title": title, "format": "pdf"})
    pdf_text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
    flat = "".join(pdf_text.split())  # table cells wrap: compare without line breaks
    assert 'INYECTADO")TjETBT(EVIL)Tj' in flat  # printed, not executed
    assert '<script>alert(1)</script>")Tj' in flat
    assert b"(EVIL) Tj" not in pdf.content  # parentheses are escaped in the content stream


# ---------------------------------------------------------------- isolation


def test_other_organization_sees_nothing(client, register):
    owner = register("iso-a")
    project = owner.project("privado")
    doc = _invoice(owner, project, "ISO")
    outsider = register("iso-b")
    own_project = outsider.project("propio")
    for body in ({"template": "ejecutivo", "project_id": project}, {"template": "ejecutivo", "document_ids": [doc]}):
        # Pointing at the victim organization: membership refuses.
        assert _report(owner, body, org=owner.org, headers=outsider.headers).status_code in (403, 404)
        # Own organization with foreign ids: same 404 as a missing project or document.
        res = _report(outsider, body)
        assert res.status_code == 404, res.text
        assert "factura-ISO" not in res.text
    mixed = _report(outsider, {"template": "ejecutivo", "document_ids": [doc]})
    assert mixed.status_code == 404
    clean = _report(outsider, {"template": "auditoria", "project_id": own_project}).json()
    assert clean["scope"]["documents"] == 0 and "factura-ISO" not in str(clean)


def test_hidden_project_and_deleted_documents_are_excluded(client, register):
    owner = register("vis")
    visible = owner.project("visible")
    hidden = owner.project("oculto")
    doc_visible = _invoice(owner, visible, "VIS")
    doc_hidden = _invoice(owner, hidden, "HID")
    doc_deleted = _invoice(owner, visible, "DEL")
    member = register("vis-member")
    me = client.get("/api/v1/auth/me", headers=member.headers).json()["id"]
    with SessionLocal.begin() as db:
        db.add(OrganizationMember(organization_id=uuid.UUID(owner.org), user_id=uuid.UUID(me), role=Role.member))
    grant = client.put(f"/api/v1/projects/{visible}/members?organization_id={owner.org}",
                       json={"user_id": me, "access": "read"}, headers=owner.headers)
    assert grant.status_code == 200, grant.text
    with SessionLocal.begin() as db:
        db.get(Document, uuid.UUID(doc_deleted)).deleted_at = date(2026, 12, 1)  # type: ignore[union-attr]

    seen = _report(member, {"template": "ejecutivo", "project_id": visible}, org=owner.org,
                   headers=member.headers)
    assert seen.status_code == 200, seen.text
    assert seen.json()["scope"]["document_ids"] == [doc_visible]
    assert _report(member, {"template": "ejecutivo", "project_id": hidden}, org=owner.org,
                   headers=member.headers).status_code == 404
    for doc in (doc_hidden, doc_deleted):
        res = _report(member, {"template": "ejecutivo", "document_ids": [doc_visible, doc]}, org=owner.org,
                      headers=member.headers)
        assert res.status_code == 404, res.text
    # The owner sees both projects, but never the deleted document.
    whole = _report(owner, {"template": "ejecutivo", "project_id": visible}).json()
    assert whole["scope"]["document_ids"] == [doc_visible]


# ---------------------------------------------------------------- units


def test_date_and_amount_parsing_never_guesses():
    from app.reports.parsing import (
        currency_in_text,
        find_dates,
        format_amount,
        normalize_currency,
        parse_amount,
        parse_date_value,
    )

    assert [d.isoformat() for d, _ in find_dates("del 05/03/2027 al 2027-04-01, 7 de mayo de 2027 y June 2, 2027")] == [
        "2027-03-05", "2027-04-01", "2027-05-07", "2027-06-02"]
    assert find_dates("31/02/2027 y 99/99/9999 y 2027-13-01") == []
    assert parse_date_value("15 de enero del 2027") == date(2027, 1, 15)
    assert parse_date_value("entre 01/01/2027 y 02/01/2027") is None
    assert parse_date_value(20270101) is None
    assert parse_amount(15000) == (Decimal(15000), None)
    assert parse_amount("1.250.000") == (Decimal(1250000), None)
    assert parse_amount("1.250,50 CLP") == (Decimal("1250.50"), "CLP")
    assert parse_amount("US$ 1,200.75") == (Decimal("1200.75"), "USD")
    assert parse_amount("€ 12,5") == (Decimal("12.5"), "EUR")
    assert parse_amount("30 días") is None and parse_amount(True) is None and parse_amount("1.2.3,4,5") is None
    assert currency_in_text("Total UF 12,5") == "UF" and currency_in_text("CLPX 3") is None
    assert normalize_currency(" clp ") == "CLP" and normalize_currency("pesos chilenos") == "CLP"
    assert normalize_currency("dinero") is None
    assert format_amount(Decimal("-1234567.50")) == "-1.234.567,5"


def test_text_cleaning_and_wrapping():
    from app.reports.model import clean_text
    from app.reports.pdf import wrap

    assert clean_text("a\x00b\u202ec\u200bd\te") == "a bcd e"
    assert clean_text({"b": 1, "a": [1, 2]}) == '{"a": [1, 2], "b": 1}'
    assert clean_text("x" * 400).endswith("…") and len(clean_text("x" * 400)) == 300
    assert clean_text("uno\n\ndos", keep_newlines=True, limit=None) == "uno\n\ndos"
    lines = wrap("palabra " * 30 + "y" * 200, 100, 10)
    assert all(line for line in lines[:-1]) and "".join(lines).count("y") == 200


def test_text_scan_limits_are_reported_not_hidden(client, register, monkeypatch):
    from app.reports import data

    acc = register("partial")
    project = acc.project("p")
    doc = _process(acc, project, [
        ["CONTRATO SINTETICO LARGO", "Fecha de vencimiento: 10/01/2027"],
        ["Término del contrato: 2027-09-30"],
    ], "largo.pdf")
    monkeypatch.setattr(data, "MAX_PAGES_SCANNED", 1)
    report = _report(acc, {"template": "vencimientos", "document_ids": [doc]}).json()
    assert report["scope"]["text_partial_documents"] == [doc]
    assert [i["fecha"] for i in _items(_section(report, "proximos"))] == ["2027-01-10"]
    assert _section(report, "posteriores")["empty"] is True  # page 2 was not read: nothing claimed
    monkeypatch.setattr(data, "MAX_PAGES_SCANNED", 200)
    monkeypatch.setattr(data, "MAX_TOTAL_TEXT_CHARS", 20)
    pdf = _report(acc, {"template": "vencimientos", "document_ids": [doc], "format": "pdf"})
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "serevisósoloenparte" in "".join(text.split())
    full = _report(acc, {"template": "ejecutivo", "document_ids": [doc]}).json()
    assert "text_partial_documents" not in full["scope"]  # templates that read no text say nothing


def test_long_line_fragment_is_a_literal_slice_around_the_date():
    from app.reports.templates import _literal_window

    line = "a" * 400 + " vence el 10/01/2027 " + "b" * 400
    at = line.index("10/01/2027")
    window = _literal_window(line, at)
    assert window.startswith("…") and window.endswith("…")
    assert "vence el 10/01/2027" in window and window.strip("…") in line
