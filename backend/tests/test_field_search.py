"""Búsqueda por valores extraídos (DocuMind 2.0, etapa A): normalización, filtros y aislamiento.

GET /api/v1/documents filtra por RUT, folio, campo/valor, rango de montos y rango de fechas sobre el
índice normalizado de la última extracción de cada documento (app.field_index). Datos sintéticos.
"""

import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from alembic import command
from app import field_index, worker
from app.db import Base, SessionLocal
from app.models import DocumentFieldIndex


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (15000, 15000.0),
        (12.5, 12.5),
        ("1.234.567", 1234567.0),
        ("$ 1.234.567", 1234567.0),
        ("CLP 1.234.567", 1234567.0),
        ("1.234.567,50", 1234567.5),
        ("1,234,567.50", 1234567.5),
        ("1,234,567", 1234567.0),
        ("12,500", 12.5),
        ("1.234", 1234.0),
        ("USD 1.000", None),
        ("US$ 10", None),
        ("UF 30,5", None),
        ("1.000 EUR", None),
        ("-12,5", -12.5),
        ("0.234", 0.234),
        ("12345678-5", None),
        ("2026-01-15", None),
        ("15.01.2026", None),
        ("1.23.4", None),
        ("abc", None),
        ("", None),
        (True, None),
        (None, None),
        ([1, 2], None),
    ],
)
def test_parse_number_reads_chilean_and_international_amounts(raw: Any, expected: float | None) -> None:
    assert field_index.parse_number(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-01-15", date(2026, 1, 15)),
        ("2026-01-15T10:00:00Z", date(2026, 1, 15)),
        ("15-01-2026", date(2026, 1, 15)),
        ("15/01/2026", date(2026, 1, 15)),
        ("15.01.2026", date(2026, 1, 15)),
        ("31/02/2026", None),
        ("enero 2026", None),
        (20260115, None),
    ],
)
def test_parse_date_reads_iso_and_day_first_dates(raw: Any, expected: date | None) -> None:
    assert field_index.parse_date(raw) == expected


def test_index_values_fold_text_and_never_read_a_rut_as_an_amount() -> None:
    assert field_index.index_values("Customer_Name", "  Juan   PÉREZ ") == {
        "field_name": "customer_name", "value_text": "juan perez",
        "value_number": None, "value_date": None, "rut": None,
    }
    rut = field_index.index_values("rut_emisor", "76.086.428-5")
    assert rut["rut"] == "76086428-5" and rut["value_number"] is None
    assert field_index.index_values("x", {"a": 1})["value_text"] is None
    assert field_index.index_values("x", 15000.0)["value_text"] == "15000"


def _processed(acct: Any, filename: str = "a.pdf") -> str:
    upload = acct.upload(acct.project(filename.replace(".", "-")), filename=filename).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    return str(upload["document_id"])


def _ids(client: Any, acct: Any, query: str) -> list[str]:
    response = client.get(f"/api/v1/documents?organization_id={acct.org}&{query}", headers=acct.headers)
    assert response.status_code == 200, response.text
    return [d["id"] for d in response.json()]


def _fields(client: Any, acct: Any, document_id: str) -> dict[str, dict[str, Any]]:
    data = client.get(
        f"/api/v1/documents/{document_id}/extraction?organization_id={acct.org}", headers=acct.headers
    ).json()
    return {f["name"]: f for f in data["fields"]}


