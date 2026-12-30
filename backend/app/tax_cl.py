"""Revisión tributaria chilena (DocuMind 2.0, M19): folios repetidos, cuadratura de IVA, RUT y proveedores.

It reads the normalized values of each document's latest completed extraction (``app.field_index``:
amounts in CLP, dates, canonical RUTs) together with the evidence the extraction kept for each field
(page and literal fragment, ``ExtractionField.page_number`` / ``source_text``). Nothing is computed from
the document text itself and nothing is guessed:

* a finding always names the documents, and for every value it relies on, the page and the literal
  fragment that supports it; a value without that evidence makes the check *no evaluable*;
* a value that is missing or unreadable makes the check *no evaluable*, with the reason, never an error.

Checks
------
``folio_repetido``
    Same issuer RUT (valid, canonical) + same folio in more than one live document. When both documents
    state a DTE type it must be the same one (a factura 33 and a nota de crédito 61 may share a folio);
    a document without a type is compared with every type. Folios are compared as text, accents and case
    folded, leading zeros ignored for all-digit folios ("000123" is folio 123).
``iva_descuadre``
    ``|IVA − neto × 19 %| > tolerancia``. The tolerance is one peso per detail line (each line may be rounded
    on its own), at least one peso: a document whose extraction lists its lines (a list field ``detalle``,
    ``detalles``, ``items``, ``lineas`` or ``line_items``) gets ``len(lines)`` pesos, any other document one.
    So 1.003 de neto admits IVA 190 or 191 (190,57 ± 1) but not 189 or 192.
``iva_en_exento``
    An exempt document (DTE 34 or 41, or one with only an exempt amount) that states a non-zero IVA.
``total_descuadre``
    ``neto + IVA + exento + impuestos adicionales`` differs from the total by more than the same tolerance.
    Missing exempt amount or additional taxes count as zero only to detect a sum *above* the total; a sum
    below it with no exempt amount extracted is *no evaluable*, because the gap may be exactly that amount.
    Exempt documents (no neto, no IVA) need only the exempt amount: ``exento ≈ total``.
``rut_invalido``
    The issuer or receiver RUT fails the modulo 11 check digit (``app.rut``) or is not written as a RUT.

Which fields are read
---------------------
Fields are matched by name (lower case), first match wins, in the order of :data:`ROLE_NAMES`; the folio
uses the same rule as the folio search filter (``field_index.name_matches`` with ``FOLIO_CONTAINS`` /
``FOLIO_EXACT``). These are the names of the ``dte_cl`` template plus the SII XML tags and their usual
spellings. A document takes part only if at least one Chilean tax field (type, RUT, neto, IVA or exento)
was extracted, so contracts or generic invoices never show up as "no evaluable" noise. The generic type
fields ``tipo`` and ``tipo_documento`` also hold contract or policy kinds ("arriendo", "contrato"), so they
count only when their value is an SII document type (:func:`is_dte_type`: a known code such as "33" or
"61", or an SII name such as "Factura electrónica" or "Nota de crédito"); otherwise they are ignored.

Currency
--------
Amounts are added only within one currency, never converted. A document is in pesos unless its currency
field (``moneda``, ``tpomoneda``, ``currency``...) names another currency or one of its amounts is written
with one ("USD 1.200", read with ``app.values.read_amount``). The supplier summary keeps the totals in
pesos and lists the documents in another currency apart, with their own totals per currency and a count.

Purchase book
-------------
When the organization has saved its own RUT (``Organization.rut``), the purchase book keeps only the
documents whose receiver RUT is that RUT (:func:`purchase_book_scope`); the rest are counted apart by
reason. Without one it keeps every document and says that no RUT is configured. The review and the
supplier summary are not filtered.

Every query filters by organization, by the projects the caller may read and by ``deleted_at IS NULL``;
the caller passes those projects (``project_access.accessible_project_ids``).
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from app import field_index, values
from app import rut as rut_module
from app.api_support import neutralize_formula
from app.ingestion.dte_xml import _SII_DOC_TYPES
from app.models import Document, DocumentFieldIndex, ExtractionField

IVA_RATE = Decimal("0.19")
# Facturas y boletas no afectas o exentas: IVA does not apply.
EXEMPT_TYPES = frozenset({"34", "41"})
# Notas de crédito: they subtract in the supplier totals.
CREDIT_NOTE_TYPES = frozenset({"61", "112"})
# Factura de compra: the buyer issues it, so it belongs to the purchases of its issuer.
PURCHASE_INVOICE_TYPES = frozenset({"46"})
MAX_DOCUMENTS = 5000
_CHUNK = 500

ROLE_NAMES: dict[str, tuple[str, ...]] = {
    "tipo": ("tipo_dte", "tipodte", "tipo_documento", "tipo"),
    "fecha": ("fecha_emision", "fchemis", "fecha_documento", "fecha", "issue_date"),
    "emisor_rut": ("emisor_rut", "rut_emisor", "rutemisor", "rut_proveedor", "proveedor_rut", "issuer_rut"),
    "emisor_nombre": (
        "emisor_nombre", "razon_social_emisor", "rznsoc", "rznsocemisor", "razon_social", "proveedor",
        "issuer_name",
    ),
    "receptor_rut": ("receptor_rut", "rut_receptor", "rutrecep", "customer_rut"),
    "receptor_nombre": ("receptor_nombre", "razon_social_receptor", "rznsocrecep", "customer_name"),
    "neto": ("monto_neto", "mntneto", "mnt_neto", "neto"),
    "iva": ("iva", "monto_iva", "mnt_iva", "iva_monto"),
    "exento": ("monto_exento", "mntexe", "mnt_exe", "exento"),
    "otros_impuestos": (
        "impuestos_adicionales", "impuesto_adicional", "otros_impuestos", "imptoreten", "monto_impuesto_adicional",
    ),
    "total": ("monto_total", "mnttotal", "mnt_total", "total_amount", "total"),
    "moneda": (
        "moneda", "tpomoneda", "tipo_moneda", "currency", "currency_code", "codigo_moneda", "divisa",
    ),
}
# Type fields whose name does not say "DTE": they count only with an SII document type as value.
GENERIC_TYPE_NAMES = ("tipo", "tipo_documento")
# Currency fields (also read by ``app.finance_stats``).
CURRENCY_FIELDS = ROLE_NAMES["moneda"]
# A currency value is pesos when every word in it is one of these ("CLP", "$", "PESO CL", "clp $").
CLP_TOKENS = frozenset({"clp", "$", "peso", "pesos", "chileno", "chilenos", "chilena", "cl", "chile", "de"})
_CURRENCY_TOKEN = re.compile(r"[a-z]+|\$")
_CURRENCY_WORDS = {
    "usd": "USD", "us": "USD", "usa": "USD", "dolar": "USD", "dolares": "USD", "dollar": "USD", "dollars": "USD",
    "eur": "EUR", "euro": "EUR", "euros": "EUR", "uf": "UF", "clf": "UF", "utm": "UTM", "gbp": "GBP",
    "libra": "GBP", "libras": "GBP",
}
MAX_CURRENCY_LABEL = 20
LINE_LIST_NAMES = ("detalle", "detalles", "items", "lineas", "line_items")
# A document is a Chilean tax document for this module when one of these fields holds a value.
CANDIDATE_ROLES = ("tipo", "emisor_rut", "receptor_rut", "neto", "iva", "exento")
CANDIDATE_NAMES = tuple(name for role in CANDIDATE_ROLES for name in ROLE_NAMES[role])

ROLE_LABELS = {
    "tipo": "tipo de DTE",
    "folio": "folio",
    "fecha": "fecha de emisión",
    "emisor_rut": "RUT del emisor",
    "emisor_nombre": "razón social del emisor",
    "receptor_rut": "RUT del receptor",
    "neto": "monto neto",
    "iva": "IVA",
    "exento": "monto exento",
    "otros_impuestos": "impuestos adicionales",
    "total": "monto total",
    "moneda": "moneda",
}

# ASCII digits only, like app/rut.py: a RUT written in other digits has no RUT shape.
_RUT_SHAPE = re.compile(r"^([0-9]{1,2}\.?[0-9]{3}\.?[0-9]{3})-?([0-9kK])$")
_LEADING_CODE = re.compile(r"^(\d{2,3})\b")


def _fold(text: str) -> str:
    return field_index.normalize_text(text) or ""


_TYPE_LABELS: dict[str, str] = {_fold(label): code for code, label in _SII_DOC_TYPES.items()}
_TYPE_LABELS.update({
    "factura": "33", "factura afecta": "33", "factura exenta": "34", "factura no afecta": "34",
    "boleta": "39", "boleta exenta": "41", "nota de credito": "61", "nota de debito": "56",
    "factura de compra": "46", "guia de despacho": "52",
})
DTE_TYPE_CODES = frozenset(_SII_DOC_TYPES) | frozenset(_TYPE_LABELS.values())


def is_clp_text(text: str) -> bool:
    """Whether a currency field's (folded) value names Chilean pesos: "CLP", "$", "PESO CL", "clp $"."""
    tokens = _CURRENCY_TOKEN.findall(text)
    return bool(tokens) and set(tokens) <= CLP_TOKENS


