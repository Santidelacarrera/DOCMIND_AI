"""Tributario chileno (DocuMind 2.0, M19): folios repetidos, cuadratura de IVA, RUT, proveedores y libro de
compras, con evidencia por valor y aislamiento entre organizaciones.

DATOS SINTÉTICOS: todos los RUT, folios, razones sociales y montos de este archivo son inventados para las
pruebas. Los RUT válidos se calculan con app.rut (módulo 11); los inválidos cambian su dígito verificador.
"""

import csv
import io
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app import field_index, rut, tax_cl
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
from tests.conftest import Account

SYNTHETIC = "SINTÉTICO"


def valid_rut(body: str) -> str:
    """A synthetic RUT with its real modulo-11 check digit."""
    return f"{body}-{rut.check_digit(body)}"


def invalid_rut(body: str) -> str:
    """The same synthetic body with a wrong check digit."""
    good = rut.check_digit(body)
    wrong = "1" if good != "1" else "2"
    return f"{body}-{wrong}"


EMISOR_A = valid_rut("76111111")
EMISOR_B = valid_rut("77222222")
RECEPTOR = valid_rut("11333333")


def dte(**overrides: Any) -> dict[str, Any]:
    """Fields of a synthetic factura electrónica that squares: 100.000 + 19.000 = 119.000."""
    fields: dict[str, Any] = {
        "tipo_dte": "33",
        "folio": "1001",
        "fecha_emision": "2026-03-10",
        "emisor_nombre": f"Proveedor {SYNTHETIC} A SpA",
        "emisor_rut": EMISOR_A,
        "receptor_nombre": f"Cliente {SYNTHETIC} Ltda",
        "receptor_rut": RECEPTOR,
        "monto_neto": 100000,
        "iva": 19000,
        "monto_total": 119000,
    }
    fields.update(overrides)
    return {k: v for k, v in fields.items() if v is not None}


def add_document(acct: Any, project_id: str, fields: dict[str, Any], *, filename: str = "dte.pdf",
                 no_evidence: tuple[str, ...] = ()) -> str:
    """Upload a (blank) document and attach a completed synthetic extraction, indexed like the worker does."""
    response = acct.upload(project_id, filename=filename)
    assert response.status_code in (201, 202), response.text
    document_id = response.json()["document_id"]
    with SessionLocal() as db:
        run = ExtractionRun(
            organization_id=uuid.UUID(acct.org), document_id=uuid.UUID(document_id),
            provider="synthetic-test", status=RunStatus.completed, result=fields,
        )
        db.add(run)
        db.flush()
        for name, value in fields.items():
            evidence = name not in no_evidence
            db.add(ExtractionField(
                extraction_run_id=run.id, name=name, original_value=value, value=value,
                page_number=1 if evidence else None,
                source_text=f"{name}: {value}" if evidence else None,
                evidence_status="exact" if evidence else "not_found",
            ))
        db.flush()
        field_index.index_run(db, run)
        db.commit()
    return str(document_id)


def get(client: Any, acct: Any, path: str, query: str = "", org: str | None = None) -> Any:
    response = client.get(f"/api/v1/tax/cl/{path}?organization_id={org or acct.org}&{query}", headers=acct.headers)
    return response


def review(client: Any, acct: Any, query: str = "") -> dict[str, Any]:
    response = get(client, acct, "review", query)
    assert response.status_code == 200, response.text
    return response.json()


