"""Exportación avanzada (M16): CSV/XLSX/DOCX/PDF de la lista de documentos y de una extracción.

Datos sintéticos: PDFs en blanco procesados con el LLM de prueba (customer_name "Juan Pérez",
invoice_number "TEST-001", total_amount 15000) y nombres de archivo inventados.
"""

import csv
import io
import uuid
import zipfile
from typing import Any

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import select

from app import exporting, worker
from app.db import SessionLocal
from app.models import AuditLog, ExtractionField, ExtractionRun, RunStatus
from app.routers import documents as documents_router

ATTACK = '\x01=HYPERLINK("http://evil.example.test","x")'
FORMATS = ("csv", "xlsx", "docx", "pdf")


# --------------------------------------------------------------------------- helpers


def _processed(acct: Any, project: str, filename: str = "factura-sintetica.pdf") -> str:
    upload = acct.upload(project, filename=filename).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    return str(upload["document_id"])


def _export(client: Any, acct: Any, query: str = "", fmt: str = "csv", headers: dict[str, str] | None = None) -> Any:
    return client.get(
        f"/api/v1/documents/export?organization_id={acct.org}&format={fmt}{'&' + query if query else ''}",
        headers=acct.headers if headers is None else headers,
    )


def _csv_rows(response: Any) -> list[list[str]]:
    assert response.status_code == 200, response.text
    return list(csv.reader(io.StringIO(response.content.decode("utf-8"))))


def _csv_ids(response: Any) -> set[str]:
    return {row[0] for row in _csv_rows(response)[1:] if row and not row[0].startswith("# ")}


def _xlsx_values(content: bytes) -> list[list[Any]]:
    sheet = load_workbook(io.BytesIO(content)).active
    assert sheet is not None
    return [[c.value for c in row] for row in sheet.iter_rows()]


def _docx_text(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        assert "[Content_Types].xml" in package.namelist()
        return package.read("word/document.xml").decode("utf-8")


def _pdf_text(content: bytes) -> str:
    assert content.startswith(b"%PDF")
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages)


def _key(client: Any, acct: Any, scopes: list[str], projects: list[str] | None = None) -> dict[str, str]:
    query = "".join(f"&project_id={p}" for p in (projects or []))
    response = client.post(
        f"/api/v1/api-keys?organization_id={acct.org}&name=exportador{query}", json=scopes, headers=acct.headers
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['key']}"}


def _seed_extraction(acct: Any, document_id: str, fields: dict[str, Any]) -> None:
    with SessionLocal.begin() as db:
        run = ExtractionRun(
            organization_id=uuid.UUID(acct.org), document_id=uuid.UUID(document_id), provider="mock",
            status=RunStatus.completed, result={"fields": fields},
        )
        db.add(run)
        db.flush()
        for name, value in fields.items():
            db.add(ExtractionField(
                extraction_run_id=run.id, name=name, original_value=value, value=value,
                page_number=1, source_text=value if isinstance(value, str) else None,
            ))


# --------------------------------------------------------------------------- app.exporting


def test_export_table_writes_every_format_with_the_expected_content() -> None:
    rows = [["Juan Pérez", 15000, True, None, {"a": 1}], ["Ñandú", -3.5, False, "x", [1, 2]]]
    columns = ["Nombre", "Monto", "Revisado", "Nota", "Extra"]
    by_fmt = {fmt: exporting.export_table(rows, columns, fmt, "Prueba", filename="prueba") for fmt in FORMATS}

    parsed = list(csv.reader(io.StringIO(by_fmt["csv"].content.decode("utf-8"))))
    assert parsed[0] == columns and parsed[1][:3] == ["Juan Pérez", "15000", "True"]
    assert parsed[1][4] == '{"a": 1}' and parsed[2][1] == "-3.5"

    values = _xlsx_values(by_fmt["xlsx"].content)
    assert values[0] == columns and values[1][:3] == ["Juan Pérez", 15000, True] and values[2][1] == -3.5

    xml = _docx_text(by_fmt["docx"].content)
    assert "Juan Pérez" in xml and "Ñandú" in xml and "Prueba" in xml

    text = _pdf_text(by_fmt["pdf"].content)
    assert "Juan Pérez" in text and "Ñandú" in text

    assert {f.media_type for f in by_fmt.values()} == set(exporting.MEDIA_TYPES.values())
    assert [f.filename for f in by_fmt.values()] == [f"prueba.{fmt}" for fmt in FORMATS]


