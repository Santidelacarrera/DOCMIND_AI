"""Panel financiero y estadísticas (DocuMind 2.0, M9 + M22).

GET /api/v1/finance/summary, /outliers y /export agregan los montos en CLP del índice de valores
extraídos (app.field_index): un monto por documento, por mes, por proveedor (RUT), cuantiles y
atípicos (IQR), con cuántos valores son de baja confianza y cuántos se corrigieron a mano.

Todos los documentos, montos, RUT y nombres de esta prueba son SINTÉTICOS (datos de prueba).
"""

import csv
import io
import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app import field_index, finance_stats, worker
from app.db import SessionLocal
from app.models import (
    AuditLog,
    Document,
    ExtractionField,
    ExtractionRun,
    OrganizationMember,
    Role,
    RunStatus,
)

RUT_A = "76.086.428-5"  # sintético
RUT_B = "11.111.111-1"  # sintético


def _doc(acct: Any, project: str, fields: dict[str, Any], filename: str = "sintetico.pdf",
         *, deleted: bool = False, category: str | None = None, created_at: datetime | None = None) -> str:
    """A synthetic document with one completed extraction, indexed as processing would.

    A field value may be ``(value, confidence)`` or ``{"value", "original", "confidence"}`` for a
    field a person corrected; a bare value has confidence 0.95."""
    with SessionLocal() as db:
        doc = Document(
            organization_id=uuid.UUID(acct.org), project_id=uuid.UUID(project), filename=filename,
            storage_key=f"synthetic/{uuid.uuid4().hex}", mime_type="application/pdf",
            checksum=uuid.uuid4().hex, deleted_at=datetime.now(UTC) if deleted else None, category=category,
        )
        if created_at is not None:
            doc.created_at = created_at
        db.add(doc)
        db.flush()
        run = ExtractionRun(
            organization_id=doc.organization_id, document_id=doc.id, provider="synthetic",
            status=RunStatus.completed, result={},
        )
        db.add(run)
        db.flush()
        for name, spec in fields.items():
            if isinstance(spec, dict):
                value, original, conf, verified = spec["value"], spec["original"], spec.get("confidence", 0.4), True
            elif isinstance(spec, tuple):
                (value, conf), original, verified = spec, spec[0], False
            else:
                value, original, conf, verified = spec, spec, 0.95, False
            db.add(ExtractionField(
                extraction_run_id=run.id, name=name, value=value, original_value=original,
                confidence=conf, manually_verified=verified,
            ))
        db.flush()
        field_index.index_run(db, run)
        db.commit()
        return str(doc.id)


def _get(client: Any, acct: Any, path: str, query: str = "", headers: dict[str, str] | None = None) -> Any:
    sep = "&" if query else ""
    return client.get(f"/api/v1/finance/{path}?organization_id={acct.org}{sep}{query}", headers=headers or acct.headers)


def _summary(client: Any, acct: Any, query: str = "") -> dict[str, Any]:
    response = _get(client, acct, "summary", query)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


@pytest.fixture
def books(client: Any, register: Any) -> dict[str, Any]:
    """Organization with seven synthetic documents covering every rule."""
    acct = register("finanzas")
    project = acct.project("contabilidad")
    docs = {
        # Total wins over its net and VAT: 1000, not 2000.
        "a": _doc(acct, project, {
            "total_amount": 1000, "monto_neto": 840, "iva": 160, "fecha_emision": "2026-01-10",
            "rut_emisor": RUT_A, "emisor_nombre": "Proveedor Uno SpA (sintético)",
            "rut_receptor": "12.345.678-5",
        }, "a.pdf"),
        # Low confidence; a due date in February does not move it out of January.
        "b": _doc(acct, project, {
            "monto_total": ("$ 3.000", 0.5), "fecha": "15/01/2026", "fecha_vencimiento": "2026-02-20",
            "emisor_rut": RUT_A,
        }, "b.pdf"),
        # No confidence at all counts as low; the issue date wins over the due date.
        "c": _doc(acct, project, {
            "total_amount": (2000, None), "issue_date": "2026-02-05", "due_date": "2026-03-30",
            "rut_proveedor": RUT_B,
        }, "c.pdf"),
        "usd_value": _doc(acct, project, {"total_amount": "USD 5.000", "fecha": "2026-01-03"}, "usd.pdf"),
        "usd_currency": _doc(acct, project, {"total_amount": 7000, "currency": "USD", "fecha": "2026-01-04"}, "usd2.pdf"),
        "ambiguous": _doc(acct, project, {"monto_neto": 500, "iva": 95, "fecha": "2026-01-05"}, "neto.pdf"),
        "undated": _doc(acct, project, {"total_amount": 4000}, "sin-fecha.pdf"),
    }
    return {"acct": acct, "project": project, "docs": docs}


