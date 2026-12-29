"""scripts/reindex_field_values.py recalculates the searchable values (document_field_index) of every
document with the current reader (app.values), without a migration. Datos sintéticos."""

import importlib.util
import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, select

from app import field_index, worker
from app.db import SessionLocal, engine
from app.models import Document, DocumentFieldIndex, ExtractionField, ExtractionRun, ProcessingJob

POSTGRES = engine.dialect.name == "postgresql"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "reindex_field_values.py"


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("reindex_field_values", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(capsys: Any, *args: str) -> dict[str, Any]:
    assert _script().main(list(args)) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _processed(acct: Any) -> str:
    upload = acct.upload(acct.project(f"p-{uuid.uuid4().hex[:8]}"), filename="a.pdf").json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    return str(upload["document_id"])


def _ids(client: Any, acct: Any, query: str) -> list[str]:
    response = client.get(f"/api/v1/documents?organization_id={acct.org}&{query}", headers=acct.headers)
    assert response.status_code == 200, response.text
    return [d["id"] for d in response.json()]


def _snapshot(document_id: str) -> list[tuple[Any, ...]]:
    with SessionLocal() as db:
        rows = db.scalars(select(DocumentFieldIndex).where(DocumentFieldIndex.document_id == uuid.UUID(document_id)))
        return sorted((str(r.id), str(r.field_id), r.field_name, r.value_text, r.value_number, r.value_date, r.rut)
                      for r in rows)


def _write_old_reading(document_id: str) -> None:
    """Replace the document's rows as an earlier reader wrote them: "12,500" read as 12500 pesos and a
    day-first date left unread. Written straight to the table, as rows from before the change are."""
    doc = uuid.UUID(document_id)
    with SessionLocal() as db:
        run = db.scalars(select(ExtractionRun).where(ExtractionRun.document_id == doc)).one()
        fields = {f.name: f for f in db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id))}
        fields["total_amount"].value = "12,500"
        fields["invoice_number"].value = "15/03/2026"
        db.execute(delete(DocumentFieldIndex).where(DocumentFieldIndex.document_id == doc))
        for field in fields.values():
            current = field_index.index_values(field.name, field.value)
            if field.name == "total_amount":
                current["value_number"] = 12500.0
            if field.name == "invoice_number":
                current["value_date"] = None
            db.add(DocumentFieldIndex(organization_id=run.organization_id, document_id=doc,
                                      extraction_run_id=run.id, field_id=field.id, **current))
        db.commit()


def _row(document_id: str, name: str) -> DocumentFieldIndex:
    with SessionLocal() as db:
        return db.scalars(select(DocumentFieldIndex).where(
            DocumentFieldIndex.document_id == uuid.UUID(document_id), DocumentFieldIndex.field_name == name)).one()


