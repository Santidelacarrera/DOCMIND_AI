"""Statistics and financial panel over extracted values (DocuMind 2.0, M9 + M22).

Everything here reads ``document_field_index`` (``app.field_index``): the normalized fields of each
document's latest completed extraction, with reviewer corrections applied. The SQL only selects
rows (parameterized, filtered by organization, visible projects and live documents); the
aggregation is plain Python over those rows, so it behaves the same on PostgreSQL and SQLite.

What one document contributes
-----------------------------
One amount per document, never the sum of all its amount fields (a total plus its net and VAT
would be counted twice):

* the amount fields are the ones ``field_index.name_matches`` accepts with ``AMOUNT_CONTAINS`` /
  ``AMOUNT_TOKENS`` (or exactly ``field`` when the caller names one), except counts: a name with a
  "_" part in ``COUNT_TOKENS`` (``total_items``, ``cantidad_items``, ``num_items``, ``total_lineas``,
  ``qty_total``) or containing one of ``COUNT_CONTAINS`` (``totalitems``) is a number of things, not
  an amount, and is never read as one;
* a "total" field wins (``total_amount``, ``monto_total``, ``mnttotal``..., then any other name with
  "total" that is not a subtotal); without one, the document's only amount field;
* two different values at the same rank (``monto_neto`` and ``iva`` with no total) make the document
  *ambiguous*: it is counted apart, never guessed;
* only Chilean pesos are amounts (``field_index.parse_number``): a chosen value in another currency
  ("USD 1.000") or not readable as a number is counted as *not CLP*; a document whose currency field
  says something other than pesos ("PESO CL" or "clp $" are pesos), or whose chosen amount field names
  another currency as a whole "_" part (``total_usd``, ``monto_uf``) or ends with a currency code
  written together with the rest of the name (``totalusd``, ``montouf``, ``valorclf``; only at the end,
  so "refuerzo" holds no "uf"), is counted as *foreign currency*. Neither adds to any total, to a
  supplier's total or to the distribution.

Credit notes
------------
A credit note (nota de crédito, SII DTE types 61 and 112, as in ``app.tax_cl``) subtracts: its amount
is made negative (one already extracted as negative keeps its sign) in every total, month and supplier.
Two signals mark one, in this order:

1. a DTE type field (``TYPE_FIELDS``: ``tipo_dte``, ``tipodte``, ``tipo_documento``, ``document_type``,
   ``doc_type``) read with ``tax_cl.dte_type_code`` ("61", "61 - Nota de crédito", "Nota de Crédito
   Electrónica"). When such a field names an SII type, it decides: a credit note only if every SII
   type the document names is 61 or 112. The generic field ``tipo`` is not read (it also holds
   contract and policy kinds);
2. only when no type field names an SII type, the document's category (``documents.category``, set by
   classification or by hand) being one of ``CREDIT_NOTE_CATEGORIES`` ("nota_credito", "credit_note"...).
   The built-in category ``invoice`` also covers credit notes, so it never marks one.

Quantiles, fences and outliers describe the size of the other documents: credit notes are left out
of ``distribution`` and ``outliers`` and counted apart there, so a large refund is neither a "low"
outlier nor pulls the fences down.

Row cap
-------
At most ``MAX_DOCUMENTS`` documents (newest first) and ``MAX_ROWS`` index rows of each kind (amount
rows, and date / RUT / currency / type / name rows) are read. The cap stops at whole documents: a
document whose rows would cross it is left out entirely, with every newer one kept and every older
one left out too, counted under ``excluded.row_limit``, and ``truncated`` is true. A document that
alone has more rows of one kind than the cap is the exception: it is left out (and counted under
``excluded.row_limit``) without using any of the cap, so the documents around it are still read.

The document's date is the first indexed date of the same extraction, preferring an issue date
(``fecha_emision``, ``issue_date``...) over a due or payment date. A document without one is counted
under "sin fecha". The supplier is the RUT of an issuer field (``rut_emisor``, ``emisor_rut``...),
or the document's only RUT that is not a receiver's; its name comes from an issuer name field.

Every aggregate says how many of its values come from a field the reviewer has not confirmed whose
confidence is missing or below ``confidence_review_threshold`` (the same threshold that sends a field
to review in ``app.validation``), and how many a person corrected by hand.
"""

import uuid
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from app import field_index, tax_cl
from app.models import Document, DocumentFieldIndex, ExtractionField