def currency_label(text: str) -> str:
    """The currency a currency field names: "CLP" for pesos, a code (USD, EUR, UF...) when one is
    recognized, else the value itself in upper case (short), so documents are still grouped by it."""
    folded = _fold(text)
    if is_clp_text(folded):
        return "CLP"
    tokens = _CURRENCY_TOKEN.findall(folded)
    for token in tokens:
        if token in _CURRENCY_WORDS:
            return _CURRENCY_WORDS[token]
        if token.upper() in values.CURRENCY_CODES:
            return token.upper()
    return folded.upper()[:MAX_CURRENCY_LABEL] or "?"


# --------------------------------------------------------------------------------------------- values


@dataclass(frozen=True)
class Value:
    """One extracted field: its stored value, the index's normalized readings and its evidence."""

    field: str
    raw: Any
    text: str | None
    number: float | None
    day: date | None
    rut: str | None
    page: int | None
    snippet: str | None
    evidence_status: str | None = None

    @property
    def has_evidence(self) -> bool:
        return self.page is not None and bool(self.snippet and self.snippet.strip())

    def evidence(self, role: str) -> dict[str, Any]:
        return {
            "role": role,
            "label": ROLE_LABELS.get(role, role),
            "field": self.field,
            "value": self.raw,
            "page": self.page,
            "snippet": self.snippet,
            "evidence_status": self.evidence_status,
        }