def test_rows_written_with_an_old_reading_get_the_current_reading(client: Any, register: Any, capsys: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    _write_old_reading(document_id)
    # The stale row answers the amount filter as 12.500 pesos.
    assert _ids(client, acct, "amount_min=10000") == [document_id]

    report = _run(capsys, "--organization-id", acct.org)
    assert report["documents_seen"] == 1 and report["changed"] == 1 and report["unchanged"] == 0
    assert report["dry_run"] is False

    assert _row(document_id, "total_amount").value_number == 12.5
    assert _row(document_id, "invoice_number").value_date == date(2026, 3, 15)
    assert _ids(client, acct, "amount_min=10000") == []
    assert _ids(client, acct, "amount_min=12&amount_max=13") == [document_id]
    assert _ids(client, acct, "date_from=2026-03-01&date_to=2026-03-31") == [document_id]


def test_dry_run_counts_changes_and_writes_nothing(client: Any, register: Any, capsys: Any) -> None:
    acct = register()
    stale = _processed(acct)
    fresh = _processed(acct)
    _write_old_reading(stale)
    before = _snapshot(stale), _snapshot(fresh)

    report = _run(capsys, "--organization-id", acct.org, "--dry-run")
    assert report["dry_run"] is True
    assert report["documents_seen"] == 2 and report["changed"] == 1 and report["unchanged"] == 1
    assert (_snapshot(stale), _snapshot(fresh)) == before
    assert _row(stale, "total_amount").value_number == 12500.0


def test_a_second_run_changes_nothing(client: Any, register: Any, capsys: Any) -> None:
    acct = register()
    stale = _processed(acct)
    fresh = _processed(acct)
    _write_old_reading(stale)
    fresh_rows = _snapshot(fresh)

    first = _run(capsys, "--organization-id", acct.org, "--batch-size", "1")
    assert first["changed"] == 1 and first["unchanged"] == 1
    # An unchanged document keeps its very rows (same ids), not a rewritten copy.
    assert _snapshot(fresh) == fresh_rows
    after_first = _snapshot(stale)

    second = _run(capsys, "--organization-id", acct.org, "--batch-size", "1")
    assert second["documents_seen"] == 2 and second["changed"] == 0 and second["unchanged"] == 2
    assert _snapshot(stale) == after_first

    # Over every organization too: once fixed, nothing is left to change.
    _run(capsys)
    assert _run(capsys)["changed"] == 0


def test_another_organization_is_left_alone(client: Any, register: Any, capsys: Any) -> None:
    owner = register("tenant-a")
    other = register("tenant-b")
    mine = _processed(owner)
    theirs = _processed(other)
    _write_old_reading(mine)
    _write_old_reading(theirs)
    untouched = _snapshot(theirs)

    report = _run(capsys, "--organization-id", owner.org)
    assert report["documents_seen"] == 1 and report["changed"] == 1
    assert _row(mine, "total_amount").value_number == 12.5
    assert _snapshot(theirs) == untouched
    assert _row(theirs, "total_amount").value_number == 12500.0


def test_deleted_documents_are_skipped(client: Any, register: Any, capsys: Any) -> None:
    acct = register()
    document_id = _processed(acct)
    assert client.delete(
        f"/api/v1/documents/{document_id}?organization_id={acct.org}", headers=acct.headers
    ).status_code == 204
    assert _snapshot(document_id) == []

    report = _run(capsys, "--organization-id", acct.org)
    assert report["documents_seen"] == 0 and report["changed"] == 0
    # The deleted document stays out of search: no rows come back for it.
    assert _snapshot(document_id) == []


def test_a_document_without_a_completed_run_is_counted_as_skipped(client: Any, register: Any, capsys: Any) -> None:
    acct = register()
    upload = acct.upload(acct.project("p"), filename="a.pdf").json()  # queued, never processed
    report = _run(capsys, "--organization-id", acct.org)
    assert report["documents_seen"] == 1 and report["skipped_no_completed_run"] == 1 and report["changed"] == 0
    assert _snapshot(str(upload["document_id"])) == []


def test_refresh_document_needs_the_documents_organization(client: Any, register: Any) -> None:
    owner = register("tenant-a")
    other = register("tenant-b")
    mine = _processed(owner)
    _write_old_reading(mine)
    with SessionLocal() as db:
        outcome = field_index.refresh_document(db, uuid.UUID(other.org), uuid.UUID(mine))
        db.commit()
    assert outcome == "missing"
    assert _row(mine, "total_amount").value_number == 12500.0


@pytest.mark.skipif(not POSTGRES, reason="row locks need PostgreSQL (TEST_DATABASE_URL); SQLite has none")
@pytest.mark.parametrize("held", ["document", "job", "field"])
def test_a_document_in_use_is_skipped_as_busy_without_waiting(
    client: Any, register: Any, capsys: Any, held: str
) -> None:
    acct = register()
    document_id = _processed(acct)
    _write_old_reading(document_id)
    doc = uuid.UUID(document_id)
    model: Any = {"document": Document, "job": ProcessingJob, "field": ExtractionField}[held]
    with SessionLocal() as other:
        # Another transaction (a delete, a finishing worker, a correction) holds the row.
        if held == "field":
            run_id = other.scalars(select(ExtractionRun.id).where(ExtractionRun.document_id == doc)).one()
            where = ExtractionField.extraction_run_id == run_id
        else:
            where = (model.id if held == "document" else model.document_id) == doc
        assert other.scalars(select(model.id).where(where).limit(1).with_for_update()).first() is not None
        report = _run(capsys, "--organization-id", acct.org)
        assert report["skipped_busy"] == 1 and report["changed"] == 0
        other.rollback()
    assert _row(document_id, "total_amount").value_number == 12500.0
    assert _run(capsys, "--organization-id", acct.org)["changed"] == 1
    assert _row(document_id, "total_amount").value_number == 12.5
