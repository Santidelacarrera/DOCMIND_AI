"""Report templates. Each section is built only from data loaded by :mod:`app.reports.data`.

Rules every builder follows:

* A row is a record that exists in DocuMind (a document, an extracted field, a literal line of a
  page). Counts and sums are computed from those rows and nothing else; no text is generated.
* Every row names its document, and every value read from a document carries its page and the
  literal fragment (or the extracted field and its verification state) that supports it.
* A section with nothing to show says so (``NO_DATA``) instead of being filled in.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.reports.data import DocData, FieldData
from app.reports.model import MAX_CELL_CHARS, Section, clean_text
from app.reports.parsing import (
    currency_in_text,
    find_date_spans,
    format_amount,
    normalize_currency,
    parse_amount,
    parse_date_value,
)

STATUS_LABELS = {
    "UPLOADED": "Subido",
    "QUEUED": "En cola",
    "PROCESSING": "Procesando",
    "OCR_PROCESSING": "OCR en curso",
    "EXTRACTING": "Extrayendo",
    "VALIDATING": "Validando",
    "COMPLETED": "Completado",
    "FAILED": "Fallido",
    "CANCELLED": "Cancelado",
}
TRUST_LABELS = {
    "human_reviewed": "Verificado por una persona",
    "automatic_evidenced": "Automático, con evidencia en el texto",
    "automatic_evidenced_ocr": "Automático, con evidencia en texto OCR",
    "automatic_unverified": "No verificado",
}
EVIDENCE_LABELS = {
    "exact": "Exacta",
    "normalized": "Normalizada",
    "not_found": "No encontrada en el texto",
    "not_applicable": "No aplica",
    "unavailable": "No disponible",
}
REVIEW_LABELS = {
    "approved": "Aprobada por una persona",
    "pending": "Pendiente",
    "not_required": "No requerida",
    "sin_extraccion": "Sin extracción completada",
}


def _status(value: str | None) -> str:
    return STATUS_LABELS.get(value or "", "Sin procesamiento")


def _value(value: object) -> str:
    text = clean_text(value)
    return text if text else "(vacío)"


def _fold(text: str) -> str:
    """Lowercase without accents, for keyword matching only (never for output)."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(ch)
    )


def _tokens(name: str) -> set[str]:
    return set(re.split(r"[^a-z0-9]+", _fold(name))) - {""}


def _doc_ref(doc: DocData) -> dict[str, Any]:
    return {"document_id": doc.id, "documento": doc.filename}


def _field_item(doc: DocData, f: FieldData) -> dict[str, Any]:
    return {
        **_doc_ref(doc),
        "campo": f.name,
        "valor": _value(f.value),
        "verificacion": TRUST_LABELS.get(f.trust, "No verificado"),
        "evidencia": EVIDENCE_LABELS.get(f.evidence_status, f.evidence_status),
        "pagina": f.page if f.page is not None else "",
        "fragmento": clean_text(f.snippet),
    }


# ---------------------------------------------------------------- ejecutivo