def test_summary_aggregates_known_synthetic_values(client: Any, books: dict[str, Any]) -> None:
    data = _summary(client, books["acct"])
    assert data["currency"] == "CLP"
    assert data["kpis"] == {
        "count": 4, "total": 10000.0, "mean": 2500.0, "median": 2500.0, "min": 1000.0, "max": 4000.0,
        "low_confidence": 2, "corrected": 0, "credit_notes": 0, "credit_notes_total": 0.0,
    }
    months = {m["month"]: m for m in data["monthly"]}
    assert list(months) == ["2026-01", "2026-02"]
    assert months["2026-01"] == {
        "month": "2026-01", "count": 2, "total": 4000.0, "mean": 2000.0, "median": 2000.0,
        "min": 1000.0, "max": 3000.0, "low_confidence": 1, "corrected": 0, "credit_notes": 0, "credit_notes_total": 0.0,
    }
    assert months["2026-02"]["count"] == 1 and months["2026-02"]["total"] == 2000.0
    assert months["2026-02"]["low_confidence"] == 1
    assert data["undated"]["count"] == 1 and data["undated"]["total"] == 4000.0 and data["undated"]["included"]
    # Not CLP, foreign currency and ambiguous documents add to nothing and are counted apart.
    assert data["excluded"] == {
        "not_clp": 1, "ambiguous": 1, "foreign_currency": 1, "outside_date_range": 0, "row_limit": 0,
    }
    top = data["top_suppliers"]
    assert [(s["rut"], s["count"], s["total"]) for s in top] == [("76086428-5", 2, 4000.0), ("11111111-1", 1, 2000.0)]
    assert top[0]["name"] == "Proveedor Uno SpA (sintético)" and top[0]["share"] == 0.4
    assert top[0]["low_confidence"] == 1
    assert data["unidentified_supplier"]["count"] == 1  # the undated one has no RUT
    assert data["distribution"]["p50"] == 2500.0 and data["distribution"]["p25"] == 1750.0
    assert data["low_confidence_threshold"] == 0.7 and data["truncated"] is False


def test_date_range_project_and_field_filters(client: Any, books: dict[str, Any]) -> None:
    acct = books["acct"]
    feb = _summary(client, acct, "date_from=2026-02-01&date_to=2026-02-28")
    assert feb["kpis"]["count"] == 1 and feb["kpis"]["total"] == 2000.0
    assert [m["month"] for m in feb["monthly"]] == ["2026-02"]
    assert feb["undated"] == {**feb["undated"], "count": 0, "included": False}
    assert feb["excluded"]["outside_date_range"] == 1  # b: due in February, issued in January
    assert feb["filters"] == {"date_from": "2026-02-01", "date_to": "2026-02-28", "project_id": None, "field": None}
    # Months without documents inside the range are filled in with zero.
    wide = _summary(client, acct, "date_from=2025-12-01&date_to=2026-03-31")
    assert [(m["month"], m["count"]) for m in wide["monthly"]] == [
        ("2025-12", 0), ("2026-01", 2), ("2026-02", 1), ("2026-03", 0),
    ]
    # One named amount field: the net of a and of the formerly ambiguous document.
    neto = _summary(client, acct, "field=Monto_Neto")
    assert neto["kpis"]["count"] == 2 and neto["kpis"]["total"] == 1340.0
    assert neto["filters"]["field"] == "monto_neto"
    empty_project = acct.project("vacio")
    assert _summary(client, acct, f"project_id={empty_project}")["kpis"]["count"] == 0
    assert _summary(client, acct, f"project_id={books['project']}")["kpis"]["count"] == 4
    for query, code in (
        ("date_from=2026-03-01&date_to=2026-01-01", "DATE_RANGE_INVALID"),
        ("field=customer_name", "FIELD_NOT_AMOUNT"),
        ("field=tax_id", "FIELD_NOT_AMOUNT"),
    ):
        response = _get(client, acct, "summary", query)
        assert response.status_code == 422 and response.json()["detail"] == code