@dataclass
class TaxDocument:
    document_id: str
    filename: str
    project_id: str
    values: dict[str, Value] = field(default_factory=dict)
    lines: int = 1

    def get(self, role: str) -> Value | None:
        value = self.values.get(role)
        return value if value is not None and value.text is not None else None

    @property
    def tipo(self) -> str | None:
        value = self.get("tipo")
        return dte_type_code(value.text) if value is not None and value.text else None

    @property
    def issued(self) -> date | None:
        value = self.get("fecha")
        return value.day if value is not None else None

    @property
    def issuer_rut(self) -> str | None:
        value = self.get("emisor_rut")
        return value.rut if value is not None else None

    def ref(self) -> dict[str, Any]:
        return {"document_id": self.document_id, "filename": self.filename, "project_id": self.project_id}


def dte_type_code(text: str) -> str:
    """SII code of a DTE type as written ("33", "33 — Factura Electrónica", "Nota de crédito electrónica").

    A type that is neither a code nor a known SII name keeps its folded text, so two documents still
    compare equal only when they say the same thing."""
    folded = _fold(text)
    match = _LEADING_CODE.match(folded)
    if match:
        return match.group(1)
    return _TYPE_LABELS.get(folded, folded)


def is_dte_type(text: str) -> bool:
    """Whether a type value names an SII document type (a known code or SII name), not "contrato"."""
    return dte_type_code(text) in DTE_TYPE_CODES


def folio_key(text: str) -> str:
    folded = _fold(text)
    return str(int(folded)) if folded.isdigit() else folded


def _folio_rank(name: str) -> tuple[int, int] | None:
    if not field_index.name_matches(name, field_index.FOLIO_CONTAINS, exact=field_index.FOLIO_EXACT):
        return None
    if name == "folio":
        return (0, 0)
    if "folio" in name:
        return (1, 0)
    return (2, field_index.FOLIO_EXACT.index(name))


def assign_roles(fields: Iterable[Value]) -> tuple[dict[str, Value], int]:
    """Pick, for each role, the highest-priority field that holds a value; count detail lines."""
    chosen: dict[str, tuple[tuple[int, int], Value]] = {}
    lines = 1
    for value in fields:
        name = value.field
        if name in LINE_LIST_NAMES and isinstance(value.raw, list) and value.raw:
            lines = max(lines, len(value.raw))
        if value.text is None:
            continue
        for role, names in ROLE_NAMES.items():
            if name in names:
                if role == "tipo" and name in GENERIC_TYPE_NAMES and not is_dte_type(value.text):
                    continue  # "tipo": "arriendo" is a contract kind, not a DTE type
                rank = (0, names.index(name))
                if role not in chosen or rank < chosen[role][0]:
                    chosen[role] = (rank, value)
        folio_rank = _folio_rank(name)
        if folio_rank is not None and ("folio" not in chosen or folio_rank < chosen["folio"][0]):
            chosen["folio"] = (folio_rank, value)
    return {role: value for role, (_, value) in chosen.items()}, lines


# --------------------------------------------------------------------------------------------- loading