MAX_DOCUMENTS = 20_000
MAX_ROWS = 50_000
MAX_TOP = 50
MAX_OUTLIERS = 100
MAX_FILLED_MONTHS = 120
MAX_NAME = 200
_CHUNK = 500  # documents whose rows are read per query

# Total fields, strongest first; any other name containing "total" (not "subtotal") comes next.
TOTAL_EXACT = (
    "total_amount", "monto_total", "mnttotal", "total", "importe_total", "amount_total",
    "total_a_pagar", "valor_total",
)
# Date fields: an issue date first, a due or payment date last.
ISSUE_DATE_HINTS = ("emision", "issue_date", "invoice_date", "document_date", "fecha_documento", "fecha_factura")
ISSUE_DATE_EXACT = ("fecha", "date", "fchemis")
LATE_DATE_HINTS = ("venc", "due", "expir", "pago", "payment", "termino", "end")
# Supplier (issuer) and receiver field names, and the parts that make a field a name.
SUPPLIER_HINTS = ("emisor", "proveedor", "supplier", "vendor", "issuer", "seller", "vendedor")
RECEIVER_HINTS = ("receptor", "recep", "cliente", "customer", "buyer", "comprador", "recipient")
NAME_HINTS = ("nombre", "name", "razon", "rznsoc")
SUPPLIER_NAME_EXACT = ("rznsoc", "rznsocemisor")
# Currency fields and the pesos test are shared with the tax review (``app.tax_cl``).
CURRENCY_FIELDS = tax_cl.CURRENCY_FIELDS
CLP_TOKENS = tax_cl.CLP_TOKENS
is_clp_text = tax_cl.is_clp_text
# An amount field whose name has one of these as a whole "_" part is in another currency.
FOREIGN_NAME_TOKENS = frozenset({
    "usd", "us", "dolar", "dolares", "dollar", "dollars", "eur", "euro", "euros", "uf", "clf", "utm", "gbp",
    "ars", "pen", "mxn", "brl", "cop",
})
# The same, written together at the end of the name ("totalusd", "montouf"). Only codes and words that
# no usual Spanish or English field name ends with ("us", "pen", "cop", "ars" do: "bonus", "open").
FOREIGN_NAME_SUFFIXES = (
    "usd", "dolar", "dolares", "dollar", "dollars", "eur", "euro", "euros", "uf", "clf", "utm", "gbp",
    "mxn", "brl",
)
# A field that counts things (items, lines, units) is not an amount even when its name says "total".
COUNT_TOKENS = frozenset({
    "items", "lineas", "lines", "unidades", "units", "qty", "quantity", "count", "cantidad", "cant", "num",
    "nro", "numero", "number",
})
COUNT_CONTAINS = ("items", "cantidad", "quantity")
# Credit notes (see the module docstring).
TYPE_FIELDS = ("tipo_dte", "tipodte", "tipo_documento", "document_type", "doc_type")
CREDIT_NOTE_TYPES = tax_cl.CREDIT_NOTE_TYPES
CREDIT_NOTE_CATEGORIES = frozenset({
    "nota_credito", "nota_de_credito", "notas_credito", "notas_de_credito", "nc", "credit_note", "credit_notes",
})


@dataclass(frozen=True)
class Query:
    """What to aggregate. ``project_ids`` are the projects the caller may read (already checked)."""

    organization_id: uuid.UUID
    project_ids: list[uuid.UUID]
    low_confidence_threshold: float
    date_from: date | None = None
    date_to: date | None = None
    field: str | None = None


@dataclass
class Entry:
    """The one amount a document contributes, with where it came from."""

    document_id: uuid.UUID
    filename: str
    project_id: uuid.UUID
    field_name: str
    amount: float
    low_confidence: bool
    corrected: bool
    when: date | None = None
    supplier_rut: str | None = None
    supplier_name: str | None = None
    credit_note: bool = False


@dataclass
class Dataset:
    entries: list[Entry] = field(default_factory=list)  # dated in range, plus undated ones
    excluded: dict[str, int] = field(default_factory=lambda: {
        "not_clp": 0, "ambiguous": 0, "foreign_currency": 0, "outside_date_range": 0, "row_limit": 0,
    })
    truncated: bool = False

    @property
    def dated(self) -> list[Entry]:
        return [e for e in self.entries if e.when is not None]

    @property
    def undated(self) -> list[Entry]:
        return [e for e in self.entries if e.when is None]


# ---------------------------------------------------------------------------------------------
# Name rules (Python twins of the SQL conditions below)
# ---------------------------------------------------------------------------------------------


