"""Searchable index of extracted field values (DocuMind 2.0, etapa A: búsqueda con filtros).

Extracted values are stored as JSON exactly as the model or a reviewer wrote them ("$1.234.567",
"15/01/2026", "12.345.678-5"), which SQL cannot compare as amounts, dates or RUTs. This module keeps
one normalized row per field of each document's latest completed extraction in
``document_field_index``:

* ``value_text``: lower case, accents folded, spaces collapsed (exact-match filters, e.g. folio);
* ``value_number``: the value read as an amount, Chilean and international formats;
* ``value_date``: the value read as a calendar date;
* ``rut``: the canonical RUT (``12345678-5``) when the value is a valid one.

A value that cannot be read as a number, date or RUT leaves that column empty: nothing is guessed.
Rows are replaced when a new extraction is saved, updated when a person corrects a field, and
deleted with the document's derived text (soft delete) or the document itself (purge).
"""

import re
import unicodedata
import uuid
from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import rut as rut_module
from app.models import DocumentFieldIndex, ExtractionField, ExtractionRun, RunStatus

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

_NUMBER_CHARS = re.compile(r"^[+-]?[\d.,]+$")
# Only Chilean pesos are read as amounts: "$" and "CLP" are dropped, and a value marked with another
# currency or unit (USD, US$, EUR, €, UF...) is not an amount for the range filters, so they never mix.
_CLP = re.compile(r"(?i)\bclp\b|\$|\s")
_FOREIGN = re.compile(r"(?i)\b(?:usd|us|eur|uf|utm|ars|pen|mxn|cop|brl|gbp)\b|[€£]|us\$")
_DATE_PATTERNS = (
    (re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?$"), ("y", "m", "d")),
    (re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$"), ("d", "m", "y")),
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
    """Read an amount in Chilean pesos: 1234567, "1.234.567", "$ 1.234.567,50", "1,234,567.50", "-12,5".

    A single comma is always the decimal separator, as in Chile ("12,500" is 12.5); a single dot followed
    by three digits is a thousands separator ("1.234" is 1234). Returns None for anything that is not
    clearly one number (dates, RUTs, ranges, words) and for values in another currency."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    if _FOREIGN.search(value):
        return None
    raw = _CLP.sub("", value.strip())
    if not raw or not _NUMBER_CHARS.match(raw) or not any(ch.isdigit() for ch in raw):
        return None
    sign = -1.0 if raw.startswith("-") else 1.0
    raw = raw.lstrip("+-")
    dots, commas = raw.count("."), raw.count(",")
    if dots and commas:
        # The separator that comes last is the decimal one.
        decimal = "." if raw.rfind(".") > raw.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        if raw.count(decimal) > 1:
            return None
        integer, fraction = raw.split(decimal)
        if not _grouped(integer, thousands):
            return None
        raw = integer.replace(thousands, "") + "." + fraction
    elif dots or commas:
        sep = "." if dots else ","
        parts = raw.split(sep)
        thousands_dot = sep == "." and len(parts) == 2 and len(parts[1]) == 3 and parts[0] not in ("", "0")
        if len(parts) > 2 or thousands_dot:
            # 1.234.567, 1,234,567 or 1.234: thousands separators.
            if not _grouped(raw, sep):
                return None
            raw = raw.replace(sep, "")
        else:
            raw = raw.replace(sep, ".")
    try:
        return sign * float(raw)
    except ValueError:
        return None


def _grouped(integer: str, sep: str) -> bool:
    groups = integer.split(sep)
    return 1 <= len(groups[0]) <= 3 and groups[0].isdigit() and all(len(g) == 3 and g.isdigit() for g in groups[1:])


def parse_date(value: Any) -> date | None:
    """Read a calendar date: 2026-01-15 (also with a time), 15-01-2026, 15/01/2026, 15.01.2026."""
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    for pattern, order in _DATE_PATTERNS:
        match = pattern.match(text)
        if match:
            parts = dict(zip(order, (int(g) for g in match.groups()), strict=True))
            try:
                return date(parts["y"], parts["m"], parts["d"])
            except ValueError:
                return None
    return None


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


def reindex_document(db: Session, organization_id: uuid.UUID, document_id: uuid.UUID) -> int:
    """Index the latest completed run of one document (backfill and repair)."""
    run = db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.document_id == document_id,
            ExtractionRun.organization_id == organization_id,
            ExtractionRun.status == RunStatus.completed,
        )
        .order_by(ExtractionRun.created_at.desc())
        .limit(1)
    )
    if run is None:
        drop_document(db, document_id)
        return 0
    return index_run(db, run)