def test_outliers_name_the_document_and_value(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    for i, amount in enumerate((100, 110, 120, 130, 140)):
        _doc(acct, project, {"total_amount": amount, "fecha": f"2026-03-0{i + 1}"}, f"normal-{i}.pdf")
    big = _doc(acct, project, {"total_amount": 10000, "fecha": "2026-03-09"}, "grande.pdf")
    response = _get(client, acct, "outliers")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(o["document_id"], o["filename"], o["amount"], o["direction"]) for o in body["outliers"]] == [
        (big, "grande.pdf", 10000.0, "high"),
    ]
    assert body["outliers"][0]["date"] == "2026-03-09"
    assert body["distribution"]["upper_fence"] < 10000
    # Fewer than four values: no fences, no outliers.
    small = register("small")
    p = small.project()
    for amount in (1, 2, 1000):
        _doc(small, p, {"total_amount": amount}, f"{amount}.pdf")
    few = _get(client, small, "outliers").json()
    assert few["outliers"] == [] and few["distribution"]["upper_fence"] is None


def test_corrections_and_low_confidence_from_a_real_processing(client: Any, register: Any) -> None:
    acct = register()
    upload = acct.upload(acct.project()).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    data = _summary(client, acct)
    # The mock model reports total_amount 15000 with confidence 0.55, below the 0.70 threshold.
    assert data["kpis"]["count"] == 1 and data["kpis"]["total"] == 15000.0
    assert data["kpis"]["low_confidence"] == 1 and data["kpis"]["corrected"] == 0
    fields = client.get(
        f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}", headers=acct.headers
    ).json()["fields"]
    total = next(f for f in fields if f["name"] == "total_amount")
    patched = client.patch(
        f"/api/v1/extraction-fields/{total['id']}?organization_id={acct.org}&reason=prueba",
        content=json.dumps("$ 20.000"), headers={**acct.headers, "Content-Type": "application/json"},
    )
    assert patched.status_code == 200, patched.text
    data = _summary(client, acct)
    assert data["kpis"]["total"] == 20000.0
    assert data["kpis"]["corrected"] == 1 and data["kpis"]["low_confidence"] == 0