def test_control_characters_are_removed_before_formulas_are_neutralized() -> None:
    assert exporting.spreadsheet_cell(ATTACK).startswith("'=HYPERLINK")  # type: ignore[union-attr]
    assert exporting.neutralize("  =1+1") == "'  =1+1"
    assert exporting.neutralize("-5") == "'-5" and exporting.neutralize("ok") == "ok"
    assert exporting.spreadsheet_cell(-5) == -5  # a number is not a formula
    assert exporting.clean_text("a\x00b\x0bc\x1fd\te\nf") == "abcd\te\nf"
    assert exporting.document_cell("x" * 2000).endswith("[…]")
    assert exporting.document_cell(True) == "Sí"


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_spreadsheets_never_carry_a_formula(fmt: str) -> None:
    rows = [[ATTACK, "+cmd|' /c calc'!A1", "@SUM(A1)", "\t=1", "  -2+3"]]
    file = exporting.export_table(rows, ["a", "b", "c", "d", "e"], fmt, "t")
    if fmt == "csv":
        cells = list(csv.reader(io.StringIO(file.content.decode("utf-8"))))[1]
    else:
        sheet = load_workbook(io.BytesIO(file.content)).active
        assert sheet is not None
        assert all(c.data_type == "s" for c in sheet[2])
        cells = [c.value for c in sheet[2]]
    assert all(isinstance(c, str) and c.startswith("'") for c in cells), cells
    assert "\x01" not in "".join(cells)


def test_notice_goes_into_the_file_and_names_are_safe() -> None:
    notice = "La exportación se cortó"
    for fmt in FORMATS:
        file = exporting.export_table([["a"]], ["col"], fmt, "t", notice)
        if fmt == "csv":
            assert file.content.decode("utf-8").strip().endswith(f"# {notice}")
        elif fmt == "xlsx":
            assert _xlsx_values(file.content)[-1] == [f"# {notice}"]
        elif fmt == "docx":
            assert notice in _docx_text(file.content)
        else:
            assert notice in _pdf_text(file.content)
    empty = exporting.export_table([], ["col"], "pdf", "t")
    assert "Sin filas" in _pdf_text(empty.content)
    assert exporting.export_filename('../../etc/x\r\n"a";b\x01', "csv") == 'x "a";b.csv'
    assert exporting.export_filename("   ", "pdf") == "export.pdf"
    header = exporting.export_response(exporting.ExportFile(b"x", "text/csv", 'fa"c\r\ntura ñ.csv')).headers
    disposition = header["content-disposition"]
    assert "\r" not in disposition and "\n" not in disposition
    assert disposition.startswith('attachment; filename="') and "filename*=UTF-8''" in disposition
    assert header["cache-control"] == "private, no-store" and header["x-content-type-options"] == "nosniff"
    with pytest.raises(ValueError):
        exporting.export_table([], ["a"], "exe", "t")
    with pytest.raises(ValueError):
        exporting.export_table([], [], "csv", "t")


# --------------------------------------------------------------------------- GET /documents/export