def of_type(data: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [f for f in data["findings"] if f["type"] == kind]


# ------------------------------------------------------------------------------------- pure functions


def value(name: str, raw: Any, *, evidence: bool = True) -> tax_cl.Value:
    cols = field_index.index_values(name, raw)
    return tax_cl.Value(
        field=cols["field_name"], raw=raw, text=cols["value_text"], number=cols["value_number"],
        day=cols["value_date"], rut=cols["rut"], page=1 if evidence else None,
        snippet=f"{name}: {raw}" if evidence else None,
    )


def doc_of(fields: dict[str, Any], doc_id: str = "d1") -> tax_cl.TaxDocument:
    doc = tax_cl.TaxDocument(doc_id, f"{doc_id}.pdf", "p1")
    doc.values, doc.lines = tax_cl.assign_roles(value(k, v) for k, v in fields.items())
    return doc


def run_checks(fields: dict[str, Any]) -> tax_cl.Review:
    result = tax_cl.Review()
    doc = doc_of(fields)
    tax_cl.check_iva(result, doc)
    tax_cl.check_total(result, doc)
    tax_cl.check_ruts(result, doc)
    return result


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("33", "33"),
        ("33 — Factura Electrónica", "33"),
        ("Nota de Crédito Electrónica", "61"),
        ("FACTURA NO AFECTA O EXENTA ELECTRÓNICA", "34"),
        ("boleta exenta", "41"),
        ("Documento raro", "documento raro"),
    ],
)
def test_dte_type_code_reads_codes_and_sii_names(raw: str, code: str) -> None:
    assert tax_cl.dte_type_code(raw) == code


def test_folio_key_ignores_leading_zeros_and_case() -> None:
    assert tax_cl.folio_key("000123") == tax_cl.folio_key("123") == "123"
    assert tax_cl.folio_key(" A-12 ") == tax_cl.folio_key("a-12")


def test_rut_problem_explains_the_check_digit() -> None:
    assert tax_cl.rut_problem(EMISOR_A) is None
    bad = invalid_rut("76111111")
    assert f"módulo 11 da {rut.check_digit('76111111')}" in str(tax_cl.rut_problem(bad))
    assert "no tiene forma de RUT" in str(tax_cl.rut_problem("sin rut"))


def test_rut_problem_with_non_ascii_digits_says_it_is_not_a_rut() -> None:
    fullwidth = "".join(chr(0xFF10 + int(c)) if c.isdigit() else c for c in "12.345.678-5")
    arabic_body = "".join(chr(0x0660 + int(c)) if c.isdigit() else c for c in "12.345.678") + "-5"
    for value in (fullwidth, arabic_body):
        problem = str(tax_cl.rut_problem(value))
        assert "no tiene forma de RUT" in problem and "módulo 11" not in problem


def test_roles_prefer_the_template_name_and_count_detail_lines() -> None:
    doc = doc_of({"invoice_number": "X-9", "folio": "77", "total_amount": 5, "monto_total": 6,
                  "detalle": [{"item": 1}, {"item": 2}, {"item": 3}]})
    assert doc.values["folio"].raw == "77"
    assert doc.values["total"].raw == 6
    assert doc.lines == 3


def test_iva_that_squares_has_no_findings() -> None:
    result = run_checks(dte())
    assert result.findings == [] and result.not_evaluable == []


@pytest.mark.parametrize(
    ("neto", "iva", "flagged"),
    [
        (1000, 190, False),   # exacto
        (1000, 191, False),   # +1 peso: en el límite de la tolerancia
        (1000, 189, False),   # -1 peso
        (1000, 192, True),    # +2 pesos
        (1003, 190, False),   # 190,57 redondeado hacia abajo
        (1003, 191, False),   # 190,57 redondeado hacia arriba
        (1003, 189, True),    # diferencia -1,57
        (1003, 192, True),    # diferencia +1,43
    ],
)
def test_iva_rounding_tolerance_is_one_peso(neto: int, iva: int, flagged: bool) -> None:
    result = run_checks(dte(monto_neto=neto, iva=iva, monto_total=neto + iva))
    assert bool([f for f in result.findings if f["type"] == "iva_descuadre"]) is flagged


def test_tolerance_grows_with_detail_lines() -> None:
    lines = [{"item": i} for i in range(3)]
    assert run_checks(dte(monto_neto=1000, iva=193, monto_total=1193, detalle=lines)).findings == []
    flagged = run_checks(dte(monto_neto=1000, iva=194, monto_total=1194, detalle=lines)).findings
    assert flagged[0]["type"] == "iva_descuadre" and flagged[0]["details"]["tolerancia"] == 3