def _candidate_sql(index: Any) -> Any:
    """SQL twin (a superset, checked again in Python) of "this row makes a Chilean tax document"."""
    specific = [name for name in CANDIDATE_NAMES if name not in GENERIC_TYPE_NAMES]
    codes = sorted({code for code in DTE_TYPE_CODES if code.isdigit()})
    names = sorted(_TYPE_LABELS)
    generic_is_dte = or_(
        index.value_text.in_(names),
        *[index.value_text.startswith(code, autoescape=True) for code in codes],
    )
    return or_(
        index.field_name.in_(specific),
        and_(index.field_name.in_(GENERIC_TYPE_NAMES), generic_is_dte),
    )


def load_documents(
    db: Session,
    org_id: uuid.UUID,
    project_ids: Sequence[uuid.UUID],
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = MAX_DOCUMENTS,
) -> tuple[list[TaxDocument], bool]:
    """Live Chilean tax documents of these projects, newest first, and whether ``limit`` cut the list.

    With a date range, only documents whose emission date falls in it (a document without a readable
    emission date is left out)."""
    if not project_ids:
        return [], False
    index = DocumentFieldIndex
    query = select(Document.id).where(
        Document.organization_id == org_id,
        Document.project_id.in_(list(project_ids)),
        Document.deleted_at.is_(None),
        exists(select(index.id).where(
            index.document_id == Document.id,
            index.organization_id == org_id,
            _candidate_sql(index),
            index.value_text.is_not(None),
        )),
    )
    if date_from is not None or date_to is not None:
        conditions = [
            index.document_id == Document.id,
            index.organization_id == org_id,
            index.field_name.in_(ROLE_NAMES["fecha"]),
            index.value_date.is_not(None),
        ]
        if date_from is not None:
            conditions.append(index.value_date >= date_from)
        if date_to is not None:
            conditions.append(index.value_date <= date_to)
        query = query.where(exists(select(index.id).where(*conditions)))
    ids = list(db.scalars(query.order_by(Document.created_at.desc(), Document.id).limit(limit + 1)).all())
    truncated = len(ids) > limit
    ids = ids[:limit]

    docs: dict[uuid.UUID, TaxDocument] = {}
    raw_fields: dict[uuid.UUID, list[Value]] = defaultdict(list)
    for start in range(0, len(ids), _CHUNK):
        chunk = ids[start:start + _CHUNK]
        rows = db.execute(
            select(index, ExtractionField, Document.filename, Document.project_id)
            .join(ExtractionField, ExtractionField.id == index.field_id)
            .join(Document, Document.id == index.document_id)
            .where(
                index.organization_id == org_id,
                Document.organization_id == org_id,
                Document.project_id.in_(list(project_ids)),
                Document.deleted_at.is_(None),
                index.document_id.in_(chunk),
            )
        ).all()
        for row, extracted, filename, project_id in rows:
            docs.setdefault(row.document_id, TaxDocument(str(row.document_id), filename, str(project_id)))
            raw_fields[row.document_id].append(Value(
                field=row.field_name,
                raw=extracted.value,
                text=row.value_text,
                number=row.value_number,
                day=row.value_date,
                rut=row.rut,
                page=extracted.page_number,
                snippet=extracted.source_text,
                evidence_status=extracted.evidence_status,
            ))
    out: list[TaxDocument] = []
    for doc_id in ids:
        doc = docs.get(doc_id)
        if doc is None:
            continue
        # Stable order: the same document always yields the same roles.
        doc.values, doc.lines = assign_roles(sorted(raw_fields[doc_id], key=lambda v: v.field))
        if not any(doc.get(role) is not None for role in CANDIDATE_ROLES):
            continue  # only a generic "tipo" that the SQL prefilter let through ("330", "33a")
        if date_from is not None or date_to is not None:
            issued = doc.issued
            if issued is None or (date_from and issued < date_from) or (date_to and issued > date_to):
                continue
        out.append(doc)
    return out, truncated


# --------------------------------------------------------------------------------------------- checks


@dataclass
class Review:
    findings: list[dict[str, Any]] = field(default_factory=list)
    not_evaluable: list[dict[str, Any]] = field(default_factory=list)

    def skip(self, doc: TaxDocument, check: str, reason: str) -> None:
        self.not_evaluable.append({**doc.ref(), "check": check, "reason": reason})


def _dec(number: float) -> Decimal:
    return Decimal(str(number))


def _out(number: Decimal) -> int | float:
    return int(number) if number == number.to_integral_value() else float(round(number, 2))