def test_corrected_synthetic_value_counts_once(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    _doc(acct, project, {"total_amount": {"value": 900, "original": 9000}, "fecha": "2026-05-02"})
    _doc(acct, project, {"total_amount": {"value": 500, "original": 500}, "fecha": "2026-05-03"})  # confirmed
    kpis = _summary(client, acct)["kpis"]
    assert kpis["total"] == 1400.0 and kpis["corrected"] == 1 and kpis["low_confidence"] == 0


def test_deleted_documents_never_count(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    _doc(acct, project, {"total_amount": 1000}, "vivo.pdf")
    # Index rows left behind for a deleted document still do not count.
    _doc(acct, project, {"total_amount": 999999}, "borrado.pdf", deleted=True)
    upload = acct.upload(project).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    assert _summary(client, acct)["kpis"]["total"] == 16000.0
    assert client.delete(
        f"/api/v1/documents/{upload['document_id']}?organization_id={acct.org}", headers=acct.headers
    ).status_code == 204
    data = _summary(client, acct)
    assert data["kpis"]["count"] == 1 and data["kpis"]["total"] == 1000.0
    exported = _get(client, acct, "export", "format=csv")
    assert "borrado.pdf" not in exported.text and upload["document_id"] not in exported.text


def test_projects_the_caller_cannot_see_are_excluded(client: Any, register: Any) -> None:
    owner = register("duena")
    visible, hidden = owner.project("visible"), owner.project("oculto")
    _doc(owner, visible, {"total_amount": 100}, "visible.pdf")
    hidden_doc = _doc(owner, hidden, {"total_amount": 5000, "rut_emisor": RUT_B}, "oculto.pdf")
    reader = register("lectora")
    reader_id = client.get("/api/v1/auth/me", headers=reader.headers).json()["id"]
    with SessionLocal.begin() as db:
        db.add(OrganizationMember(organization_id=uuid.UUID(owner.org), user_id=uuid.UUID(reader_id), role=Role.member))
    granted = client.put(
        f"/api/v1/projects/{visible}/members?organization_id={owner.org}",
        json={"user_id": reader_id, "access": "read"}, headers=owner.headers,
    )
    assert granted.status_code == 200, granted.text
    reader.org = owner.org
    data = _summary(client, reader)
    assert data["kpis"]["count"] == 1 and data["kpis"]["total"] == 100.0 and data["top_suppliers"] == []
    # Asking for the hidden project by id: the same 404 as a project that does not exist.
    for path in ("summary", "outliers", "export"):
        assert _get(client, reader, path, f"project_id={hidden}").status_code == 404
    assert hidden_doc not in _get(client, reader, "export").text
    assert _summary(client, owner)["kpis"]["total"] == 5100.0
    # An API key limited to one project sees only that project; it needs documents:read.
    key = client.post(
        f"/api/v1/api-keys?organization_id={owner.org}&name=finanzas&project_id={visible}",
        json=["documents:read"], headers=owner.headers,
    ).json()
    key_headers = {"Authorization": f"Bearer {key['key']}"}
    via_key = _get(client, owner, "summary", headers=key_headers)
    assert via_key.status_code == 200 and via_key.json()["kpis"]["total"] == 100.0
    # Exporting needs exports:read as well.
    assert _get(client, owner, "export", headers=key_headers).status_code == 403
    no_scope = client.post(
        f"/api/v1/api-keys?organization_id={owner.org}&name=otra&project_id={visible}",
        json=["exports:read"], headers=owner.headers,
    ).json()
    assert _get(client, owner, "summary", headers={"Authorization": f"Bearer {no_scope['key']}"}).status_code == 403


def test_two_organizations_never_see_each_other(client: Any, register: Any) -> None:
    alpha, beta = register("alfa"), register("beta")
    alpha_project, beta_project = alpha.project(), beta.project()
    alpha_doc = _doc(alpha, alpha_project, {"total_amount": 111, "rut_emisor": RUT_A, "fecha": "2026-01-01"}, "alfa.pdf")
    _doc(beta, beta_project, {"total_amount": 222, "rut_emisor": RUT_B, "fecha": "2026-01-01"}, "beta.pdf")
    assert _summary(client, alpha)["kpis"]["total"] == 111.0
    assert _summary(client, beta)["kpis"]["total"] == 222.0
    assert [s["rut"] for s in _summary(client, beta)["top_suppliers"]] == ["11111111-1"]
    # Another organization's id with my token: refused, for every endpoint.
    for path in ("summary", "outliers", "export"):
        forged = client.get(f"/api/v1/finance/{path}?organization_id={alpha.org}", headers=beta.headers)
        assert forged.status_code in (403, 404), path
    # Another organization's project id under my organization: the 404 of a missing project.
    for path in ("summary", "outliers", "export"):
        assert _get(client, beta, path, f"project_id={alpha_project}").status_code == 404
    export = _get(client, beta, "export", "format=csv").text
    assert alpha_doc not in export and "alfa.pdf" not in export and "222" in export
    assert client.get("/api/v1/finance/summary?organization_id=no-es-uuid", headers=beta.headers).status_code == 400


def test_csv_export_neutralizes_formulas_and_is_audited(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    risky = _doc(acct, project, {
        "total_amount": 1000, "fecha": "2026-04-01", "rut_emisor": RUT_A,
        "emisor_nombre": "=HYPERLINK(\"http://example.com\")",
    }, "=cmd.pdf")
    _doc(acct, project, {"total_amount": 2000}, "+suma.pdf")
    response = _get(client, acct, "export", "format=csv")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "finanzas.csv" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    by_id = {r["document_id"]: r for r in rows}
    assert by_id[risky]["filename"] == "'=cmd.pdf"
    assert by_id[risky]["supplier_name"].startswith("'=HYPERLINK")
    assert by_id[risky]["supplier_rut"] == "76086428-5" and by_id[risky]["month"] == "2026-04"
    assert by_id[risky]["amount_clp"] == "1000.0" and by_id[risky]["low_confidence"] == "False"
    assert {r["filename"] for r in rows} == {"'=cmd.pdf", "'+suma.pdf"}
    assert [r["month"] for r in rows if r["filename"] == "'+suma.pdf"] == ["sin fecha"]
    with SessionLocal() as db:
        actions = db.scalars(select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(acct.org))).all()
    assert "finance.export" in actions


def test_xlsx_export_has_documents_and_monthly_sheets(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    _doc(acct, project, {"total_amount": 1500, "fecha": "2026-06-10"}, "@junio.pdf")
    response = _get(client, acct, "export", "format=xlsx")
    assert response.status_code == 200, response.text
    book = load_workbook(io.BytesIO(response.content))
    assert book.sheetnames == ["Documentos", "Mensual"]
    docs = list(book["Documentos"].iter_rows(values_only=True))
    assert docs[0][0] == "document_id" and docs[1][1] == "'@junio.pdf" and docs[1][6] == 1500
    monthly = list(book["Mensual"].iter_rows(values_only=True))
    assert monthly[1][:3] == ("2026-06", 1, 1500)
    assert _get(client, acct, "export", "format=pdf").status_code == 422


def test_limits_report_truncation(client: Any, register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register()
    project = acct.project()
    for amount in (1, 2, 3):
        _doc(acct, project, {"total_amount": amount}, f"{amount}.pdf")
    monkeypatch.setattr(finance_stats, "MAX_DOCUMENTS", 2)
    data = _summary(client, acct)
    assert data["truncated"] is True and data["kpis"]["count"] == 2
    monkeypatch.setattr(finance_stats, "MAX_DOCUMENTS", 100)
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 1)
    assert _summary(client, acct)["truncated"] is True


def test_credit_notes_subtract_everywhere(client: Any, register: Any) -> None:
    acct = register("notas")
    project = acct.project()
    invoice = _doc(acct, project, {
        "total_amount": 1000, "tipo_dte": "33", "fecha": "2026-01-10", "rut_emisor": RUT_A,
    }, "factura.pdf")
    # Each signal that marks a credit note: the SII code, the written type, the document's category.
    by_code = _doc(acct, project, {
        "total_amount": 300, "tipo_dte": "61", "fecha": "2026-01-20", "rut_emisor": RUT_A,
    }, "nc-codigo.pdf")
    _doc(acct, project, {
        "monto_total": "$ 200", "document_type": "Nota de Crédito Electrónica", "fecha": "2026-02-02",
        "rut_emisor": RUT_B,
    }, "nc-nombre.pdf")
    _doc(acct, project, {"total_amount": 100, "fecha": "2026-02-03", "rut_emisor": RUT_B}, "nc-categoria.pdf",
         category="nota_credito")
    # The document's own DTE type wins over its category; a negative credit note keeps its sign.
    _doc(acct, project, {"total_amount": 500, "tipodte": 33, "fecha": "2026-02-04", "rut_emisor": RUT_B},
         "factura-mal-clasificada.pdf", category="nota_credito")
    _doc(acct, project, {"total_amount": -50, "tipo_documento": "61", "fecha": "2026-02-05"}, "nc-negativa.pdf")
    data = _summary(client, acct)
    kpis = data["kpis"]
    assert kpis["count"] == 6 and kpis["total"] == 850.0  # 1000 + 500 - 300 - 200 - 100 - 50
    assert kpis["credit_notes"] == 4 and kpis["credit_notes_total"] == -650.0
    months = {m["month"]: m for m in data["monthly"]}
    assert months["2026-01"]["total"] == 700.0 and months["2026-01"]["credit_notes"] == 1
    assert months["2026-02"]["total"] == 150.0 and months["2026-02"]["credit_notes"] == 3
    suppliers = {s["rut"]: s for s in data["top_suppliers"]}
    assert suppliers["76086428-5"]["total"] == 700.0 and suppliers["76086428-5"]["credit_notes"] == 1
    assert suppliers["11111111-1"]["total"] == 200.0  # 500 - 200 - 100
    assert data["unidentified_supplier"]["total"] == -50.0
    # Quantiles describe the size of the invoices; credit notes are counted apart.
    assert data["distribution"]["count"] == 2 and data["distribution"]["credit_notes"] == 4
    assert data["distribution"]["p50"] == 750.0
    rows = {r["document_id"]: r for r in csv.DictReader(io.StringIO(_get(client, acct, "export").text))}
    assert rows[by_code]["amount_clp"] == "-300.0" and rows[by_code]["credit_note"] == "True"
    assert rows[invoice]["amount_clp"] == "1000.0" and rows[invoice]["credit_note"] == "False"


def test_a_large_credit_note_is_not_an_outlier(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    for i, amount in enumerate((1000, 1100, 1200, 1300)):
        _doc(acct, project, {"total_amount": amount, "fecha": f"2026-03-0{i + 1}"}, f"f-{i}.pdf")
    _doc(acct, project, {"total_amount": 50000, "tipo_dte": "61", "fecha": "2026-03-09"}, "nc-grande.pdf")
    body = _get(client, acct, "outliers").json()
    assert body["outliers"] == [] and body["distribution"]["count"] == 4
    exported = list(csv.DictReader(io.StringIO(_get(client, acct, "export").text)))
    assert [r["outlier"] for r in exported if r["filename"] == "nc-grande.pdf"] == ["False"]


def test_row_cap_never_splits_a_document(client: Any, register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register()
    project = acct.project()
    # Three amount rows (iva, monto_neto, total_amount): with only some of them read, the document
    # would count its VAT or look ambiguous.
    older = datetime(2026, 1, 1, tzinfo=UTC)
    _doc(acct, project, {"total_amount": 1000, "monto_neto": 840, "iva": 160}, "partes.pdf", created_at=older)
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 1)
    data = _summary(client, acct)
    assert data["truncated"] is True and data["kpis"]["count"] == 0
    assert data["excluded"]["row_limit"] == 1 and data["excluded"]["ambiguous"] == 0
    # The newest documents come first and only whole documents count.
    _doc(acct, project, {"total_amount": 7}, "nuevo.pdf", created_at=datetime(2026, 6, 1, tzinfo=UTC))
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 3)
    data = _summary(client, acct)
    assert data["truncated"] is True and data["kpis"]["count"] == 1 and data["kpis"]["total"] == 7.0
    assert data["excluded"]["row_limit"] == 1
    # The cap on dates, RUTs and types works the same way: never a date without its currency.
    other = register("aux")
    p = other.project()
    _doc(other, p, {"total_amount": 9000, "fecha": "2026-01-01", "currency": "USD"}, "usd.pdf")
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 1)
    capped = _summary(client, other)
    assert capped["truncated"] is True and capped["kpis"]["count"] == 0 and capped["excluded"]["row_limit"] == 1
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 4)  # exactly the four amount rows
    whole = _summary(client, acct)
    assert whole["truncated"] is False and whole["kpis"]["count"] == 2 and whole["kpis"]["total"] == 1007.0
    assert whole["excluded"]["row_limit"] == 0


def test_credit_notes_and_row_cap_stay_inside_each_organization(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    alpha, beta = register("alfa-nc"), register("beta-nc")
    _doc(alpha, alpha.project(), {"total_amount": 1000, "rut_emisor": RUT_A}, "alfa.pdf")
    # Another organization's credit notes and rows never reach this one's totals or its row budget.
    for i in range(3):
        _doc(beta, beta.project(), {"total_amount": 400, "tipo_dte": "61", "rut_emisor": RUT_A}, f"beta-{i}.pdf",
             category="nota_credito")
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 1)
    data = _summary(client, alpha)
    assert data["truncated"] is False and data["kpis"]["total"] == 1000.0 and data["kpis"]["credit_notes"] == 0
    assert data["top_suppliers"][0]["total"] == 1000.0
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 50_000)
    assert _summary(client, beta)["kpis"]["total"] == -1200.0