def test_total_above_the_sum_without_exento_is_not_evaluable() -> None:
    result = run_checks(dte(monto_total=125000))
    assert result.findings == []
    assert result.not_evaluable[0]["check"] == "total"
    assert "exento" in result.not_evaluable[0]["reason"]


def test_total_below_the_sum_is_a_finding_with_three_values() -> None:
    result = run_checks(dte(monto_total=110000))
    (finding,) = result.findings
    assert finding["type"] == "total_descuadre"
    assert finding["details"] == {
        "neto": 100000, "iva": 19000, "suma": 119000, "total": 110000, "diferencia": -9000, "tolerancia": 1,
    }
    roles = [e["role"] for e in finding["documents"][0]["evidence"]]
    assert roles == ["neto", "iva", "total"]


def test_total_with_exento_and_additional_taxes_squares() -> None:
    fields = dte(monto_exento=5000, impuesto_adicional=2000, monto_total=126000)
    assert run_checks(fields).findings == []
    off = run_checks(dte(monto_exento=5000, monto_total=130000)).findings
    assert off[0]["type"] == "total_descuadre" and off[0]["details"]["diferencia"] == 6000


def test_exempt_document_without_iva_is_not_an_error() -> None:
    result = run_checks(dte(tipo_dte="34", monto_neto=None, iva=None, monto_exento=50000, monto_total=50000))
    assert result.findings == [] and result.not_evaluable == []


def test_exempt_document_with_iva_is_flagged() -> None:
    result = run_checks(dte(tipo_dte="34", monto_neto=None, iva=9500, monto_exento=50000, monto_total=59500))
    assert [f["type"] for f in result.findings] == ["iva_en_exento", "total_descuadre"]


def test_missing_or_unreadable_values_are_not_evaluable_not_errors() -> None:
    result = run_checks(dte(iva=None, monto_neto="USD 100"))
    assert result.findings == []
    reasons = [(n["check"], n["reason"]) for n in result.not_evaluable]
    assert ("iva", "El monto neto no se puede leer como monto en pesos: 'USD 100'.") in reasons
    assert ("iva", "Falta el IVA.") in reasons


def test_exempt_iva_without_evidence_is_not_evaluable() -> None:
    result = tax_cl.Review()
    doc = tax_cl.TaxDocument("d1", "d1.pdf", "p1")
    fields = dte(tipo_dte="34", monto_neto=None, iva=9500, monto_exento=50000, monto_total=50000)
    doc.values, doc.lines = tax_cl.assign_roles(value(k, v, evidence=k != "iva") for k, v in fields.items())
    tax_cl.check_iva(result, doc)
    assert result.findings == [] and result.not_evaluable[0]["check"] == "iva"


def test_value_without_evidence_never_becomes_a_finding() -> None:
    result = tax_cl.Review()
    doc = tax_cl.TaxDocument("d1", "d1.pdf", "p1")
    fields = dte(iva=1, emisor_rut=invalid_rut("76111111"))
    doc.values, doc.lines = tax_cl.assign_roles(
        value(k, v, evidence=k not in ("iva", "emisor_rut")) for k, v in fields.items()
    )
    tax_cl.check_iva(result, doc)
    tax_cl.check_ruts(result, doc)
    assert result.findings == []
    assert {n["check"] for n in result.not_evaluable} == {"iva", "rut"}


# ------------------------------------------------------------------------------------- endpoints


