"""Searchable index of extracted field values (DocuMind 2.0, etapa A: búsqueda con filtros).

Extracted values are stored as JSON exactly as the model or a reviewer wrote them ("$1.234.567",
"15/01/2026", "12.345.678-5"), which SQL cannot compare as amounts, dates or RUTs. This module keeps
one normalized row per field of each document's latest completed extraction in
``document_field_index``:

* ``value_text``: lower case, accents folded, spaces collapsed (exact-match filters, e.g. folio);
* ``value_number``: the value read as an amount in pesos (``app.values``, the shared reader);
* ``value_date``: the value read as a calendar date (``app.values``);
* ``rut``: the canonical RUT (``12345678-5``) when the value is a valid one.

A value that cannot be read as a number, date or RUT leaves that column empty: nothing is guessed.
Rows are replaced when a new extraction is saved, updated when a person corrects a field, and
deleted with the document's derived text (soft delete) or the document itself (purge).
``refresh_document`` rewrites them with the current readers when the readers change
(``scripts/reindex_field_values.py``).
"""

import unicodedata
import uuid
from datetime import date
from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import rut as rut_module
from app import values
from app.models import (
    Document,
    DocumentFieldIndex,
    ExtractionField,
    ExtractionRun,
    ProcessingJob,
    RunStatus,
)

MAX_TEXT = 256
# Field names that hold an amount, used when an amount filter names no field.
# A hint in AMOUNT_CONTAINS may appear anywhere in the name (mnttotal, total_amount, monto_neto); one in
# AMOUNT_TOKENS only as a whole "_"-separated part (iva, monto_iva), so "activa" or "tax_id" never count.
AMOUNT_CONTAINS = ("total", "monto", "amount", "importe")
AMOUNT_TOKENS = ("iva", "neto", "valor")
# Field names that hold a document number, used by the folio filter: names containing "folio", plus these
# exact names. Generic parts such as "number" or "numero" alone (phone_number, numero_cuenta) never count.
FOLIO_CONTAINS = ("folio",)
FOLIO_EXACT = (
    "invoice_number", "document_number", "numero_factura", "numero_documento", "nro_factura",
    "nro_documento", "num_documento", "num_factura",
)

def normalize_text(value: Any) -> str | None:
    """Comparable text form of a scalar value, or None for empty and non-scalar values."""
    if value is None or isinstance(value, (dict, list)):
        return None
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = str(value)
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = " ".join(folded.lower().split())
    return folded[:MAX_TEXT] or None


def parse_number(value: Any) -> float | None:
    """Read an amount in Chilean pesos with the shared reader (``app.values.read_amount``).

    1234567, "1.234.567", "$ 1.234.567,50", "1,234,567.50", "-12,5", "(1.234)", "3.000 pesos". A lone
    comma is the decimal mark ("12,500" is 12.5). Only pesos are amounts for the range filters: a value
    marked with another currency or unit (USD, US$, EUR, UF...) is None, so they never mix; so is
    anything that is not clearly one number (dates, RUTs, ranges, words)."""
    amount = values.read_amount(value)
    if amount is None or amount.currency not in (None, "$", "CLP"):
        return None
    return float(amount.number)


def parse_date(value: Any) -> date | None:
    """Read a calendar date with the shared reader (``app.values.read_date``): 2026-01-15 (also with
    a time), 15-01-2026, 15/01/2026, 15.01.2026, "15 de enero de 2026"; a date object as it is."""
    return values.read_date(value)


def parse_rut(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return rut_module.normalize(value.strip())


def index_values(name: str, value: Any) -> dict[str, Any]:
    """The normalized columns for one field value."""
    rut = parse_rut(value)
    return {
        "field_name": name.strip().lower()[:MAX_TEXT],
        "value_text": normalize_text(value),
        # A RUT ("12.345.678-5") is never also read as an amount.
        "value_number": None if rut else parse_number(value),
        "value_date": parse_date(value),
        "rut": rut,
    }


def _row(run: ExtractionRun, field: ExtractionField) -> DocumentFieldIndex:
    return DocumentFieldIndex(
        organization_id=run.organization_id,
        document_id=run.document_id,
        extraction_run_id=run.id,
        field_id=field.id,
        **index_values(field.name, field.value),
    )


def name_matches(field_name: str, contains: tuple[str, ...], tokens: tuple[str, ...] = (),
                 exact: tuple[str, ...] = ()) -> bool:
    """Python twin of the SQL name test in ``routers.documents``: same rules, for tests and callers."""
    parts = field_name.split("_")
    return any(h in field_name for h in contains) or any(t in parts for t in tokens) or field_name in exact


def rut_in_text(text: str, canonical: str) -> bool:
    """Whether a page text holds this RUT as a whole RUT, in any spelling (not inside a longer number)."""
    return any(rut_module.normalize(m.group(0)) == canonical for m in rut_module.PATTERN.finditer(text))


def drop_document(db: Session, document_id: uuid.UUID) -> None:
    db.execute(delete(DocumentFieldIndex).where(DocumentFieldIndex.document_id == document_id))


def index_run(db: Session, run: ExtractionRun) -> int:
    """Make ``run`` the indexed extraction of its document. Returns the rows written.

    Call after the run's fields are flushed. Only a completed run is indexed; the document's
    previous rows are replaced in the same transaction."""
    drop_document(db, run.document_id)
    if run.status != RunStatus.completed:
        return 0
    fields = db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id)).all()
    for field in fields:
        db.add(_row(run, field))
    return len(fields)