def _peso(number: Decimal) -> str:
    """Chilean notation: $1.234.567 or $190,57; the sign goes before the dollar sign."""
    value = _out(abs(number))
    sign = "-" if number < 0 else ""
    if isinstance(value, int):
        return f"{sign}${value:,}".replace(",", ".")
    return f"{sign}$" + f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _amount(review: Review, doc: TaxDocument, check: str, role: str, *, required: bool = True) -> Value | None:
    """The role's value when it is readable as an amount and has evidence; else note why (if required)."""
    value = doc.values.get(role)
    label = ROLE_LABELS[role]
    if value is None or value.text is None:
        if required:
            review.skip(doc, check, f"Falta el {label}.")
        return None
    if value.number is None:
        if required:
            review.skip(doc, check, f"El {label} no se puede leer como monto en pesos: {value.raw!r}.")
        return None
    if not value.has_evidence:
        if required:
            review.skip(doc, check, f"El {label} no tiene página ni fragmento que lo respalde.")
        return None
    return value


def _is_exempt(doc: TaxDocument) -> bool:
    if doc.tipo in EXEMPT_TYPES:
        return True
    exento, neto, iva = doc.get("exento"), doc.get("neto"), doc.get("iva")
    return (
        exento is not None and (exento.number or 0) > 0
        and (neto is None or not neto.number) and (iva is None or not iva.number)
    )


def check_iva(review: Review, doc: TaxDocument) -> None:
    tolerance = Decimal(doc.lines)
    if _is_exempt(doc):
        iva = doc.get("iva")
        if iva is not None and iva.number and not iva.has_evidence:
            review.skip(doc, "iva", "El IVA de un documento exento no tiene página ni fragmento que lo respalde.")
        elif iva is not None and iva.number:
            review.findings.append({
                "type": "iva_en_exento",
                "severity": "alta",
                "message": f"Documento exento con IVA de {_peso(_dec(iva.number))}.",
                "documents": [{**doc.ref(), "evidence": [iva.evidence("iva")]}],
                "details": {"tipo_dte": doc.tipo, "iva": _out(_dec(iva.number))},
            })
        return
    neto = _amount(review, doc, "iva", "neto")
    iva = _amount(review, doc, "iva", "iva")
    if neto is None or iva is None or neto.number is None or iva.number is None:
        return
    expected = _dec(neto.number) * IVA_RATE
    difference = _dec(iva.number) - expected
    if abs(difference) <= tolerance:
        return
    review.findings.append({
        "type": "iva_descuadre",
        "severity": "alta",
        "message": (
            f"El IVA {_peso(_dec(iva.number))} no es el 19 % del neto {_peso(_dec(neto.number))} "
            f"({_peso(expected)}); diferencia {_peso(difference)}, tolerancia ±{_peso(tolerance)}."
        ),
        "documents": [{**doc.ref(), "evidence": [neto.evidence("neto"), iva.evidence("iva")]}],
        "details": {
            "neto": _out(_dec(neto.number)), "iva": _out(_dec(iva.number)), "iva_esperado": _out(expected),
            "diferencia": _out(difference), "tolerancia": _out(tolerance),
        },
    })


def check_total(review: Review, doc: TaxDocument) -> None:
    tolerance = Decimal(doc.lines)
    total = _amount(review, doc, "total", "total")
    if total is None or total.number is None:
        return
    used: list[tuple[str, Value]] = []
    if _is_exempt(doc):
        exento = _amount(review, doc, "total", "exento")
        if exento is None:
            return
        used.append(("exento", exento))
        exento_missing = False
    else:
        neto = _amount(review, doc, "total", "neto")
        iva = _amount(review, doc, "total", "iva")
        if neto is None or iva is None:
            return
        used += [("neto", neto), ("iva", iva)]
        exento_missing = doc.get("exento") is None
        for role in ("exento", "otros_impuestos"):
            if doc.get(role) is None:
                continue
            value = _amount(review, doc, "total", role)
            if value is None:
                return
            used.append((role, value))
    parts = {role: _dec(v.number) for role, v in used if v.number is not None}
    computed = sum(parts.values(), Decimal(0))
    difference = _dec(total.number) - computed
    if abs(difference) <= tolerance:
        return
    if difference > 0 and exento_missing:
        review.skip(
            doc, "total",
            f"El total supera neto + IVA en {_peso(difference)} y no se extrajo monto exento: "
            "la diferencia puede ser exento o impuestos adicionales.",
        )
        return
    names = " + ".join(ROLE_LABELS[r] for r in parts)
    review.findings.append({
        "type": "total_descuadre",
        "severity": "alta" if difference < 0 else "media",
        "message": (
            f"{names[0].upper()}{names[1:]} = {_peso(computed)}, pero el total es {_peso(_dec(total.number))}; "
            f"diferencia {_peso(difference)}, tolerancia ±{_peso(tolerance)}."
            + (" Impuestos adicionales no extraídos (ILA, combustibles) explicarían una diferencia positiva."
               if difference > 0 and doc.get("otros_impuestos") is None else "")
        ),
        "documents": [{**doc.ref(), "evidence": [v.evidence(r) for r, v in used] + [total.evidence("total")]}],
        "details": {
            **{r: _out(n) for r, n in parts.items()}, "suma": _out(computed),
            "total": _out(_dec(total.number)), "diferencia": _out(difference), "tolerancia": _out(tolerance),
        },
    })