def _sec_alcance(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    if not docs:
        return section.mark_empty()
    section.table(
        [("documento", "Documento"), ("proyecto", "Proyecto"), ("categoria", "Categoría"),
         ("paginas", "Páginas"), ("subido", "Subido"), ("estado", "Estado")],
        [
            {
                **_doc_ref(d),
                "proyecto": d.project_name,
                "categoria": d.category or "Sin categoría",
                "paginas": d.page_count if d.page_count is not None else "",
                "subido": d.created_at,
                "estado": _status(d.status),
            }
            for d in docs
        ],
    )


def _sec_categorias(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    if not docs:
        return section.mark_empty()
    grouped: dict[str, list[DocData]] = defaultdict(list)
    for d in docs:
        grouped[d.category or "Sin categoría"].append(d)
    section.table(
        [("categoria", "Categoría"), ("cantidad", "Documentos"), ("documentos", "Cuáles")],
        [
            {
                "categoria": cat,
                "cantidad": len(items),
                "documentos": ", ".join(d.filename for d in items[:10])
                + (f" y {len(items) - 10} más" if len(items) > 10 else ""),
                "document_ids": [d.id for d in items],
            }
            for cat, items in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        ],
    )


def _sec_procesamiento(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    if not docs:
        return section.mark_empty()
    counts = Counter(_status(d.status) for d in docs)
    section.table(
        [("estado", "Estado"), ("cantidad", "Documentos")],
        [{"estado": label, "cantidad": n} for label, n in counts.most_common()],
    )
    unfinished = [d for d in docs if d.status != "COMPLETED"]
    if unfinished:
        section.paragraph("Documentos que no terminaron su procesamiento:")
        section.table(
            [("documento", "Documento"), ("estado", "Estado"), ("codigo", "Código de falla")],
            [{**_doc_ref(d), "estado": _status(d.status), "codigo": d.failure_code or ""} for d in unfinished],
        )
    else:
        section.paragraph("Todos los documentos del alcance terminaron su procesamiento.")


_KEY_FIELDS_PER_DOCUMENT = 15


def _sec_campos_clave(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    items = [_field_item(d, f) for d in docs for f in d.fields[:_KEY_FIELDS_PER_DOCUMENT]]
    if not items:
        return section.mark_empty("Ningún documento del alcance tiene una extracción completada.")
    section.table(
        [("documento", "Documento"), ("campo", "Campo"), ("valor", "Valor"),
         ("verificacion", "Verificación"), ("pagina", "Página"), ("fragmento", "Fragmento literal")],
        items,
    )
    if any(len(d.fields) > _KEY_FIELDS_PER_DOCUMENT for d in docs):
        section.paragraph(
            f"Se muestran hasta {_KEY_FIELDS_PER_DOCUMENT} campos por documento; la plantilla "
            "«Auditoría de extracción» los lista todos."
        )


# ---------------------------------------------------------------- vencimientos

_DEADLINE_TEXT = (
    ("Vencimiento", re.compile(r"\b(?:vence|vencen|vencimiento|vencimientos|venc|vto|due|deadline)\b")),
    ("Pago", re.compile(r"\b(?:pago|pagos|pagar|pagadero|pagadera|payment|payable)\b")),
    ("Término", re.compile(
        r"\b(?:termino|terminacion|termina|expira|expiracion|expiration|expires|vigencia|vigente hasta"
        r"|finaliza|renovacion|renewal|end date|valido hasta|valida hasta|hasta el)\b"
    )),
)
_MAX_TEXT_DATES_PER_DOCUMENT = 200
# How far before a date (in the same line, after the previous date) a keyword may sit to label it.
_KEYWORD_REACH = 60
_HAS_YEAR = re.compile(r"\d{4}")


def _deadline_kind_for_field(name: str) -> str | None:
    tokens = _tokens(name)
    folded = _fold(name)
    if tokens & {"days", "dias", "dia", "day", "notice", "aviso"}:
        return None
    if tokens & {"due", "vencimiento", "vence", "deadline"} or "venc" in folded:
        return "Vencimiento"
    if (tokens & {"pago", "payment", "pay"}) and (tokens & {"date", "fecha"}):
        return "Pago"
    if (
        tokens & {"expiration", "expiry", "expira", "expiracion", "termino", "renewal", "renovacion"}
        or {"end", "date"} <= tokens
        or {"fecha", "fin"} <= tokens
        or "valid_until" in folded
        or "vigencia_hasta" in folded
    ):
        return "Término"
    return None


def _literal_window(line: str, at: int) -> str:
    """The line itself when it fits; otherwise a literal slice of it around the date at ``at``."""
    if len(line) <= MAX_CELL_CHARS:
        return line
    start = max(0, at - 120)
    end = min(len(line), start + MAX_CELL_CHARS - 2)
    return ("…" if start > 0 else "") + line[start:end] + ("…" if end < len(line) else "")


@dataclass
class _Deadline:
    when: date
    item: dict[str, Any]


def _collect_deadlines(docs: list[DocData], cutoff: date) -> tuple[list[_Deadline], list[dict[str, Any]]]:
    found: list[_Deadline] = []
    unreadable: list[dict[str, Any]] = []
    for d in docs:
        seen: set[tuple[str, int | None]] = set()
        for f in d.fields:
            kind = _deadline_kind_for_field(f.name)
            if kind is None or f.value in (None, ""):
                continue
            when = parse_date_value(f.value)
            if when is None:
                unreadable.append(_field_item(d, f))
                continue
            seen.add((when.isoformat(), f.page))
            found.append(_Deadline(when, {
                **_doc_ref(d),
                "fecha": when.isoformat(),
                "dias": (when - cutoff).days,
                "tipo": kind,
                "origen": f"Campo extraído «{clean_text(f.name, limit=80)}»",
                "verificacion": TRUST_LABELS.get(f.trust, "No verificado"),
                "pagina": f.page if f.page is not None else "",
                "fragmento": clean_text(f.snippet),
            }))
        text_dates = 0
        for page_number, text in d.pages:
            for raw_line in text.splitlines():
                if not _HAS_YEAR.search(raw_line):  # every date pattern has a 4-digit year
                    continue
                line = clean_text(raw_line, limit=None)
                if not line:
                    continue
                previous_end = 0
                for start, end, when, _literal in find_date_spans(line):
                    lead = _fold(line[max(previous_end, start - _KEYWORD_REACH):start])
                    previous_end = end
                    kind = next((k for k, rx in _DEADLINE_TEXT if rx.search(lead)), None)
                    if kind is None:
                        continue
                    if (when.isoformat(), page_number) in seen or text_dates >= _MAX_TEXT_DATES_PER_DOCUMENT:
                        continue
                    seen.add((when.isoformat(), page_number))
                    text_dates += 1
                    found.append(_Deadline(when, {
                        **_doc_ref(d),
                        "fecha": when.isoformat(),
                        "dias": (when - cutoff).days,
                        "tipo": kind,
                        "origen": "Texto del documento",
                        "verificacion": "Cita literal del documento",
                        "pagina": page_number,
                        "fragmento": _literal_window(line, start),
                    }))
    found.sort(key=lambda x: (x.when, x.item["documento"], str(x.item["pagina"])))
    return found, unreadable


def _deadlines(
    ctx: dict[str, Any], docs: list[DocData], cutoff: date
) -> tuple[list[_Deadline], list[dict[str, Any]]]:
    if "deadlines" not in ctx:  # computed once per report, shared by its sections
        ctx["deadlines"] = _collect_deadlines(docs, cutoff)
    result: tuple[list[_Deadline], list[dict[str, Any]]] = ctx["deadlines"]
    return result


_DEADLINE_COLUMNS = [
    ("fecha", "Fecha"), ("dias", "Días desde el corte"), ("tipo", "Tipo"), ("documento", "Documento"),
    ("origen", "Origen"), ("verificacion", "Verificación"), ("pagina", "Página"), ("fragmento", "Fragmento literal"),
]


def _window(days: int) -> str:
    if days <= 30:
        return "0 a 30 días"
    if days <= 60:
        return "31 a 60 días"
    return "61 a 90 días"


def _sec_proximos(docs: list[DocData], cutoff: date, section: Section, ctx: dict[str, Any]) -> None:
    deadlines, _ = _deadlines(ctx, docs, cutoff)
    upcoming = [d.item | {"ventana": _window(d.item["dias"])} for d in deadlines if 0 <= d.item["dias"] <= 90]
    if not upcoming:
        return section.mark_empty("No hay fechas de vencimiento, pago o término en los próximos 90 días "
                                  "con respaldo en los documentos del alcance.")
    counts = Counter(i["ventana"] for i in upcoming)
    section.paragraph(
        f"Respecto del {cutoff.isoformat()}: {counts.get('0 a 30 días', 0)} en 0 a 30 días, "
        f"{counts.get('31 a 60 días', 0)} en 31 a 60 días y {counts.get('61 a 90 días', 0)} en 61 a 90 días."
    )
    section.table([("ventana", "Ventana"), *_DEADLINE_COLUMNS], upcoming)


def _sec_vencidos(docs: list[DocData], cutoff: date, section: Section, ctx: dict[str, Any]) -> None:
    deadlines, _ = _deadlines(ctx, docs, cutoff)
    past = [d.item for d in deadlines if d.item["dias"] < 0]
    if not past:
        return section.mark_empty("No hay fechas anteriores a la fecha de corte con respaldo en los documentos.")
    section.table(_DEADLINE_COLUMNS, past)


def _sec_posteriores(docs: list[DocData], cutoff: date, section: Section, ctx: dict[str, Any]) -> None:
    deadlines, _ = _deadlines(ctx, docs, cutoff)
    later = [d.item for d in deadlines if d.item["dias"] > 90]
    if not later:
        return section.mark_empty("No hay fechas posteriores a 90 días con respaldo en los documentos.")
    section.table(_DEADLINE_COLUMNS, later)


def _sec_no_interpretadas(docs: list[DocData], cutoff: date, section: Section, ctx: dict[str, Any]) -> None:
    _, unreadable = _deadlines(ctx, docs, cutoff)
    if not unreadable:
        return section.mark_empty("Todos los campos de fecha extraídos se pudieron interpretar.")
    section.paragraph("Campos de fecha cuyo valor no es una fecha reconocible; no se interpretan ni se corrigen.")
    section.table(
        [("documento", "Documento"), ("campo", "Campo"), ("valor", "Valor"), ("verificacion", "Verificación"),
         ("pagina", "Página"), ("fragmento", "Fragmento literal")],
        unreadable,
    )


# ---------------------------------------------------------------- financiero

_MONEY_MARKERS = (
    "amount", "monto", "total", "subtotal", "iva", "tax", "neto", "importe", "valor", "value", "price",
    "precio", "premium", "prima", "deductible", "deducible", "coverage", "cobertura", "saldo", "balance",
    "fee", "cargo", "cost", "costo",
)
_NOT_MONEY = {
    "date", "fecha", "days", "dias", "number", "numero", "num", "nro", "folio", "rut", "terms", "plazo",
    "id", "percent", "porcentaje", "rate", "tasa", "count", "cantidad", "qty", "currency", "moneda",
}
_CURRENCY_FIELDS = {"currency", "moneda", "divisa"}


def _is_money_field(name: str) -> bool:
    tokens = _tokens(name)
    if tokens & _NOT_MONEY:
        return False
    folded = _fold(name)
    return any(marker in folded for marker in _MONEY_MARKERS)


@dataclass
class _Money:
    doc: DocData
    field: FieldData
    amount: Decimal
    currency: str
    currency_source: str


def _collect_money(docs: list[DocData]) -> list[_Money]:
    out: list[_Money] = []
    for d in docs:
        doc_currency = next(
            (c for f in d.fields if _fold(f.name) in _CURRENCY_FIELDS if (c := normalize_currency(f.value))),
            None,
        )
        for f in d.fields:
            if not _is_money_field(f.name):
                continue
            parsed = parse_amount(f.value)
            if parsed is None:
                continue
            amount, written = parsed
            if written:
                currency, source = written, "junto al valor"
            elif (in_text := currency_in_text(f.snippet)) is not None:
                currency, source = in_text, "en el fragmento"
            elif doc_currency:
                currency, source = doc_currency, "campo de moneda del documento"
            else:
                currency, source = "No indicada", "sin respaldo"
            out.append(_Money(d, f, amount, currency, source))
    return out


def _money(ctx: dict[str, Any], docs: list[DocData]) -> list[_Money]:
    if "money" not in ctx:
        ctx["money"] = _collect_money(docs)
    result: list[_Money] = ctx["money"]
    return result


def _verified(f: FieldData) -> bool:
    return f.trust == "human_reviewed"


def _sec_montos(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    money = _money(ctx, docs)
    if not money:
        return section.mark_empty("No hay montos en campos extraídos de los documentos del alcance.")
    section.table(
        [("documento", "Documento"), ("campo", "Campo"), ("monto", "Monto"), ("moneda", "Moneda"),
         ("verificacion", "Verificación"), ("evidencia", "Evidencia"), ("pagina", "Página"),
         ("fragmento", "Fragmento literal")],
        [
            {
                **_doc_ref(m.doc),
                "campo": m.field.name,
                "monto": format_amount(m.amount),
                "monto_decimal": str(m.amount),
                "moneda": m.currency,
                "moneda_origen": m.currency_source,
                "verificacion": "Verificado por una persona" if _verified(m.field) else "No verificado",
                "evidencia": EVIDENCE_LABELS.get(m.field.evidence_status, m.field.evidence_status),
                "pagina": m.field.page if m.field.page is not None else "",
                "fragmento": clean_text(m.field.snippet),
            }
            for m in money
        ],
    )


def _sec_totales(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    money = _money(ctx, docs)
    if not money:
        return section.mark_empty("No hay montos que sumar en el alcance.")
    groups: dict[tuple[str, str], list[_Money]] = defaultdict(list)
    for m in money:
        groups[(m.currency, m.field.name)].append(m)
    section.paragraph(
        "Sumas por moneda y por campo: nunca se suman monedas distintas ni campos distintos "
        "(por ejemplo, neto, IVA y total no se mezclan)."
    )
    items = []
    for (currency, name), rows in sorted(groups.items()):
        verified = sum((m.amount for m in rows if _verified(m.field)), Decimal(0))
        unverified = sum((m.amount for m in rows if not _verified(m.field)), Decimal(0))
        items.append({
            "moneda": currency,
            "campo": name,
            "documentos": len({m.doc.id for m in rows}),
            "suma": format_amount(verified + unverified),
            "suma_verificada": format_amount(verified),
            "suma_no_verificada": format_amount(unverified),
            "document_ids": sorted({m.doc.id for m in rows}),
        })
    section.table(
        [("moneda", "Moneda"), ("campo", "Campo"), ("documentos", "Documentos"), ("suma", "Suma"),
         ("suma_verificada", "Verificado por una persona"), ("suma_no_verificada", "No verificado")],
        items,
    )


# ---------------------------------------------------------------- auditoría de extracción


def _sec_resumen_extraccion(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    if not docs:
        return section.mark_empty()
    items = []
    for d in docs:
        evidence = Counter(f.evidence_status for f in d.fields)
        items.append({
            **_doc_ref(d),
            "estado": _status(d.status),
            "modelo": " / ".join(x for x in (d.provider, d.model) if x) or "",
            "campos": len(d.fields),
            "exacta": evidence.get("exact", 0),
            "normalizada": evidence.get("normalized", 0),
            "sin_evidencia": len(d.fields) - evidence.get("exact", 0) - evidence.get("normalized", 0),
            "verificados": sum(1 for f in d.fields if f.manually_verified),
            "revision": REVIEW_LABELS.get(d.review_status, d.review_status),
        })
    section.table(
        [("documento", "Documento"), ("estado", "Estado"), ("modelo", "Modelo"), ("campos", "Campos"),
         ("exacta", "Evidencia exacta"), ("normalizada", "Normalizada"), ("sin_evidencia", "Sin evidencia"),
         ("verificados", "Verificados por persona"), ("revision", "Revisión")],
        items,
    )


def _confidence(value: float | None) -> str:
    return f"{value:.2f}" if isinstance(value, (int, float)) else "No informada"


def _sec_campos(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    items = [
        _field_item(d, f) | {"confianza": _confidence(f.confidence)} for d in docs for f in d.fields
    ]
    if not items:
        return section.mark_empty("Ningún documento del alcance tiene una extracción completada.")
    section.paragraph("La confianza la informa el modelo y no está calibrada: sirve para ordenar, no es una probabilidad.")
    section.table(
        [("documento", "Documento"), ("campo", "Campo"), ("valor", "Valor"), ("confianza", "Confianza"),
         ("evidencia", "Evidencia"), ("verificacion", "Verificación"), ("pagina", "Página"),
         ("fragmento", "Fragmento literal")],
        items,
    )


def _sec_correcciones(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    items = [
        {
            **_doc_ref(d),
            "campo": f.name,
            "original": _value(f.original_value),
            "actual": _value(f.value),
            "motivo": clean_text(f.correction_reason),
            "fecha": f.corrected_at or "",
            "cambio": f.value != f.original_value,
        }
        for d in docs
        for f in d.fields
        if f.manually_verified or f.value != f.original_value
    ]
    if not items:
        return section.mark_empty("Ninguna persona corrigió ni confirmó campos en el alcance.")
    section.table(
        [("documento", "Documento"), ("campo", "Campo"), ("original", "Valor del modelo"),
         ("actual", "Valor actual"), ("motivo", "Motivo"), ("fecha", "Fecha")],
        items,
    )


def _sec_pendientes(docs: list[DocData], _: date, section: Section, ctx: dict[str, Any]) -> None:
    items = []
    for d in docs:
        reasons: dict[str, list[str]] = defaultdict(list)
        for issue in d.validation_issues:
            name = issue.get("field")
            if isinstance(name, str):
                reasons[name].append(clean_text(issue.get("rule") or issue.get("message"), limit=80))
        for f in d.fields:
            if f.needs_review:
                items.append(_field_item(d, f) | {"motivo": ", ".join(r for r in reasons.get(f.name, []) if r)
                                                  or "Marcado por la validación"})
    pending_docs = [d for d in docs if d.review_status == "pending"]
    if not items and not pending_docs:
        return section.mark_empty("No hay campos ni documentos pendientes de revisión humana.")
    if pending_docs:
        section.paragraph(f"Documentos con revisión pendiente: {len(pending_docs)}.")
    if items:
        section.table(
            [("documento", "Documento"), ("campo", "Campo"), ("valor", "Valor"), ("motivo", "Motivo"),
             ("pagina", "Página"), ("fragmento", "Fragmento literal")],
            items,
        )


# ---------------------------------------------------------------- catalog

Builder = Callable[[list[DocData], date, Section, dict[str, Any]], None]


@dataclass(frozen=True)
class SectionSpec:
    id: str
    title: str
    description: str
    build: Builder


@dataclass(frozen=True)
class TemplateSpec:
    id: str
    name: str
    description: str
    disclaimer: str
    needs_pages: bool
    sections: tuple[SectionSpec, ...]

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "disclaimer": self.disclaimer,
            "sections": [{"id": s.id, "title": s.title, "description": s.description} for s in self.sections],
        }


_BASE_DISCLAIMER = (
    "Cada fila sale de un documento de DocuMind y cita su página y fragmento literal, o el campo "
    "extraído con su estado de verificación. Una sección sin datos lo indica; no se completa con supuestos."
)

TEMPLATES: dict[str, TemplateSpec] = {
    t.id: t
    for t in (
        TemplateSpec(
            "ejecutivo", "Ejecutivo",
            "Documentos del alcance, categorías, estado de procesamiento y campos clave por documento.",
            _BASE_DISCLAIMER, False,
            (
                SectionSpec("alcance", "Documentos del alcance", "Lista de documentos incluidos.", _sec_alcance),
                SectionSpec("categorias", "Categorías", "Documentos por categoría.", _sec_categorias),
                SectionSpec("procesamiento", "Estado de procesamiento", "Estados y fallas de procesamiento.",
                            _sec_procesamiento),
                SectionSpec("campos_clave", "Campos clave por documento",
                            "Campos extraídos con su verificación y evidencia.", _sec_campos_clave),
            ),
        ),
        TemplateSpec(
            "vencimientos", "Vencimientos",
            "Fechas de vencimiento, pago y término de campos extraídos y del texto, ordenadas respecto de una "
            "fecha de corte.",
            _BASE_DISCLAIMER + " Las fechas numéricas se leen como día/mes/año.", True,
            (
                SectionSpec("proximos", "Próximos 90 días", "Fechas entre el corte y 90 días después, "
                            "en ventanas de 30, 60 y 90 días.", _sec_proximos),
                SectionSpec("vencidos", "Anteriores a la fecha de corte", "Fechas ya pasadas.", _sec_vencidos),
                SectionSpec("posteriores", "Después de 90 días", "Fechas más lejanas.", _sec_posteriores),
                SectionSpec("no_interpretadas", "Campos de fecha no interpretables",
                            "Campos de fecha cuyo valor no es una fecha reconocible.", _sec_no_interpretadas),
            ),
        ),
        TemplateSpec(
            "financiero", "Financiero",
            "Montos de campos extraídos por documento y totales por moneda.",
            _BASE_DISCLAIMER + " Este informe no es contabilidad oficial ni reemplaza la revisión de un "
            "contador: agrega montos tal como se extrajeron, y marca «No verificado» todo lo que no revisó "
            "una persona.",
            False,
            (
                SectionSpec("montos", "Montos por documento", "Cada monto con su moneda, verificación y evidencia.",
                            _sec_montos),
                SectionSpec("totales", "Totales por moneda", "Sumas por moneda y campo, separando lo verificado.",
                            _sec_totales),
            ),
        ),
        TemplateSpec(
            "auditoria", "Auditoría de extracción",
            "Campos, confianza, evidencia, correcciones y pendientes de revisión.",
            _BASE_DISCLAIMER, False,
            (
                SectionSpec("resumen", "Resumen por documento", "Evidencia y revisión de cada documento.",
                            _sec_resumen_extraccion),
                SectionSpec("campos", "Campos extraídos", "Todos los campos con confianza y evidencia.", _sec_campos),
                SectionSpec("correcciones", "Correcciones humanas", "Campos corregidos o confirmados por una persona.",
                            _sec_correcciones),
                SectionSpec("pendientes", "Pendientes de revisión", "Campos que esperan revisión humana.",
                            _sec_pendientes),
            ),
        ),
    )
}


def list_templates() -> list[dict[str, Any]]:
    return [t.describe() for t in TEMPLATES.values()]


def build_sections(template: TemplateSpec, wanted: list[str], docs: list[DocData], cutoff: date) -> list[Section]:
    """The requested sections, in the template's order (``wanted`` is already validated)."""
    out = []
    ctx: dict[str, Any] = {}
    for spec in template.sections:
        if spec.id not in wanted:
            continue
        section = Section(spec.id, spec.title)
        spec.build(docs, cutoff, section, ctx)
        if not section.blocks:
            section.mark_empty()
        out.append(section)
    return out