def update_field(db: Session, run: ExtractionRun, field: ExtractionField) -> None:
    """Reflect a person's correction. A field of a run that is not the indexed one is left alone.

    It looks the row up by field id only: call it after the caller has authorized the field, as
    ``PATCH /extraction-fields/{id}`` does."""
    row = db.scalar(select(DocumentFieldIndex).where(DocumentFieldIndex.field_id == field.id))
    if row is None:
        return
    for key, value in index_values(field.name, field.value).items():
        setattr(row, key, value)


def _latest_completed_run(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> ExtractionRun | None:
    return db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.document_id == document_id,
            ExtractionRun.organization_id == organization_id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc())
        .limit(1)
    )


def reindex_document(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> int:
    """Index the latest completed run of one document (backfill and repair)."""
    run = _latest_completed_run(db, organization_id, document_id)
    if run is None:
        drop_document(db, document_id)
        return 0
    return index_run(db, run)


RefreshOutcome = Literal["changed", "unchanged", "no_completed_run", "missing", "busy"]


def _stored_key(row: DocumentFieldIndex) -> tuple[Any, ...]:
    return (row.extraction_run_id, row.field_name, row.value_text, row.value_number, row.value_date, row.rut)


def _fresh_key(run: ExtractionRun, field: ExtractionField) -> tuple[Any, ...]:
    columns = index_values(field.name, field.value)
    return (run.id, columns["field_name"], columns["value_text"], columns["value_number"], columns["value_date"],
            columns["rut"])


def _all_locked(db: Session, query: Any) -> bool:
    """Lock every row of ``query`` (one id column) without waiting; False when another transaction holds one."""
    return len(db.scalars(query.with_for_update(skip_locked=True)).all()) == len(db.scalars(query).all())


def refresh_document(
    db: Session, organization_id: uuid.UUID, document_id: uuid.UUID, *, dry_run: bool = False
) -> RefreshOutcome:
    """Bring one live document's rows up to date with the current readers (``app.values``).

    The rows a fresh write would make from the document's latest completed run (with the people's
    corrections, which live in the fields) are compared with the stored ones; only when they differ is
    the document reindexed, through ``index_run``, the same path a new extraction takes. So running it
    twice changes nothing the second time, and a document whose rows are already right keeps them.

    Outcomes: ``missing`` (no live document with this id in this organization: deleted, or another
    organization's) and ``no_completed_run`` touch nothing. With ``dry_run`` nothing is written and
    nothing is locked. Otherwise the document, its processing jobs and the run's fields are locked
    first, before the latest run is read, so a delete, a new version, a reprocess, a finishing worker
    or a correction waits for the caller's commit instead of being overwritten with older values. The
    locks never wait: when another transaction holds one of those rows the outcome is ``busy`` and
    nothing is written (run it again later). The caller commits.
    """
    live = select(Document.id).where(
        Document.id == document_id, Document.organization_id == organization_id, Document.deleted_at.is_(None)
    )
    if not dry_run:
        # Upload of a new version and reprocess lock the document before adding a job, so once it is
        # held the jobs below are all the jobs that can finish in this transaction.
        if db.scalar(live.with_for_update(skip_locked=True)) is None:
            return "busy" if db.scalar(live) is not None else "missing"
        jobs = select(ProcessingJob.id).where(
            ProcessingJob.document_id == document_id, ProcessingJob.organization_id == organization_id
        )
        if not _all_locked(db, jobs):
            return "busy"
    elif db.scalar(live) is None:
        return "missing"
    run = _latest_completed_run(db, organization_id, document_id)
    if run is None:
        return "no_completed_run"
    field_ids = select(ExtractionField.id).where(ExtractionField.extraction_run_id == run.id)
    if not dry_run and not _all_locked(db, field_ids):
        return "busy"
    fields = db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id)).all()
    fresh = {field.id: _fresh_key(run, field) for field in fields}
    stored = {
        row.field_id: _stored_key(row)
        for row in db.scalars(select(DocumentFieldIndex).where(
            DocumentFieldIndex.document_id == document_id, DocumentFieldIndex.organization_id == organization_id))
    }
    if fresh == stored:
        return "unchanged"
    if not dry_run:
        index_run(db, run)
    return "changed"