def test_foreign_currency_never_mixes_with_pesos(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    _doc(acct, project, {"total_amount": 1000, "rut_emisor": RUT_A}, "clp.pdf")
    # An amount field that names another currency, with a plain number: not pesos.
    _doc(acct, project, {"total_usd": 5000, "rut_emisor": RUT_A}, "usd.pdf")
    _doc(acct, project, {"monto_uf": 30, "rut_emisor": RUT_A}, "uf.pdf")
    # Written forms of pesos are pesos.
    _doc(acct, project, {"total_amount": 200, "moneda": "PESO CL", "rut_emisor": RUT_A}, "peso-cl.pdf")
    _doc(acct, project, {"total_amount": 300, "moneda": "clp $", "rut_emisor": RUT_A}, "clp-signo.pdf")
    data = _summary(client, acct)
    assert data["kpis"]["total"] == 1500.0 and data["excluded"]["foreign_currency"] == 2
    assert [(s["rut"], s["count"], s["total"]) for s in data["top_suppliers"]] == [("76086428-5", 3, 1500.0)]


def test_rate_limit_applies(client: Any, register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import settings

    acct = register()
    monkeypatch.setattr(settings(), "rate_limit_api", 1)
    assert _get(client, acct, "summary").status_code == 200
    assert _get(client, acct, "summary").status_code == 429


# ---------------------------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------------------------


def _entry(amount: float, when: date | None = None, rut: str | None = None, name: str | None = None) -> Any:
    return finance_stats.Entry(
        document_id=uuid.uuid4(), filename="x.pdf", project_id=uuid.uuid4(), field_name="total_amount",
        amount=amount, low_confidence=False, corrected=False, when=when, supplier_rut=rut, supplier_name=name,
    )


def test_quantiles_and_describe() -> None:
    assert finance_stats.quantile([], 0.5) is None
    assert finance_stats.quantile([5.0], 0.9) == 5.0
    assert finance_stats.quantile([1.0, 2.0, 3.0, 4.0], 0.25) == 1.75
    assert finance_stats.quantile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5
    empty = finance_stats.describe([])
    assert empty == {"count": 0, "total": 0.0, "mean": None, "median": None, "min": None, "max": None,
                     "low_confidence": 0, "corrected": 0, "credit_notes": 0, "credit_notes_total": 0.0}
    assert finance_stats.describe([_entry(-100), _entry(300)])["mean"] == 100.0  # credit notes subtract


def test_monthly_fills_gaps_and_crosses_years() -> None:
    rows = finance_stats.monthly([_entry(1, date(2025, 11, 30)), _entry(2, date(2026, 2, 1))])
    assert [(r["month"], r["count"]) for r in rows] == [
        ("2025-11", 1), ("2025-12", 0), ("2026-01", 0), ("2026-02", 1),
    ]
    assert finance_stats.monthly([]) == []
    far = finance_stats.monthly([_entry(1, date(2000, 1, 1)), _entry(2, date(2026, 1, 1))])
    assert [r["month"] for r in far] == ["2000-01", "2026-01"]  # too wide to fill


def test_supplier_ranking_and_name_votes() -> None:
    entries = [_entry(10, rut="1-9", name="Uno"), _entry(10, rut="1-9", name="Uno"), _entry(5, rut="1-9", name="Otro"),
               _entry(40, rut="2-7"), _entry(1)]
    top, unknown = finance_stats.suppliers(entries, 1)
    assert top == [{**top[0], "rut": "2-7", "total": 40.0, "name": None}]
    top, _ = finance_stats.suppliers(entries, 5)
    assert top[1]["name"] == "Uno" and top[1]["count"] == 3
    assert unknown["count"] == 1


@pytest.mark.parametrize(
    ("name", "rank"),
    [("total_amount", 0), ("mnttotal", 0), ("total_neto", 1), ("subtotal", 2), ("monto_neto", 2), ("iva", 2)],
)
def test_amount_rank(name: str, rank: int) -> None:
    assert finance_stats.amount_rank(name) == rank


def test_name_rules() -> None:
    assert finance_stats.date_rank("fecha_emision") == 0 and finance_stats.date_rank("fecha") == 0
    assert finance_stats.date_rank("fecha_vencimiento") == 2 and finance_stats.date_rank("due_date") == 2
    assert finance_stats.date_rank("periodo") == 1
    assert finance_stats.is_supplier_name_field("emisor_nombre")
    assert finance_stats.is_supplier_name_field("issuer_name") and finance_stats.is_supplier_name_field("rznsoc")
    assert not finance_stats.is_supplier_name_field("receptor_nombre")
    assert not finance_stats.is_supplier_name_field("rut_emisor")
    assert finance_stats.is_amount_field("monto_total") and not finance_stats.is_amount_field("rut_emisor")
    assert finance_stats.normalize_field("  ") is None and finance_stats.normalize_field(" Total ") == "total"


@pytest.mark.parametrize(
    ("text", "clp"),
    [("clp", True), ("$", True), ("peso cl", True), ("clp $", True), ("pesos chilenos", True),
     ("usd", False), ("us$", False), ("uf", False), ("eur", False), ("", False)],
)
def test_currency_words(text: str, clp: bool) -> None:
    assert finance_stats.is_clp_text(text) is clp


def test_credit_note_signals() -> None:
    def row(name: str, text: str) -> Any:
        return type("Row", (), {"field_name": name, "value_text": field_index.normalize_text(text)})()

    assert finance_stats.is_credit_note([row("tipo_dte", "61")], None)
    assert finance_stats.is_credit_note([row("document_type", "Nota de Crédito de Exportación Electrónica")], None)
    assert not finance_stats.is_credit_note([row("tipo_dte", "56")], "nota_credito")  # debit note: type wins
    assert not finance_stats.is_credit_note([row("tipo_dte", "61"), row("tipo_documento", "33")], None)
    assert not finance_stats.is_credit_note([row("tipo", "nota de credito")], None)  # generic field not read
    assert finance_stats.is_credit_note([row("document_type", "otro")], "Credit-Note")
    assert not finance_stats.is_credit_note([], "invoice")


# ------------------------------------------------------------------------- nota 144 de QA (mejora 144)


@pytest.mark.parametrize(
    ("name", "amount"),
    [
        ("total_items", False), ("cantidad_items", False), ("num_items", False), ("totalitems", False),
        ("total_lineas", False), ("qty_total", False), ("monto_cantidad", False), ("item_count", False),
        ("monto_total", True), ("total_amount", True), ("discount_amount", True), ("total_neto", True),
        ("item_total", True),
    ],
)
def test_count_fields_are_not_amounts(name: str, amount: bool) -> None:
    assert finance_stats.is_amount_field(name) is amount


def test_item_count_never_becomes_the_document_amount(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    # Before: "total_items" outranked the net amount and the document counted 3 pesos.
    _doc(acct, project, {"monto_neto": 840, "total_items": 3, "rut_emisor": RUT_A}, "neto-items.pdf")
    _doc(acct, project, {"total_amount": 1000, "cantidad_items": 7, "num_items": 7}, "total-items.pdf")
    _doc(acct, project, {"cantidad_items": 5, "fecha": "2026-01-01"}, "solo-cantidad.pdf")
    data = _summary(client, acct)
    assert data["kpis"]["count"] == 2 and data["kpis"]["total"] == 1840.0
    assert data["excluded"]["ambiguous"] == 0 and data["excluded"]["not_clp"] == 0
    response = _get(client, acct, "summary", "field=total_items")
    assert response.status_code == 422 and response.json()["detail"] == "FIELD_NOT_AMOUNT"


def test_a_document_alone_over_the_row_cap_does_not_push_out_older_ones(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct = register()
    project = acct.project()
    _doc(acct, project, {"total_amount": 5}, "viejo.pdf", created_at=datetime(2026, 1, 1, tzinfo=UTC))
    _doc(acct, project, {"total_amount": 1000, "monto_neto": 840, "iva": 160}, "grande.pdf",
         created_at=datetime(2026, 2, 1, tzinfo=UTC))
    _doc(acct, project, {"total_amount": 7}, "nuevo.pdf", created_at=datetime(2026, 3, 1, tzinfo=UTC))
    monkeypatch.setattr(finance_stats, "MAX_ROWS", 2)
    data = _summary(client, acct)
    # The three-row document alone is over the cap: left out and counted, the other two still fit.
    assert data["truncated"] is True and data["excluded"]["row_limit"] == 1
    assert data["kpis"]["count"] == 2 and data["kpis"]["total"] == 12.0
    # A document that only crosses the cap with the newer ones still stops the reading there.
    _doc(acct, project, {"total_amount": 9}, "ultimo.pdf", created_at=datetime(2026, 4, 1, tzinfo=UTC))
    data = _summary(client, acct)
    assert data["kpis"]["count"] == 2 and data["kpis"]["total"] == 16.0 and data["excluded"]["row_limit"] == 2


@pytest.mark.parametrize(
    ("name", "foreign"),
    [
        ("total_usd", True), ("monto_uf", True), ("totalusd", True), ("montouf", True), ("valorclf", True),
        ("montoeuros", True), ("total_montousd", True), ("monto_refuerzo", False), ("refuerzo", False),
        ("total_bonus", False), ("montoopen", False), ("monto_total", False), ("uf", True), ("usdtotal", False),
    ],
)
def test_currency_written_together_with_the_name(name: str, foreign: bool) -> None:
    assert finance_stats._foreign_name(name) is foreign


def test_glued_currency_names_are_foreign_currency(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    _doc(acct, project, {"total_amount": 1000, "rut_emisor": RUT_A}, "clp.pdf")
    _doc(acct, project, {"totalusd": 5000, "rut_emisor": RUT_A}, "usd.pdf")
    _doc(acct, project, {"montouf": 30, "rut_emisor": RUT_A}, "uf.pdf")
    _doc(acct, project, {"monto_refuerzo": 700, "rut_emisor": RUT_A}, "refuerzo.pdf")
    data = _summary(client, acct)
    assert data["excluded"]["foreign_currency"] == 2
    assert data["kpis"]["count"] == 2 and data["kpis"]["total"] == 1700.0