def rut_problem(raw: Any) -> str | None:
    """Why a written RUT is not valid, or None when it is."""
    text = str(raw).strip()
    if rut_module.normalize(text) is not None:
        return None
    match = _RUT_SHAPE.match(text.replace(" ", ""))
    if match:
        body = match.group(1).replace(".", "").lstrip("0") or "0"
        expected = rut_module.check_digit(body)
        return f"dígito verificador {match.group(2).upper()} no corresponde (módulo 11 da {expected})"
    return "no tiene forma de RUT (cuerpo-dígito verificador)"


def check_ruts(review: Review, doc: TaxDocument) -> None:
    for role in ("emisor_rut", "receptor_rut"):
        value = doc.get(role)
        label = ROLE_LABELS[role]
        if value is None:
            review.skip(doc, "rut", f"Falta el {label}.")
            continue
        if value.rut is not None:
            continue
        if not value.has_evidence:
            review.skip(doc, "rut", f"El {label} no tiene página ni fragmento que lo respalde.")
            continue
        problem = rut_problem(value.raw)
        if problem is None:  # valid after all (index written by an older normalizer)
            continue
        review.findings.append({
            "type": "rut_invalido",
            "severity": "alta" if role == "emisor_rut" else "media",
            "message": f"{label[0].upper()}{label[1:]} {value.raw!s}: {problem}.",
            "documents": [{**doc.ref(), "evidence": [value.evidence(role)]}],
            "details": {"role": role, "value": value.raw},
        })


def check_folios(review: Review, docs: Sequence[TaxDocument]) -> None:
    groups: dict[tuple[str, str], list[TaxDocument]] = defaultdict(list)
    for doc in docs:
        folio, issuer = doc.get("folio"), doc.get("emisor_rut")
        if folio is None:
            review.skip(doc, "folio", "Falta el folio.")
        elif issuer is None or doc.issuer_rut is None:
            review.skip(doc, "folio", "Falta un RUT de emisor válido para comparar folios.")
        elif not folio.has_evidence or not issuer.has_evidence:
            review.skip(doc, "folio", "El folio o el RUT del emisor no tiene página ni fragmento que lo respalde.")
        elif folio.text is not None:
            groups[(doc.issuer_rut, folio_key(folio.text))].append(doc)
    seen: set[frozenset[str]] = set()
    for (issuer_rut, key_folio), members in sorted(groups.items()):
        if len(members) < 2:
            continue
        types = sorted({d.tipo for d in members if d.tipo is not None})
        clusters: list[tuple[str | None, list[TaxDocument]]] = [
            (t, [d for d in members if d.tipo in (t, None)]) for t in types
        ] or [(None, members)]
        for tipo, cluster in clusters:
            key = frozenset(d.document_id for d in cluster)
            if len(cluster) < 2 or key in seen:
                continue
            seen.add(key)
            review.findings.append({
                "type": "folio_repetido",
                "severity": "alta",
                "message": (
                    f"El folio {cluster[0].values['folio'].raw!s} del emisor {issuer_rut}"
                    + (f" (DTE {tipo})" if tipo else "")
                    + f" aparece en {len(cluster)} documentos."
                ),
                "documents": [
                    {**d.ref(), "evidence": [
                        d.values[r].evidence(r) for r in ("folio", "emisor_rut", "tipo") if d.get(r) is not None
                    ]}
                    for d in cluster
                ],
                "details": {"emisor_rut": issuer_rut, "folio": key_folio, "tipo_dte": tipo},
            })


SEVERITY_ORDER = {"alta": 0, "media": 1, "baja": 2}


def review_documents(docs: Sequence[TaxDocument]) -> dict[str, Any]:
    review = Review()
    check_folios(review, docs)
    for doc in docs:
        check_iva(review, doc)
        check_total(review, doc)
        check_ruts(review, doc)
    review.findings.sort(key=lambda f: (SEVERITY_ORDER.get(f["severity"], 9), f["type"]))
    counts = Counter(f["type"] for f in review.findings)
    return {
        "documents_reviewed": len(docs),
        "summary": {
            "findings": len(review.findings),
            "by_type": dict(sorted(counts.items())),
            "not_evaluable": len(review.not_evaluable),
        },
        "findings": review.findings,
        "not_evaluable": review.not_evaluable,
    }