def normalize_field(name: str | None) -> str | None:
    cleaned = (name or "").strip().lower()
    return cleaned or None


def is_count_field(name: str) -> bool:
    """A number of things (``total_items``, ``cantidad_items``, ``num_items``), never an amount."""
    return field_index.name_matches(name, COUNT_CONTAINS, tuple(sorted(COUNT_TOKENS)))


def is_amount_field(name: str) -> bool:
    return field_index.name_matches(name, field_index.AMOUNT_CONTAINS, field_index.AMOUNT_TOKENS) and not (
        is_count_field(name)
    )


def amount_rank(name: str) -> int:
    if name in TOTAL_EXACT:
        return 0
    if "total" in name and "subtotal" not in name:
        return 1
    return 2


def date_rank(name: str) -> int:
    if name in ISSUE_DATE_EXACT or any(h in name for h in ISSUE_DATE_HINTS):
        return 0
    if any(h in name for h in LATE_DATE_HINTS):
        return 2
    return 1


def is_supplier_name_field(name: str) -> bool:
    if name in SUPPLIER_NAME_EXACT:
        return True
    return any(h in name for h in SUPPLIER_HINTS) and any(h in name for h in NAME_HINTS)


def _contains_any(column: Any, hints: tuple[str, ...]) -> Any:
    return or_(*[column.contains(h, autoescape=True) for h in hints])


def _name_sql(column: Any, contains: Sequence[str], tokens: Sequence[str]) -> Any:
    """SQL twin of ``field_index.name_matches``: a "contains" hint anywhere, a token only as a whole
    "_"-separated part (same rule as ``routers.documents``)."""
    tests = [column.contains(h, autoescape=True) for h in contains]
    for token in tokens:
        tests += [
            column == token,
            column.startswith(f"{token}_", autoescape=True),
            column.endswith(f"_{token}", autoescape=True),
            column.contains(f"_{token}_", autoescape=True),
        ]
    return or_(*tests)


def _amount_name_sql(index: Any, name: str | None) -> Any:
    if name:
        return index.field_name == name
    amount = _name_sql(index.field_name, field_index.AMOUNT_CONTAINS, field_index.AMOUNT_TOKENS)
    count = _name_sql(index.field_name, COUNT_CONTAINS, sorted(COUNT_TOKENS))
    return and_(amount, ~count)


# ---------------------------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------------------------


def _documents_query(q: Query) -> Any:
    """Live documents of this organization and these projects that have an amount field."""
    index = DocumentFieldIndex
    stmt = select(Document.id, Document.filename, Document.project_id, Document.category).where(
        Document.organization_id == q.organization_id,
        Document.project_id.in_(q.project_ids),
        Document.deleted_at.is_(None),
        exists(
            select(index.id).where(
                index.document_id == Document.id,
                index.organization_id == q.organization_id,
                _amount_name_sql(index, q.field),
                index.value_text.is_not(None),
            )
        ),
    )
    if q.date_from is not None or q.date_to is not None:
        # A document whose date falls in the range has at least one date in it; the exact date is
        # chosen in Python. Undated documents are left out of a dated range.
        dated: list[Any] = [index.value_date.is_not(None)]
        if q.date_from is not None:
            dated.append(index.value_date >= q.date_from)
        if q.date_to is not None:
            dated.append(index.value_date <= q.date_to)
        stmt = stmt.where(
            exists(select(index.id).where(index.document_id == Document.id, index.organization_id == q.organization_id, *dated))
        )
    return stmt.order_by(Document.created_at.desc(), Document.id)


def _is_corrected(manually_verified: bool | None, value: Any, original: Any) -> bool:
    return bool(manually_verified) and value != original


def _is_low_confidence(confidence: float | None, manually_verified: bool | None, threshold: float) -> bool:
    if manually_verified:
        return False  # a person confirmed or corrected it
    return confidence is None or confidence < threshold