def _patch(client: Any, acct: Any, field_id: str, value: object) -> None:
    response = client.patch(
        f"/api/v1/extraction-fields/{field_id}?organization_id={acct.org}&reason=test",
        content=json.dumps(value), headers={**acct.headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 200, response.text


def test_processing_indexes_the_latest_extraction(client: Any, register: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    with SessionLocal() as db:
        rows = db.scalars(select(DocumentFieldIndex).where(DocumentFieldIndex.document_id == uuid.UUID(document_id))).all()
        by_name = {r.field_name: r for r in rows}
    assert by_name["total_amount"].value_number == 15000.0
    assert by_name["customer_name"].value_text == "juan perez"
    assert by_name["invoice_number"].value_text == "test-001"


def test_filters_by_field_value_amount_and_folio(client: Any, register: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    assert _ids(client, acct, "field=customer_name&value=JUAN PEREZ") == [document_id]
    assert _ids(client, acct, "value=juan pérez") == [document_id]
    assert _ids(client, acct, "field=customer_name&value=Ana") == []
    assert _ids(client, acct, "field=total_amount") == [document_id]
    assert _ids(client, acct, "amount_min=10000&amount_max=20000") == [document_id]
    assert _ids(client, acct, "amount_min=15001") == []
    assert _ids(client, acct, "field=total_amount&amount_max=14999") == []
    assert _ids(client, acct, "folio=test-001") == [document_id]
    assert _ids(client, acct, "folio=TEST-002") == []
    # Combined with the existing filters (AND).
    assert _ids(client, acct, "amount_min=1&status=COMPLETED") == [document_id]
    assert _ids(client, acct, "amount_min=1&status=FAILED") == []


def test_a_correction_is_searchable_and_the_model_value_is_not(client: Any, register: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    fields = _fields(client, acct, document_id)
    _patch(client, acct, fields["total_amount"]["id"], "$ 1.234.567")
    _patch(client, acct, fields["customer_name"]["id"], "76.086.428-5")
    _patch(client, acct, fields["invoice_number"]["id"], "15/03/2026")
    assert _ids(client, acct, "amount_min=1000000") == [document_id]
    assert _ids(client, acct, "amount_max=20000") == []
    assert _ids(client, acct, "rut=76086428-5") == [document_id]
    assert _ids(client, acct, "rut=76.086.428-5") == [document_id]
    assert _ids(client, acct, "date_from=2026-03-01&date_to=2026-03-31") == [document_id]
    assert _ids(client, acct, "date_from=2026-04-01") == []


def test_bad_filters_are_refused(client: Any, register: Any) -> None:
    acct = register()
    url = f"/api/v1/documents?organization_id={acct.org}"
    for query, code in (
        ("rut=12345678-9", "RUT_INVALID"),
        ("amount_min=10&amount_max=1", "AMOUNT_RANGE_INVALID"),
        ("date_from=2026-02-01&date_to=2026-01-01", "DATE_RANGE_INVALID"),
    ):
        response = client.get(f"{url}&{query}", headers=acct.headers)
        assert response.status_code == 422 and response.json()["detail"] == code


def test_deleted_documents_lose_their_searchable_values_and_restore_brings_them_back(
    client: Any, register: Any
) -> None:
    acct = register()
    document_id = _processed(acct)
    assert client.delete(
        f"/api/v1/documents/{document_id}?organization_id={acct.org}", headers=acct.headers
    ).status_code == 204
    with SessionLocal() as db:
        assert db.scalars(select(DocumentFieldIndex).where(DocumentFieldIndex.document_id == uuid.UUID(document_id))).all() == []
    restored = client.post(f"/api/v1/documents/{document_id}/restore?organization_id={acct.org}", headers=acct.headers)
    assert restored.status_code == 200, restored.text
    assert _ids(client, acct, "amount_min=1") == [document_id]


def test_filters_never_reach_another_organization(client: Any, register: Any) -> None:
    owner = register("tenant-a")
    other = register("tenant-b")
    mine = _processed(owner)
    theirs = _processed(other)
    for query in ("amount_min=1", "folio=TEST-001", "value=juan perez", "field=total_amount"):
        assert _ids(client, owner, query) == [mine]
        assert _ids(client, other, query) == [theirs]
    # The organization comes from the caller's membership, not from the parameter.
    forged = client.get(f"/api/v1/documents?organization_id={owner.org}&amount_min=1", headers=other.headers)
    assert forged.status_code in (403, 404)


def test_project_access_still_applies_to_value_filters(client: Any, register: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    assert _ids(client, acct, "amount_min=1") == [document_id]
    other_project = acct.project("vacio")
    assert _ids(client, acct, f"project_id={other_project}&amount_min=1") == []


def test_alembic_0018_backfills_the_index_and_downgrades(
    client: Any, register: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from app.core import settings

    acct = register()
    document_id = _processed(acct)
    with SessionLocal() as db:
        expected = {
            (r.field_name, r.value_text, r.value_number)
            for r in db.scalars(select(DocumentFieldIndex).where(DocumentFieldIndex.document_id == uuid.UUID(document_id)))
        }
        source = db.get_bind()
    db_url = f"sqlite:///{(tmp_path / 'mig0018.db').as_posix()}"
    copy = create_engine(db_url)
    Base.metadata.create_all(copy)
    # Copy the rows the backfill reads (organizations through extraction fields), parents first.
    with source.connect() as src, copy.begin() as dst:
        for table in Base.metadata.sorted_tables:
            if table.name == "document_field_index":
                continue
            rows = [dict(r._mapping) for r in src.execute(table.select())]
            if rows:
                dst.execute(table.insert(), rows)
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.stamp(cfg, "0018_document_field_index")
        command.downgrade(cfg, "0017_job_spent_usage")
        assert "document_field_index" not in set(inspect(create_engine(db_url)).get_table_names())
        command.upgrade(cfg, "head")
        with create_engine(db_url).connect() as conn:
            table = DocumentFieldIndex.__table__
            rows = conn.execute(select(table.c.field_name, table.c.value_text, table.c.value_number)).all()
        assert {tuple(r) for r in rows} == expected
    finally:
        monkeypatch.undo()
        settings.cache_clear()


def test_name_rules_skip_generic_number_and_tax_fields() -> None:
    folio = (field_index.FOLIO_CONTAINS, (), field_index.FOLIO_EXACT)
    assert field_index.name_matches("folio", *folio) and field_index.name_matches("n_folio", *folio)
    assert field_index.name_matches("invoice_number", *folio)
    for other in ("phone_number", "numero_cuenta", "account_number", "nro_telefono"):
        assert not field_index.name_matches(other, *folio), other
    amount = (field_index.AMOUNT_CONTAINS, field_index.AMOUNT_TOKENS)
    for name in ("total_amount", "mnttotal", "monto_iva", "iva", "monto_neto", "valor"):
        assert field_index.name_matches(name, *amount), name
    for name in ("tax_id", "actividad_economica", "rut_emisor"):
        assert not field_index.name_matches(name, *amount), name


def test_rut_in_text_needs_the_whole_rut() -> None:
    assert field_index.rut_in_text("Emisor RUT 12.345.678-5, Santiago", "12345678-5")
    assert field_index.rut_in_text("rut:12345678-5", "12345678-5")
    assert not field_index.rut_in_text("RUT 112345678-5", "12345678-5")
    assert not field_index.rut_in_text("ref 812.345.678-5", "12345678-5")


def test_folio_filter_ignores_a_phone_number_field(client: Any, register: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    fields = _fields(client, acct, document_id)
    # The mock's invoice_number is TEST-001; a phone-like value in customer_name must not count as a folio.
    _patch(client, acct, fields["customer_name"]["id"], "TEST-001")
    _patch(client, acct, fields["invoice_number"]["id"], "F-9")
    assert _ids(client, acct, "folio=TEST-001") == []
    assert _ids(client, acct, "folio=F-9") == [document_id]


def test_amounts_in_another_currency_are_not_in_amount_ranges(client: Any, register: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    fields = _fields(client, acct, document_id)
    _patch(client, acct, fields["total_amount"]["id"], "USD 15.000")
    assert _ids(client, acct, "amount_min=1") == []
    assert _ids(client, acct, "field=total_amount&value=usd 15.000") == [document_id]


def test_rut_in_page_text_is_matched_whole(client: Any, register: Any) -> None:
    from app.evaluation.pdfgen import digital_pdf

    acct = register()
    project = acct.project("ruts")
    exact = acct.upload(project, digital_pdf([["Proveedor RUT 12.345.678-5, factura de prueba sintetica"]]), "a.pdf").json()
    longer = acct.upload(project, digital_pdf([["Referencia 112.345.678-5 de un documento sintetico"]]), "b.pdf").json()
    for up in (exact, longer):
        worker.process_document.run(up["job_id"])  # type: ignore[attr-defined]
    assert _ids(client, acct, "rut=12.345.678-5") == [exact["document_id"]]