# --------------------------------------------------------------------------------------------- suppliers


def _signed(doc: TaxDocument, number: Decimal) -> Decimal:
    return -number if doc.tipo in CREDIT_NOTE_TYPES and number > 0 else number


def document_currency(doc: TaxDocument) -> str:
    """"CLP", or the other currency the document is in (see "Currency" in the module docstring)."""
    field_value = doc.get("moneda")
    if field_value is not None and field_value.text is not None:
        label = currency_label(field_value.text)
        if label != "CLP":
            return label
    for role in ("total", "neto", "iva", "exento"):
        value = doc.get(role)
        if value is None:
            continue
        amount = values.read_amount(value.raw)
        if amount is not None and amount.currency not in (None, "$", "CLP"):
            return amount.currency
    return "CLP"


def _amount_in(value: Value, currency: str) -> Decimal | None:
    """The value as an amount of ``currency``: pesos from the index; another currency read again from the
    extracted value (a bare "12,500" in dollars is twelve thousand five hundred, ``values.read_number``)."""
    if currency == "CLP":
        return _dec(value.number) if value.number is not None else None
    amount = values.read_amount(value.raw)
    if amount is None or amount.currency not in (None, "$", currency):
        return None
    if amount.currency is None and isinstance(value.raw, str):
        number = values.read_number(value.raw, currency)
        if number is not None:
            return number
    return amount.number


def _totals(members: Sequence[TaxDocument], currency: str) -> tuple[dict[str, Decimal], dict[str, int]]:
    sums: dict[str, Decimal] = {}
    missing: dict[str, int] = {}
    for role in ("neto", "iva", "exento", "total"):
        readable = [
            (d, n) for d in members
            if (v := d.get(role)) is not None and (n := _amount_in(v, currency)) is not None
        ]
        sums[role] = sum((_signed(d, n) for d, n in readable), Decimal(0))
        missing[role] = len(members) - len(readable)
    return sums, missing


def suppliers(docs: Sequence[TaxDocument]) -> dict[str, Any]:
    """Totals per issuer RUT, in pesos. Credit notes (61, 112) subtract; a missing amount is counted, not
    guessed. Documents in another currency are never added to the pesos: each supplier lists them apart
    (``foreign_currency``, totals per currency, never converted) and counts them."""
    by_rut: dict[str, list[TaxDocument]] = defaultdict(list)
    without_rut = 0
    for doc in docs:
        if doc.issuer_rut is None:
            without_rut += 1
        else:
            by_rut[doc.issuer_rut].append(doc)
    rows: list[dict[str, Any]] = []
    foreign_count = 0
    for issuer, members in by_rut.items():
        names = Counter(
            str(v.raw).strip() for d in members if (v := d.get("emisor_nombre")) is not None and str(v.raw).strip()
        )
        by_currency: dict[str, list[TaxDocument]] = defaultdict(list)
        for d in members:
            by_currency[document_currency(d)].append(d)
        clp = by_currency.pop("CLP", [])
        sums, missing = _totals(clp, "CLP")
        foreign: dict[str, dict[str, Any]] = {}
        for currency, group in sorted(by_currency.items()):
            other_sums, other_missing = _totals(group, currency)
            foreign[currency] = {
                "documents": len(group),
                **{role: _out(number) for role, number in other_sums.items()},
                "missing": other_missing,
            }
        foreign_docs = len(members) - len(clp)
        foreign_count += foreign_docs
        dates = sorted(d.issued for d in members if d.issued is not None)
        rows.append({
            "emisor_rut": issuer,
            "razon_social": names.most_common(1)[0][0] if names else None,
            "documents": len(members),
            "documents_clp": len(clp),
            "documents_foreign_currency": foreign_docs,
            "credit_notes": sum(1 for d in members if d.tipo in CREDIT_NOTE_TYPES),
            "neto": _out(sums["neto"]),
            "iva": _out(sums["iva"]),
            "exento": _out(sums["exento"]),
            "total": _out(sums["total"]),
            "missing": missing,
            "foreign_currency": foreign,
            "date_from": dates[0].isoformat() if dates else None,
            "date_to": dates[-1].isoformat() if dates else None,
        })
    rows.sort(key=lambda r: (-float(r["total"]), r["emisor_rut"]))
    return {
        "currency": "CLP",
        "suppliers": rows,
        "documents_without_valid_issuer_rut": without_rut,
        "documents_foreign_currency": foreign_count,
    }