def _display(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = " ".join(str(value).split())
    return text[:MAX_NAME] or None


def load(db: Session, q: Query) -> Dataset:
    """Read and choose one amount (plus date and supplier) per document. See the module docstring."""
    data = Dataset()
    if not q.project_ids:
        return data
    docs = db.execute(_documents_query(q).limit(MAX_DOCUMENTS + 1)).all()
    if len(docs) > MAX_DOCUMENTS:
        data.truncated = True
        docs = docs[:MAX_DOCUMENTS]
    kept, by_doc, aux_by_doc = _read_whole_documents(db, q, docs)
    if len(kept) < len(docs):
        data.truncated = True
        data.excluded["row_limit"] = len(docs) - len(kept)

    for doc in kept:
        document_id, filename, project_id = doc.id, doc.filename, doc.project_id
        rows = by_doc.get(document_id)
        if not rows:
            continue
        extra = aux_by_doc.get(document_id, [])
        if _foreign_currency(extra):
            data.excluded["foreign_currency"] += 1
            continue
        chosen = _choose_amount(rows)
        if chosen is None:
            data.excluded["ambiguous"] += 1
            continue
        if _foreign_name(chosen.field_name):
            data.excluded["foreign_currency"] += 1
            continue
        if chosen.value_number is None:
            data.excluded["not_clp"] += 1
            continue
        doc_date = _choose_date(extra)
        if not _in_range(doc_date, q.date_from, q.date_to):
            data.excluded["outside_date_range"] += 1
            continue
        rut, name = _choose_supplier(extra)
        credit = is_credit_note(extra, doc.category)
        amount = float(chosen.value_number)
        data.entries.append(
            Entry(
                document_id=document_id,
                filename=filename,
                project_id=project_id,
                field_name=chosen.field_name,
                amount=-amount if credit and amount > 0 else amount,
                low_confidence=_is_low_confidence(chosen.confidence, chosen.manually_verified, q.low_confidence_threshold),
                corrected=_is_corrected(chosen.manually_verified, chosen.value, chosen.original_value),
                when=doc_date,
                supplier_rut=rut,
                supplier_name=name,
                credit_note=credit,
            )
        )
    return data


def _amount_rows_query(q: Query, ids: list[uuid.UUID]) -> Any:
    index = DocumentFieldIndex
    return (
        select(
            index.document_id, index.field_name, index.value_number,
            ExtractionField.confidence, ExtractionField.manually_verified,
            ExtractionField.value, ExtractionField.original_value,
        )
        .join(ExtractionField, ExtractionField.id == index.field_id)
        .where(
            index.organization_id == q.organization_id,
            index.document_id.in_(ids),
            _amount_name_sql(index, q.field),
            index.value_text.is_not(None),
        )
        .order_by(index.document_id, index.field_name)
    )


def _aux_rows_query(q: Query, ids: list[uuid.UUID]) -> Any:
    index = DocumentFieldIndex
    return (
        select(index.document_id, index.field_name, index.value_date, index.rut, index.value_text, ExtractionField.value)
        .join(ExtractionField, ExtractionField.id == index.field_id)
        .where(
            index.organization_id == q.organization_id,
            index.document_id.in_(ids),
            or_(
                index.value_date.is_not(None),
                index.rut.is_not(None),
                index.field_name.in_(CURRENCY_FIELDS),
                index.field_name.in_(TYPE_FIELDS),
                index.field_name.in_(SUPPLIER_NAME_EXACT),
                and_(_contains_any(index.field_name, SUPPLIER_HINTS), _contains_any(index.field_name, NAME_HINTS)),
            ),
        )
        .order_by(index.document_id, index.field_name)
    )


def _read_whole_documents(
    db: Session, q: Query, docs: Sequence[Any]
) -> tuple[list[Any], dict[uuid.UUID, list[Any]], dict[uuid.UUID, list[Any]]]:
    """Rows of ``docs`` (newest first) up to ``MAX_ROWS`` of each kind, stopping at whole documents.

    Rows are read ``_CHUNK`` documents at a time, so each document's rows are all in hand before it
    is counted against the cap. Returns the documents kept (a prefix of ``docs``, less any document that
    alone is over the cap) and their rows."""
    kept: list[Any] = []
    by_doc: dict[uuid.UUID, list[Any]] = {}
    aux_by_doc: dict[uuid.UUID, list[Any]] = {}
    used_amounts = used_aux = 0
    for start in range(0, len(docs), _CHUNK):
        chunk = docs[start:start + _CHUNK]
        ids = [d.id for d in chunk]
        amounts = _group(db.execute(_amount_rows_query(q, ids)).all())
        aux = _group(db.execute(_aux_rows_query(q, ids)).all())
        for doc in chunk:
            rows, extra = amounts.get(doc.id, []), aux.get(doc.id, [])
            if len(rows) > MAX_ROWS or len(extra) > MAX_ROWS:
                continue  # alone over the cap: left out, without pushing out the documents that fit
            if used_amounts + len(rows) > MAX_ROWS or used_aux + len(extra) > MAX_ROWS:
                return kept, by_doc, aux_by_doc
            used_amounts += len(rows)
            used_aux += len(extra)
            kept.append(doc)
            by_doc[doc.id] = rows
            aux_by_doc[doc.id] = extra
    return kept, by_doc, aux_by_doc


def _group(rows: Any) -> dict[uuid.UUID, list[Any]]:
    out: dict[uuid.UUID, list[Any]] = defaultdict(list)
    for row in rows:
        out[row.document_id].append(row)
    return out


def _in_range(value: date | None, date_from: date | None, date_to: date | None) -> bool:
    if date_from is None and date_to is None:
        return True
    if value is None:
        return False
    return (date_from is None or value >= date_from) and (date_to is None or value <= date_to)


def _foreign_currency(rows: list[Any]) -> bool:
    return any(
        r.field_name in CURRENCY_FIELDS and r.value_text is not None and not is_clp_text(r.value_text) for r in rows
    )


def _foreign_name(name: str) -> bool:
    """Whether an amount field's name says another currency: a whole "_" part (``total_usd``) or a code
    written together at its end (``totalusd``, ``montouf``), never inside a word ("refuerzo")."""
    if any(part in FOREIGN_NAME_TOKENS for part in name.split("_")):
        return True
    last = name.rsplit("_", 1)[-1]
    return any(last.endswith(suffix) and len(last) > len(suffix) for suffix in FOREIGN_NAME_SUFFIXES)


def is_credit_note(rows: list[Any], category: str | None) -> bool:
    """Whether a document is a credit note (61, 112). See "Credit notes" in the module docstring."""
    codes = {
        tax_cl.dte_type_code(r.value_text) for r in rows if r.field_name in TYPE_FIELDS and r.value_text is not None
    }
    sii = {c for c in codes if c.isdigit()}
    if sii:
        return sii <= CREDIT_NOTE_TYPES
    return (category or "").strip().lower().replace("-", "_") in CREDIT_NOTE_CATEGORIES


def _choose_amount(rows: list[Any]) -> Any | None:
    """The document's amount row, or None when two different values compete at the best rank."""
    best = min(amount_rank(r.field_name) for r in rows)
    top = [r for r in rows if amount_rank(r.field_name) == best]
    readings = {r.value_number for r in top}
    if len(readings) > 1:
        return None
    return min(top, key=lambda r: r.field_name)


def _choose_date(rows: list[Any]) -> date | None:
    dates = [r for r in rows if r.value_date is not None]
    if not dates:
        return None
    first = min(dates, key=lambda r: (date_rank(r.field_name), r.field_name, r.value_date))
    return first.value_date  # type: ignore[no-any-return]


def _choose_supplier(rows: list[Any]) -> tuple[str | None, str | None]:
    ruts = [r for r in rows if r.rut is not None and not any(h in r.field_name for h in RECEIVER_HINTS)]
    issuer = {r.rut for r in ruts if any(h in r.field_name for h in SUPPLIER_HINTS)}
    others = {r.rut for r in ruts}
    rut = next(iter(issuer)) if len(issuer) == 1 else (next(iter(others)) if not issuer and len(others) == 1 else None)
    names = sorted(
        (n for n in (_display(r.value) for r in rows if r.rut is None and is_supplier_name_field(r.field_name)) if n),
    )
    return rut, (names[0] if names else None)


# ---------------------------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------------------------


def quantile(ordered: list[float], q: float) -> float | None:
    """Linear interpolation between closest ranks (the usual "type 7" definition)."""
    if not ordered:
        return None
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _money(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def describe(entries: list[Entry]) -> dict[str, Any]:
    values = sorted(e.amount for e in entries)
    total = sum(values)
    return {
        "count": len(values),
        "total": _money(total),
        "mean": _money(total / len(values)) if values else None,
        "median": _money(quantile(values, 0.5)),
        "min": _money(values[0]) if values else None,
        "max": _money(values[-1]) if values else None,
        "low_confidence": sum(1 for e in entries if e.low_confidence),
        "corrected": sum(1 for e in entries if e.corrected),
        "credit_notes": sum(1 for e in entries if e.credit_note),
        "credit_notes_total": _money(sum(e.amount for e in entries if e.credit_note)),
    }


def _month(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _month_range(first: date, last: date) -> list[str]:
    out: list[str] = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month) and len(out) <= MAX_FILLED_MONTHS:
        out.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def monthly(entries: list[Entry], date_from: date | None = None, date_to: date | None = None) -> list[dict[str, Any]]:
    """One row per month, oldest first; months without documents in between appear with count 0."""
    groups: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        if e.when is not None:
            groups[_month(e.when)].append(e)
    if not groups:
        return []
    dates = [e.when for e in entries if e.when is not None]
    first = date_from or min(dates)
    last = date_to or max(dates)
    keys = _month_range(first, last)
    if len(keys) > MAX_FILLED_MONTHS or not set(groups) <= set(keys):
        keys = sorted(groups)  # too wide to fill in: only the months with data
    return [{"month": k, **describe(groups.get(k, []))} for k in keys]


def suppliers(entries: list[Entry], top: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Top suppliers by total (RUT), and the documents with no identified supplier."""
    grand = sum(e.amount for e in entries)
    groups: dict[str, list[Entry]] = defaultdict(list)
    unknown: list[Entry] = []
    for e in entries:
        (groups[e.supplier_rut] if e.supplier_rut else unknown).append(e)
    rows = []
    for rut, items in groups.items():
        names = Counter(e.supplier_name for e in items if e.supplier_name)
        name = min(names.items(), key=lambda kv: (-kv[1], kv[0]))[0] if names else None
        stats = describe(items)
        rows.append({
            "rut": rut,
            "name": name,
            **stats,
            # Net totals: with credit notes a share can pass 1 when another supplier nets negative.
            "share": round(sum(e.amount for e in items) / grand, 4) if grand > 0 else None,
        })
    rows.sort(key=lambda r: (-(r["total"] or 0), r["rut"]))
    return rows[:top], describe(unknown)


def distribution(entries: list[Entry]) -> dict[str, Any]:
    """Quantiles and Tukey's fences of the documents that are not credit notes (counted apart)."""
    values = sorted(e.amount for e in entries if not e.credit_note)
    q1, q3 = quantile(values, 0.25), quantile(values, 0.75)
    iqr = (q3 - q1) if q1 is not None and q3 is not None else None
    enough = len(values) >= 4
    return {
        "count": len(values),
        "credit_notes": sum(1 for e in entries if e.credit_note),
        "p10": _money(quantile(values, 0.10)),
        "p25": _money(q1),
        "p50": _money(quantile(values, 0.50)),
        "p75": _money(q3),
        "p90": _money(quantile(values, 0.90)),
        "iqr": _money(iqr),
        # Tukey's fences; outliers need at least four values.
        "lower_fence": _money(q1 - 1.5 * iqr) if enough and q1 is not None and iqr is not None else None,
        "upper_fence": _money(q3 + 1.5 * iqr) if enough and q3 is not None and iqr is not None else None,
    }


def outliers(entries: list[Entry], limit: int = MAX_OUTLIERS) -> list[tuple[Entry, str]]:
    """Values outside Tukey's fences (1.5 IQR), farthest first, with "high" or "low". Never a credit note."""
    dist = distribution(entries)
    low, high = dist["lower_fence"], dist["upper_fence"]
    if low is None or high is None:
        return []
    found = [
        (e, "high" if e.amount > high else "low")
        for e in entries
        if not e.credit_note and (e.amount > high or e.amount < low)
    ]
    found.sort(key=lambda pair: -max(pair[0].amount - high, low - pair[0].amount))
    return found[:limit]


def entry_json(e: Entry) -> dict[str, Any]:
    return {
        "document_id": str(e.document_id),
        "filename": e.filename,
        "project_id": str(e.project_id),
        "field": e.field_name,
        "amount": _money(e.amount),
        "date": e.when.isoformat() if e.when else None,
        "supplier_rut": e.supplier_rut,
        "supplier_name": e.supplier_name,
        "low_confidence": e.low_confidence,
        "corrected": e.corrected,
        "credit_note": e.credit_note,
    }


def summary(data: Dataset, q: Query, top: int = 10) -> dict[str, Any]:
    dated_range = q.date_from is not None or q.date_to is not None
    top_rows, unknown = suppliers(data.entries, top)
    return {
        "currency": "CLP",
        "kpis": describe(data.entries),
        "monthly": monthly(data.dated, q.date_from, q.date_to),
        "undated": {**describe(data.undated), "included": not dated_range},
        "top_suppliers": top_rows,
        "unidentified_supplier": unknown,
        "distribution": distribution(data.entries),
        "excluded": dict(data.excluded),
        "low_confidence_threshold": q.low_confidence_threshold,
        "truncated": data.truncated,
        "limits": {"max_documents": MAX_DOCUMENTS, "max_rows": MAX_ROWS},
    }