def test_repeated_folio_of_the_same_issuer_is_found_with_evidence(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    first = add_document(acct, project, dte(folio="000123"), filename="f1.pdf")
    second = add_document(acct, project, dte(folio="123", monto_neto=200000, iva=38000, monto_total=238000),
                          filename="f2.pdf")
    other_issuer = add_document(acct, project, dte(folio="123", emisor_rut=EMISOR_B), filename="f3.pdf")
    credit_note = add_document(acct, project, dte(folio="123", tipo_dte="61"), filename="nc.pdf")
    data = review(client, acct)
    (finding,) = of_type(data, "folio_repetido")
    ids = {d["document_id"] for d in finding["documents"]}
    assert ids == {first, second}
    assert other_issuer not in ids and credit_note not in ids
    assert finding["details"] == {"emisor_rut": EMISOR_A, "folio": "123", "tipo_dte": "33"}
    evidence = {e["role"]: e for e in finding["documents"][0]["evidence"]}
    assert evidence["folio"]["page"] == 1 and evidence["folio"]["snippet"].startswith("folio: ")
    assert data["documents_reviewed"] == 4


def test_folio_without_type_is_compared_with_every_type(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    typed = add_document(acct, project, dte(folio="55"))
    untyped = add_document(acct, project, dte(folio="55", tipo_dte=None))
    (finding,) = of_type(review(client, acct), "folio_repetido")
    assert {d["document_id"] for d in finding["documents"]} == {typed, untyped}


def test_same_folio_of_different_issuers_is_not_a_finding(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    add_document(acct, project, dte(folio="9"))
    add_document(acct, project, dte(folio="9", emisor_rut=EMISOR_B))
    assert of_type(review(client, acct), "folio_repetido") == []


def test_iva_mismatch_and_invalid_ruts_over_the_api(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    off = add_document(acct, project, dte(iva=18000, monto_total=118000))
    bad_rut = add_document(acct, project, dte(folio="2", emisor_rut=invalid_rut("76111111"),
                                              receptor_rut="no informado"))
    data = review(client, acct)
    (iva,) = of_type(data, "iva_descuadre")
    assert iva["documents"][0]["document_id"] == off
    assert iva["details"]["iva_esperado"] == 19000 and iva["details"]["diferencia"] == -1000
    assert "$18.000" in iva["message"] and "$19.000" in iva["message"]
    ruts = of_type(data, "rut_invalido")
    assert {r["details"]["role"] for r in ruts} == {"emisor_rut", "receptor_rut"}
    assert all(r["documents"][0]["document_id"] == bad_rut for r in ruts)
    # The document with the invalid issuer RUT cannot be compared by folio: said, not guessed.
    assert any(n["document_id"] == bad_rut and n["check"] == "folio" for n in data["not_evaluable"])


def test_documents_that_are_not_chilean_tax_documents_are_ignored(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("contratos")
    add_document(acct, project, {"contract_title": f"Contrato {SYNTHETIC}", "total_amount": 5000})
    data = review(client, acct)
    assert data["documents_reviewed"] == 0 and data["not_evaluable"] == []


def test_date_and_project_filters(client: Any, register: Any) -> None:
    acct = register()
    march = acct.project("marzo")
    april = acct.project("abril")
    add_document(acct, march, dte(folio="1", fecha_emision="2026-03-10"))
    late = add_document(acct, april, dte(folio="1", fecha_emision="15/04/2026"))
    add_document(acct, april, dte(folio="3", fecha_emision=None))
    assert review(client, acct)["documents_reviewed"] == 3
    data = review(client, acct, "date_from=2026-04-01&date_to=2026-04-30")
    assert data["documents_reviewed"] == 1 and data["filters"]["date_from"] == "2026-04-01"
    assert of_type(data, "folio_repetido") == []
    assert review(client, acct, f"project_id={april}")["documents_reviewed"] == 2
    supplier = get(client, acct, "suppliers", f"project_id={april}&date_from=2026-04-01").json()
    assert supplier["documents_reviewed"] == 1 and late
    assert get(client, acct, "review", "date_from=2026-05-01&date_to=2026-04-01").status_code == 422


def test_deleted_documents_are_excluded(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    keep = add_document(acct, project, dte(folio="7"))
    soft = add_document(acct, project, dte(folio="7"))
    via_api = add_document(acct, project, dte(folio="7"))
    assert len(of_type(review(client, acct), "folio_repetido")[0]["documents"]) == 3
    response = client.delete(f"/api/v1/documents/{via_api}?organization_id={acct.org}", headers=acct.headers)
    assert response.status_code == 204
    with SessionLocal() as db:  # deleted_at alone, index rows kept: the query itself must exclude it
        row = db.get(Document, uuid.UUID(soft))
        assert row is not None
        row.deleted_at = datetime.now(UTC)
        db.commit()
    data = review(client, acct)
    assert data["documents_reviewed"] == 1 and of_type(data, "folio_repetido") == []
    export = get(client, acct, "export", "format=csv").text
    assert keep in export and soft not in export and via_api not in export


def test_suppliers_group_by_issuer_and_credit_notes_subtract(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    add_document(acct, project, dte(folio="1", fecha_emision="2026-01-05"))
    add_document(acct, project, dte(folio="2", fecha_emision="2026-02-20", monto_neto=50000, iva=9500,
                                    monto_total=59500))
    add_document(acct, project, dte(folio="3", tipo_dte="61", fecha_emision="2026-02-25", monto_neto=10000,
                                    iva=1900, monto_total=11900))
    add_document(acct, project, dte(folio="1", emisor_rut=EMISOR_B, emisor_nombre="Otro", iva=None,
                                    monto_total=100000))
    add_document(acct, project, dte(folio="4", emisor_rut="sin rut"))
    response = get(client, acct, "suppliers")
    assert response.status_code == 200, response.text
    data = response.json()
    by_rut = {s["emisor_rut"]: s for s in data["suppliers"]}
    a = by_rut[EMISOR_A]
    assert a["documents"] == 3 and a["credit_notes"] == 1
    assert (a["neto"], a["iva"], a["total"]) == (140000, 26600, 166600)
    assert (a["date_from"], a["date_to"]) == ("2026-01-05", "2026-02-25")
    assert a["razon_social"] == f"Proveedor {SYNTHETIC} A SpA"
    assert by_rut[EMISOR_B]["missing"]["iva"] == 1
    assert data["documents_without_valid_issuer_rut"] == 1
    assert [s["emisor_rut"] for s in data["suppliers"]] == [EMISOR_A, EMISOR_B]


def test_export_is_a_purchase_book_with_neutralized_formulas(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    doc = add_document(acct, project, dte(emisor_nombre="=HYPERLINK(\"http://x.invalid\",\"clic\")",
                                          folio="+77"), filename="=evil.pdf")
    response = get(client, acct, "export", "format=csv")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "libro_compras.csv" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == tax_cl.EXPORT_COLUMNS
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["razon_social"].startswith("'=") and row["folio"] == "'+77"
    assert row["documento"].startswith("'=") and row["documento_id"] == doc
    assert (row["tipo"], row["fecha"], row["rut_emisor"]) == ("33", "2026-03-10", EMISOR_A)
    assert (row["neto"], row["iva"], row["total"]) == ("100000", "19000", "119000")

    xlsx = get(client, acct, "export", "format=xlsx")
    assert xlsx.status_code == 200
    sheet = load_workbook(io.BytesIO(xlsx.content)).active
    assert sheet is not None
    cells = [c.value for c in next(sheet.iter_rows(min_row=2, max_row=2))]
    assert cells[4].startswith("'=") and cells[7] == 19000 and cells[8] == 119000
    assert get(client, acct, "export", "format=pdf").status_code == 422
    with SessionLocal() as db:
        actions = db.scalars(select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(acct.org))).all()
    assert actions.count("tax_cl.export") == 2


def test_two_organizations_never_see_each_other(client: Any, register: Any) -> None:
    victim, attacker = register("victima"), register("atacante")
    victim_project = victim.project("compras")
    secret = add_document(victim, victim_project, dte(folio="1", emisor_nombre="Secreto Victima"))
    add_document(victim, victim_project, dte(folio="1"))
    own_project = attacker.project("propio")
    add_document(attacker, own_project, dte(folio="1", emisor_rut=EMISOR_B))
    for path in ("review", "suppliers", "export"):
        own = get(client, attacker, path)
        assert own.status_code == 200
        assert secret not in own.text and "Secreto Victima" not in own.text and EMISOR_A not in own.text
        # Another organization's id: refused by membership.
        assert get(client, attacker, path, org=victim.org).status_code == 403
        # Another organization's project through the attacker's own organization: same 404 as missing.
        crossed = get(client, attacker, path, f"project_id={victim_project}")
        assert crossed.status_code == 404 and secret not in crossed.text
        assert get(client, attacker, path, f"project_id={uuid.uuid4()}").status_code == 404
    assert review(client, attacker)["documents_reviewed"] == 1
    assert len(of_type(review(client, victim), "folio_repetido")) == 1


def test_project_visibility_inside_one_organization(client: Any, register: Any) -> None:
    owner = register("dueno")
    granted, hidden = owner.project("visible"), owner.project("oculto")
    add_document(owner, granted, dte(folio="1"))
    secret = add_document(owner, hidden, dte(folio="1", emisor_nombre="Proyecto Oculto"))
    member = register("miembro")
    user_id = client.get("/api/v1/auth/me", headers=member.headers).json()["id"]
    with SessionLocal.begin() as db:
        db.add(OrganizationMember(organization_id=uuid.UUID(owner.org), user_id=uuid.UUID(user_id), role=Role.member))
    as_member = Account(client, member.token, owner.org, member.email)
    assert review(client, as_member)["documents_reviewed"] == 0
    response = client.put(
        f"/api/v1/projects/{granted}/members?organization_id={owner.org}",
        json={"user_id": user_id, "access": "read"}, headers=owner.headers,
    )
    assert response.status_code == 200, response.text
    data = review(client, as_member)
    assert data["documents_reviewed"] == 1 and secret not in str(data) and "Proyecto Oculto" not in str(data)
    assert get(client, as_member, "suppliers", f"project_id={hidden}").status_code == 404
    # An API key limited to one project sees only that project, and needs exports:read to export.
    key = client.post(
        f"/api/v1/api-keys?organization_id={owner.org}&name=k&project_id={granted}",
        json=["documents:read"], headers=owner.headers,
    ).json()["key"]
    as_key = Account(client, key, owner.org, "")
    assert review(client, as_key)["documents_reviewed"] == 1
    assert get(client, as_key, "export").status_code == 403


def test_load_documents_marks_truncation(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("compras")
    for folio in ("1", "2", "3"):
        add_document(acct, project, dte(folio=folio))
    with SessionLocal() as db:
        docs, truncated = tax_cl.load_documents(db, uuid.UUID(acct.org), [uuid.UUID(project)], limit=2)
    assert len(docs) == 2 and truncated


# ------------------------------------------------------------------------- nota 127 de QA (mejora 127)


@pytest.mark.parametrize(
    ("raw", "is_dte"),
    [
        ("33", True), ("61 - Nota de crédito", True), ("Factura Electrónica", True), ("boleta", True),
        ("Nota de Débito", True), ("Contrato de arriendo", False), ("contrato", False), ("Póliza", False),
        ("330", False), ("99", False),
    ],
)
def test_is_dte_type_only_for_sii_document_types(raw: str, is_dte: bool) -> None:
    assert tax_cl.is_dte_type(raw) is is_dte


def test_generic_type_field_fills_the_role_only_with_a_dte_type() -> None:
    contract = doc_of({"tipo": "Contrato de arriendo", "total": 5000})
    assert "tipo" not in contract.values and contract.tipo is None
    policy = doc_of({"tipo_documento": "Póliza de seguro", "monto_total": 100})
    assert policy.tipo is None
    assert doc_of({"tipo": "Factura Electrónica"}).tipo == "33"
    assert doc_of({"tipo_documento": "Nota de crédito"}).tipo == "61"
    # The DTE-specific names keep their value as written, recognized or not.
    assert doc_of({"tipo_dte": "Documento raro"}).tipo == "documento raro"


def test_generic_type_of_a_contract_never_enters_review_suppliers_or_book(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project("mixto")
    add_document(acct, project, {
        "tipo": f"Contrato de arriendo {SYNTHETIC}", "total": 5000, "fecha": "2026-03-01",
    }, filename="contrato.pdf")
    add_document(acct, project, {"tipo_documento": "Póliza", "monto_total": 900}, filename="poliza.pdf")
    invoice = add_document(acct, project, {
        "tipo": "Factura Electrónica", "folio": "55", "fecha_emision": "2026-03-02", "emisor_rut": EMISOR_A,
        "receptor_rut": RECEPTOR, "monto_neto": 1000, "iva": 190, "monto_total": 1190,
    }, filename="factura.pdf")
    data = review(client, acct)
    assert data["documents_reviewed"] == 1
    assert {n["document_id"] for n in data["not_evaluable"]} <= {invoice}
    suppliers = get(client, acct, "suppliers").json()
    assert suppliers["documents_reviewed"] == 1
    assert [s["emisor_rut"] for s in suppliers["suppliers"]] == [EMISOR_A]
    rows = list(csv.reader(io.StringIO(get(client, acct, "export", "format=csv").text)))
    assert len(rows) == 2 and rows[1][0] == "33" and rows[1][-1] == invoice


@pytest.mark.parametrize(
    ("raw", "label"),
    [
        ("CLP", "CLP"), ("PESO CL", "CLP"), ("$", "CLP"), ("DOLAR USA", "USD"), ("USD", "USD"),
        ("Euro", "EUR"), ("UF", "UF"), ("CLF", "UF"), ("peso mexicano", "PESO MEXICANO"),
    ],
)
def test_currency_label(raw: str, label: str) -> None:
    assert tax_cl.currency_label(raw) == label


def test_suppliers_never_add_another_currency_to_the_pesos() -> None:
    clp = doc_of(dte(folio="1"), "clp")
    # An export invoice whose currency field says dollars: "12,500" is twelve thousand five hundred.
    by_field = doc_of(dte(folio="2", tipo_dte="110", moneda="DOLAR USA", monto_neto=None, iva=None,
                          monto_exento="12,500", monto_total="12,500"), "usd-campo")
    # No currency field, but the amounts are written in dollars.
    by_amount = doc_of(dte(folio="3", tipo_dte="110", monto_neto=None, iva=None, monto_exento="US$ 300",
                           monto_total="US$ 300"), "usd-monto")
    in_uf = doc_of(dte(folio="4", moneda="UF", monto_neto=10, iva="1,9", monto_total="11,9"), "uf")
    assert tax_cl.document_currency(clp) == "CLP"
    assert tax_cl.document_currency(by_field) == tax_cl.document_currency(by_amount) == "USD"
    data = tax_cl.suppliers([clp, by_field, by_amount, in_uf])
    assert data["currency"] == "CLP" and data["documents_foreign_currency"] == 3
    (row,) = data["suppliers"]
    assert row["documents"] == 4 and row["documents_clp"] == 1 and row["documents_foreign_currency"] == 3
    # Pesos: only the CLP invoice; nothing converted, nothing counted as missing pesos.
    assert (row["neto"], row["iva"], row["total"]) == (100000, 19000, 119000)
    assert row["missing"] == {"neto": 0, "iva": 0, "exento": 1, "total": 0}
    usd, uf = row["foreign_currency"]["USD"], row["foreign_currency"]["UF"]
    assert usd["documents"] == 2 and usd["total"] == 12800 and usd["exento"] == 12800
    assert uf["documents"] == 1 and (uf["neto"], uf["iva"], uf["total"]) == (10, 1.9, 11.9)


def test_foreign_credit_note_subtracts_inside_its_own_currency() -> None:
    invoice = doc_of(dte(folio="1", tipo_dte="110", moneda="USD", monto_neto=None, iva=None,
                         monto_exento=1000, monto_total=1000), "f")
    credit = doc_of(dte(folio="2", tipo_dte="112", moneda="USD", monto_neto=None, iva=None,
                        monto_exento=200, monto_total=200), "nc")
    (row,) = tax_cl.suppliers([invoice, credit])["suppliers"]
    assert row["total"] == 0 and row["foreign_currency"]["USD"]["total"] == 800 and row["credit_notes"] == 1