# --------------------------------------------------------------------------------------------- export

EXPORT_COLUMNS = [
    "tipo", "folio", "fecha", "rut_emisor", "razon_social", "exento", "neto", "iva", "total",
    "documento", "documento_id",
]


def _cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return neutralize_formula(str(value))


def purchase_book_scope(docs: Sequence[TaxDocument], own_rut: str | None) -> tuple[list[TaxDocument], dict[str, Any]]:
    """Documents of the purchase book and how many were left out, for an organization whose RUT is ``own_rut``.

    With no RUT saved the book keeps every document, as before, and says so (``own_rut_configured: false``).
    With one, a document enters only when its receiver RUT, compared canonical (``app.rut``), is that RUT: a
    purchase is a document the organization received. The others are counted apart, never guessed:
    ``receptor_mismatch`` (a valid receiver RUT that is another one), ``receptor_missing`` (no receiver RUT
    extracted) and ``receptor_invalid`` (a receiver value that is not a valid RUT).

    A factura de compra (type 46) is issued by the buyer and its receiver is the seller, so it is decided by its
    issuer alone and never by its receiver: it enters when its issuer RUT is the organization's own, and any
    other one (another issuer, or no valid issuer RUT) is counted as ``purchase_invoice_not_own``. Credit and
    debit notes over a factura de compra are not told apart from other notes: they enter only by their
    receiver, like any other document."""
    canonical = rut_module.normalize(own_rut) if own_rut else None
    excluded = {"receptor_mismatch": 0, "receptor_missing": 0, "receptor_invalid": 0, "purchase_invoice_not_own": 0}
    if canonical is None:
        kept = list(docs)
    else:
        kept = []
        for doc in docs:
            if doc.tipo in PURCHASE_INVOICE_TYPES:
                issuer = doc.get("emisor_rut")
                if issuer is not None and issuer.rut == canonical:
                    kept.append(doc)
                else:
                    excluded["purchase_invoice_not_own"] += 1
                continue
            receiver = doc.get("receptor_rut")
            if receiver is None:
                excluded["receptor_missing"] += 1
            elif receiver.rut is None:
                excluded["receptor_invalid"] += 1
            elif receiver.rut != canonical:
                excluded["receptor_mismatch"] += 1
            else:
                kept.append(doc)
    return kept, {
        "own_rut_configured": canonical is not None,
        "own_rut": canonical,
        "documents_reviewed": len(docs),
        "documents_included": len(kept),
        "excluded": excluded,
    }


def purchase_book_rows(docs: Sequence[TaxDocument]) -> list[list[Any]]:
    """Libro de compras: one row per document, values as extracted (a credit note keeps its own sign).

    A value readable as an amount, date or RUT is written normalized; otherwise the text as extracted,
    neutralized against spreadsheet formulas (document text is untrusted)."""

    def amount(doc: TaxDocument, role: str) -> Any:
        value = doc.get(role)
        if value is None:
            return None
        return _out(_dec(value.number)) if value.number is not None else value.raw

    def ordered(doc: TaxDocument) -> tuple[str, str, str]:
        folio = doc.get("folio")
        return (doc.issued.isoformat() if doc.issued else "9999", (folio.text or "") if folio else "", doc.document_id)

    rows: list[list[Any]] = []
    for doc in sorted(docs, key=ordered):
        tipo, folio, fecha = doc.get("tipo"), doc.get("folio"), doc.get("fecha")
        issuer, name = doc.get("emisor_rut"), doc.get("emisor_nombre")
        rows.append([_cell(x) for x in (
            doc.tipo if tipo is not None else None,
            folio.raw if folio is not None else None,
            (doc.issued.isoformat() if doc.issued else fecha.raw) if fecha is not None else None,
            (issuer.rut or issuer.raw) if issuer is not None else None,
            name.raw if name is not None else None,
            amount(doc, "exento"),
            amount(doc, "neto"),
            amount(doc, "iva"),
            amount(doc, "total"),
            doc.filename,
            doc.document_id,
        )])
    return rows


def export_purchase_book(docs: Sequence[TaxDocument], fmt: str) -> tuple[bytes, str, str]:
    rows = purchase_book_rows(docs)
    if fmt == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(EXPORT_COLUMNS)
        writer.writerows(rows)
        return output.getvalue().encode("utf-8"), "text/csv; charset=utf-8", "libro_compras.csv"
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Libro de compras"
    sheet.append(EXPORT_COLUMNS)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return (
        buffer.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "libro_compras.xlsx",
    )