def test_document_export_opens_in_every_format(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("contabilidad")
    doc = _processed(acct, project, "factura-ñandú.pdf")
    for fmt in FORMATS:
        response = _export(client, acct, fmt=fmt)
        assert response.status_code == 200, (fmt, response.text)
        assert response.headers["content-type"].startswith(exporting.MEDIA_TYPES[fmt].split(";")[0])
        assert response.headers["x-export-truncated"] == "false" and response.headers["x-export-rows"] == "1"
        disposition = response.headers["content-disposition"]
        assert disposition.startswith('attachment; filename="documentos-') and f'.{fmt}"' in disposition
        content = response.content
        if fmt == "csv":
            rows = _csv_rows(response)
            assert rows[0][:3] == ["ID", "Archivo", "Proyecto"]
            assert rows[1][:3] == [doc, "factura-ñandú.pdf", "contabilidad"] and rows[1][5] == "Completado"
        elif fmt == "xlsx":
            values = _xlsx_values(content)
            assert values[1][0] == doc and values[1][1] == "factura-ñandú.pdf"
        elif fmt == "docx":
            xml = _docx_text(content)
            assert "factura-ñandú.pdf" in xml and "contabilidad" in xml and "Filtros: ninguno" in xml
        else:
            text = _pdf_text(content)
            assert "factura-ñandú.pdf" in text and "Documentos" in text


def test_document_export_applies_the_listing_filters(client: Any, register: Any) -> None:
    acct = register()
    first, second = acct.project("uno"), acct.project("dos")
    processed = _processed(acct, first, "procesado.pdf")
    pending = acct.upload(second, filename="pendiente.pdf").json()["document_id"]
    tagged = client.patch(
        f"/api/v1/documents/{pending}/metadata?organization_id={acct.org}",
        json={"tags": ["urgente"], "category": "contract"}, headers=acct.headers,
    )
    assert tagged.status_code == 200
    for query, expected in [
        ("", {processed, pending}),
        ("amount_min=10000&amount_max=20000", {processed}),
        ("amount_min=15001", set()),
        ("folio=TEST-001", {processed}),
        ("field=customer_name&value=juan perez", {processed}),
        ("status=COMPLETED", {processed}),
        (f"project_id={second}", {pending}),
        ("tag=urgente", {pending}),
        ("category=contract", {pending}),
        ("q=procesado", {processed}),
        ("date_from=2000-01-01", set()),
    ]:
        assert _csv_ids(_export(client, acct, query)) == expected, query
        listed = client.get(f"/api/v1/documents?organization_id={acct.org}&{query}", headers=acct.headers).json()
        assert {d["id"] for d in listed} == expected, query  # same documents as the listing
    assert _export(client, acct, "rut=12.345.678-0").json() == {"detail": "RUT_INVALID"}
    assert _export(client, acct, "amount_min=5&amount_max=1").status_code == 422
    assert _export(client, acct, fmt="exe").status_code == 422
    docx = _export(client, acct, "folio=TEST-001", fmt="docx")
    assert "folio: TEST-001" in _docx_text(docx.content)


def test_document_export_is_truncated_with_a_notice(client: Any, register: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(documents_router, "MAX_EXPORT_ROWS", 2)
    acct = register()
    project = acct.project()
    for n in range(3):
        acct.upload(project, filename=f"doc-{n}.pdf")
    response = _export(client, acct)
    rows = _csv_rows(response)
    assert response.headers["x-export-truncated"] == "true" and response.headers["x-export-rows"] == "2"
    assert len(rows) == 4 and rows[-1][0].startswith("# La exportación se cortó en 2 documentos")
    assert "se cortó en 2 documentos" in _pdf_text(_export(client, acct, fmt="pdf").content)
    assert _xlsx_values(_export(client, acct, fmt="xlsx").content)[-1][0].startswith("# La exportación")
    exact = _export(client, acct, "q=doc-1")
    assert exact.headers["x-export-truncated"] == "false" and len(_csv_rows(exact)) == 2


def test_hostile_values_stay_text_in_the_document_export(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    doc = acct.upload(project, filename='=HYPERLINK(1) "fa;ctura" ñ.pdf').json()["document_id"]
    response = client.patch(
        f"/api/v1/documents/{doc}/metadata?organization_id={acct.org}",
        json={"category": ATTACK, "tags": ["+cmd", "@x"]}, headers=acct.headers,
    )
    assert response.status_code == 200
    row = _csv_rows(_export(client, acct))[1]
    assert row[1].startswith("'=HYPERLINK") and row[3].startswith("'=hyperlink") and "\x01" not in row[3]
    assert row[4] == "'+cmd, @x"
    sheet = load_workbook(io.BytesIO(_export(client, acct, fmt="xlsx").content)).active
    assert sheet is not None
    assert all(not (isinstance(c.value, str) and c.value.startswith("=")) for c in sheet[2])
    assert all(c.data_type != "f" for c in sheet[2])
    # DOCX and PDF show the text as it is (escaped), without the control character.
    xml = _docx_text(_export(client, acct, fmt="docx").content)
    assert "\x01" not in xml and "HYPERLINK" in xml
    assert "=HYPERLINK" in _pdf_text(_export(client, acct, fmt="pdf").content)
    # The odd file name reaches the extraction export's Content-Disposition only in a safe form.
    _seed_extraction(acct, doc, {"total": 1})
    for fmt in ("json", *FORMATS):
        got = client.get(f"/api/v1/documents/{doc}/export?organization_id={acct.org}&format={fmt}", headers=acct.headers)
        assert got.status_code == 200, fmt
        disposition = got.headers["content-disposition"]
        ascii_name = disposition.split('filename="', 1)[1].split('"', 1)[0]
        assert set(ascii_name) <= set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._ -()[]")
        assert ascii_name.startswith("extraccion-") and ascii_name.endswith(f".{fmt}")
        assert "filename*=UTF-8''extraccion-" in disposition and "%C3%B1" in disposition  # the ñ, percent-encoded


def test_document_export_needs_the_exports_scope(client: Any, register: Any) -> None:
    acct = register()
    _processed(acct, acct.project())
    reader = _key(client, acct, ["documents:read"])
    assert _export(client, acct, headers=reader).status_code == 403
    exporter = _key(client, acct, ["exports:read"])
    assert _export(client, acct, headers=exporter).status_code == 200
    assert _export(client, acct, headers={}).status_code == 401


def test_deleted_and_hidden_documents_stay_out(client: Any, register: Any) -> None:
    acct = register()
    p1, p2 = acct.project("visible"), acct.project("oculto")
    kept = acct.upload(p1, filename="queda.pdf").json()["document_id"]
    gone = acct.upload(p1, filename="borrado.pdf").json()["document_id"]
    hidden = acct.upload(p2, filename="oculto.pdf").json()["document_id"]
    assert client.delete(f"/api/v1/documents/{gone}?organization_id={acct.org}", headers=acct.headers).status_code == 204
    assert _csv_ids(_export(client, acct)) == {kept, hidden}
    scoped = _key(client, acct, ["exports:read"], [p1])
    assert _csv_ids(_export(client, acct, headers=scoped)) == {kept}
    assert _csv_ids(_export(client, acct, f"project_id={p2}", headers=scoped)) == set()
    text = _pdf_text(_export(client, acct, fmt="pdf", headers=scoped).content)
    assert "queda.pdf" in text and "oculto.pdf" not in text and "borrado.pdf" not in text


def test_two_organizations_never_see_each_others_exports(client: Any, register: Any) -> None:
    a, b = register("org-a"), register("org-b")
    doc_a = _processed(a, a.project(), "secreto-a.pdf")
    doc_b = _processed(b, b.project(), "propio-b.pdf")
    assert _csv_ids(_export(client, a)) == {doc_a}
    assert _csv_ids(_export(client, b)) == {doc_b}
    for fmt in FORMATS:
        # B naming A's organization is refused; B's own export never contains A's document.
        forged = client.get(f"/api/v1/documents/export?organization_id={a.org}&format={fmt}", headers=b.headers)
        assert forged.status_code == 403
        own = _export(client, b, "amount_min=1", fmt=fmt)
        assert own.status_code == 200 and b"secreto-a" not in own.content
        assert doc_a.encode() not in own.content
        # A's extraction through B's organization, or with B's credentials, does not resolve.
        assert client.get(
            f"/api/v1/documents/{doc_a}/export?organization_id={b.org}&format={fmt}", headers=b.headers
        ).status_code == 404
        assert client.get(
            f"/api/v1/documents/{doc_a}/export?organization_id={a.org}&format={fmt}", headers=b.headers
        ).status_code == 403
    # A project id of the other organization only narrows B's own export to nothing.
    assert _csv_ids(_export(client, b, f"project_id={a.project('ajeno')}")) == set()


def test_document_export_is_audited_and_rate_limited(client: Any, register: Any, fake_redis: Any) -> None:
    acct = register()
    acct.upload(acct.project())
    assert _export(client, acct).status_code == 200
    with SessionLocal() as db:
        actions = db.scalars(
            select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(acct.org))
        ).all()
    assert "documents.export" in actions
    fake_redis.unavailable = True
    assert _export(client, acct).status_code == 503


# --------------------------------------------------------------------------- extraction export


def test_extraction_exports_as_docx_and_pdf_with_evidence(client: Any, register: Any) -> None:
    acct = register()
    doc = _processed(acct, acct.project(), "factura-sintetica.pdf")
    base = f"/api/v1/documents/{doc}/export?organization_id={acct.org}"
    docx = client.get(base + "&format=docx", headers=acct.headers)
    assert docx.status_code == 200
    assert docx.headers["content-type"] == exporting.MEDIA_TYPES["docx"]
    assert 'filename="extraccion-factura-sintetica.docx"' in docx.headers["content-disposition"]
    xml = _docx_text(docx.content)
    for text in ("Campo", "Valor", "Revisión", "Página", "Fragmento de evidencia", "customer_name",
                 "Juan Pérez", "Documento: factura-sintetica.pdf", "Estado de revisión del documento"):
        assert text in xml, text
    pdf = client.get(base + "&format=pdf", headers=acct.headers)
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    text = _pdf_text(pdf.content)
    assert "invoice_number" in text and "TEST-001" in text and "Pendiente de revisión" in text
    with SessionLocal() as db:
        actions = db.scalars(select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(acct.org))).all()
    assert actions.count("document.export") == 2


def test_extraction_export_shows_page_and_snippet_and_cleans_control_characters(client: Any, register: Any) -> None:
    acct = register()
    doc = acct.upload(acct.project()).json()["document_id"]
    _seed_extraction(acct, doc, {"nota": ATTACK, "monto": 15000})
    base = f"/api/v1/documents/{doc}/export?organization_id={acct.org}"
    rows = {r["name"]: r for r in csv.DictReader(io.StringIO(client.get(base + "&format=csv", headers=acct.headers).text))}
    assert rows["nota"]["value"].startswith("'=HYPERLINK") and rows["nota"]["evidence_snippet"].startswith("'=")
    assert rows["nota"]["evidence_page"] == "1"
    xlsx = client.get(base + "&format=xlsx", headers=acct.headers)
    assert xlsx.status_code == 200  # openpyxl would refuse \x01: it is removed first
    cells = [c for row in load_workbook(io.BytesIO(xlsx.content)).active.iter_rows(min_row=2) for c in row]  # type: ignore[union-attr]
    assert not any(isinstance(c.value, str) and c.value.startswith("=") for c in cells)
    assert all(c.data_type != "f" for c in cells)
    xml = _docx_text(client.get(base + "&format=docx", headers=acct.headers).content)
    assert "\x01" not in xml and "HYPERLINK" in xml and "Sin fragmento localizado" in xml
    assert "HYPERLINK" in _pdf_text(client.get(base + "&format=pdf", headers=acct.headers).content)


def test_extraction_export_respects_scope_projects_and_deletion(client: Any, register: Any) -> None:
    acct = register()
    p1, p2 = acct.project("a"), acct.project("b")
    doc1, doc2 = _processed(acct, p1), _processed(acct, p2)
    scoped = _key(client, acct, ["exports:read"], [p1])
    reader = _key(client, acct, ["documents:read"])
    url = "/api/v1/documents/{}/export?organization_id=" + acct.org + "&format={}"
    for fmt in ("docx", "pdf"):
        assert client.get(url.format(doc1, fmt), headers=scoped).status_code == 200
        assert client.get(url.format(doc2, fmt), headers=scoped).status_code == 404
        assert client.get(url.format(doc1, fmt), headers=reader).status_code == 403
    assert client.delete(f"/api/v1/documents/{doc1}?organization_id={acct.org}", headers=acct.headers).status_code == 204
    assert client.get(url.format(doc1, "pdf"), headers=acct.headers).status_code == 404


def test_the_listing_is_unchanged_by_the_shared_query(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    ids = [acct.upload(project, filename=f"n-{n}.pdf").json()["document_id"] for n in range(3)]
    listed = client.get(f"/api/v1/documents?organization_id={acct.org}", headers=acct.headers).json()
    assert {d["id"] for d in listed} == set(ids)
    assert set(listed[0]) == {
        "id", "filename", "mime_type", "size_bytes", "pages", "category", "tags", "tables_detected",
        "status", "failure_code", "created_at", "deleted_at", "project_id",
    }
