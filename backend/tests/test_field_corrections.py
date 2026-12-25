"""Historial completo de correcciones por campo (DocuMind 2.0, etapa A). Datos sintéticos."""

import json
import uuid
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from alembic import command
from app import worker
from app.db import Base, SessionLocal
from app.models import ExtractionField, ExtractionFieldCorrection


def _processed(acct: Any) -> tuple[str, dict[str, dict[str, Any]]]:
    upload = acct.upload(acct.project()).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    return str(upload["document_id"]), _fields(acct, str(upload["document_id"]))


def _fields(acct: Any, document_id: str) -> dict[str, dict[str, Any]]:
    data = acct.client.get(
        f"/api/v1/documents/{document_id}/extraction?organization_id={acct.org}", headers=acct.headers
    ).json()
    return {f["name"]: f for f in data["fields"]}


def _patch(acct: Any, field_id: str, value: object, reason: str | None = None, headers: Any = None) -> Any:
    url = f"/api/v1/extraction-fields/{field_id}?organization_id={acct.org}"
    if reason:
        url += f"&reason={reason}"
    return acct.client.patch(
        url, content=json.dumps(value),
        headers={**(headers or acct.headers), "Content-Type": "application/json"},
    )


def _history(acct: Any, field_id: str, headers: Any = None) -> Any:
    return acct.client.get(
        f"/api/v1/extraction-fields/{field_id}/history?organization_id={acct.org}", headers=headers or acct.headers
    )


def test_every_correction_is_kept_in_order(client: Any, register: Any) -> None:
    acct = register()
    document_id, fields = _processed(acct)
    field_id = fields["total_amount"]["id"]
    assert _patch(acct, field_id, 15500, "ocr_misread").status_code == 200
    assert _patch(acct, field_id, 15550, "typo").status_code == 200
    assert _patch(acct, field_id, 15550).status_code == 200  # confirmation of the current value

    history = _history(acct, field_id)
    assert history.status_code == 200
    body = history.json()
    assert body["original_value"] == 15000 and body["value"] == 15550
    steps = [(c["previous_value"], c["new_value"], c["reason"], c["changed"]) for c in body["corrections"]]
    assert steps == [
        (15000, 15500, "ocr_misread", True),
        (15500, 15550, "typo", True),
        (15550, 15550, "unspecified", False),
    ]
    assert all(c["corrected_by"] == acct.email and c["corrected_at"] for c in body["corrections"])
    assert all(c["corrected_by_user_id"] for c in body["corrections"])
    assert _fields(acct, document_id)["total_amount"]["correction_count"] == 3
    assert _fields(acct, document_id)["customer_name"]["correction_count"] == 0


def test_a_field_never_corrected_has_an_empty_history(client: Any, register: Any) -> None:
    acct = register()
    _, fields = _processed(acct)
    body = _history(acct, fields["customer_name"]["id"]).json()
    assert body["corrections"] == [] and body["value"] == body["original_value"] == "Juan Pérez"


def test_history_is_isolated_between_organizations(client: Any, register: Any) -> None:
    owner = register("tenant-a")
    other = register("tenant-b")
    _, fields = _processed(owner)
    field_id = fields["total_amount"]["id"]
    _patch(owner, field_id, 1, "x")
    # Another organization's member, with their own org id or with the owner's, sees nothing.
    assert other.client.get(
        f"/api/v1/extraction-fields/{field_id}/history?organization_id={other.org}", headers=other.headers
    ).status_code == 404
    assert other.client.get(
        f"/api/v1/extraction-fields/{field_id}/history?organization_id={owner.org}", headers=other.headers
    ).status_code in (403, 404)
    assert _history(owner, str(uuid.uuid4())).status_code == 404


def test_history_of_a_deleted_document_is_hidden_and_purge_removes_it(client: Any, register: Any) -> None:
    from app.models import Document
    from app.retention import hard_delete_document

    acct = register()
    document_id, fields = _processed(acct)
    field_id = fields["total_amount"]["id"]
    _patch(acct, field_id, 1, "x")
    assert client.delete(
        f"/api/v1/documents/{document_id}?organization_id={acct.org}", headers=acct.headers
    ).status_code == 204
    assert _history(acct, field_id).status_code == 404
    with SessionLocal() as db:
        document = db.get(Document, uuid.UUID(document_id))
        assert document is not None
        hard_delete_document(db, document)
        db.commit()
        left = db.scalars(
            select(ExtractionFieldCorrection).where(ExtractionFieldCorrection.document_id == uuid.UUID(document_id))
        ).all()
        assert left == []


def test_alembic_0019_backfills_the_last_known_correction(
    client: Any, register: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from app.core import settings

    acct = register()
    _, fields = _processed(acct)
    field_id = uuid.UUID(fields["total_amount"]["id"])
    _patch(acct, str(field_id), 999, "legacy")
    with SessionLocal() as db:
        source = db.get_bind()
        stored = db.get(ExtractionField, field_id)
        assert stored is not None
    db_url = f"sqlite:///{(tmp_path / 'mig0019.db').as_posix()}"
    copy = create_engine(db_url)
    Base.metadata.create_all(copy)
    with source.connect() as src, copy.begin() as dst:
        for table in Base.metadata.sorted_tables:
            if table.name in ("extraction_field_corrections", "document_field_index"):
                continue
            rows = [dict(r._mapping) for r in src.execute(table.select())]
            if rows:
                dst.execute(table.insert(), rows)
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.stamp(cfg, "0019_extraction_field_corrections")
        command.downgrade(cfg, "0018_document_field_index")
        assert "extraction_field_corrections" not in set(inspect(create_engine(db_url)).get_table_names())
        command.upgrade(cfg, "head")
        table = ExtractionFieldCorrection.__table__
        with create_engine(db_url).connect() as conn:
            rows = conn.execute(
                select(table.c.field_id, table.c.previous_value, table.c.new_value, table.c.reason)
            ).all()
        assert [tuple(r) for r in rows] == [(field_id, 15000, 999, "legacy")]
    finally:
        monkeypatch.undo()
        settings.cache_clear()


def test_an_api_key_gets_the_user_id_but_not_the_email(client: Any, register: Any) -> None:
    acct = register()
    _, fields = _processed(acct)
    field_id = fields["total_amount"]["id"]
    _patch(acct, field_id, 1, "x")
    secret = client.post(
        f"/api/v1/api-keys?organization_id={acct.org}&name=integracion", json=["documents:read"], headers=acct.headers
    ).json()["key"]
    steps = _history(acct, field_id, headers={"Authorization": f"Bearer {secret}"}).json()["corrections"]
    assert steps[0]["corrected_by"] is None and steps[0]["corrected_by_user_id"]
    assert _history(acct, field_id).json()["corrections"][0]["corrected_by"] == acct.email
