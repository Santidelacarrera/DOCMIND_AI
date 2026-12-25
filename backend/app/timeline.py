"""Documentary timeline (DocuMind 2.0, module M5).

Builds dated events from two sources, computed on request (nothing is stored):

1. **Extracted fields.** The fields of each document's latest COMPLETED extraction run whose
   ``value`` is a date. ``value`` already carries human corrections, so a person's correction moves
   the event. A field that no person verified only counts when the pipeline located it in the text
   (``evidence_status`` exact / normalized / weak / ambiguous_date, with a page and a literal
   snippet): a value the model returned without support in the document is not presented as a fact.
   A field a person verified always counts; the person is its evidence.
2. **Page text.** The dates :func:`app.intelligence.extract_entities` finds in the processed pages,
   each with its page and a literal snippet around it.

Every event carries the document, the page and the literal fragment that supports it. Nothing is
invented: a date is accepted only when :func:`parse_date` reads a complete day, month and year from
it (no missing year or day is filled in, no two-digit year is expanded), and a type is only assigned
when a keyword is present; otherwise the event is ``otro``.

Document text is untrusted data. It is only matched against fixed patterns here, never interpreted.

Event types and the Spanish rules that infer them
-------------------------------------------------
Keywords are compared case- and accent-insensitively, as whole words (``exact``) or word beginnings
(``prefixes``). Types are listed in priority order: when one label names several (``fecha de
vencimiento del pago``) the first type in this order wins (``vencimiento``).

* ``renovacion``     -- renovación, renueva, prórroga, renewal.
* ``plazo_procesal`` -- audiencia, comparendo, comparecencia, notificación, demanda, contestación,
  apelación, recurso, tribunal, juzgado, hearing, deadline; ``plazo`` alone is a weak word (below).
* ``vencimiento``    -- vence, vencimiento, expira, expiración, caduca, due, expiry, maturity.
* ``pago``           -- pago, pagado/a, pagar, abono, cuota, payment, paid.
* ``firma``          -- firma, firmado/a, suscrito/a, suscripción, celebrado/a, signature, signed.
* ``emision``        -- emisión, emitido/a, expedición, otorgamiento, factura, invoice, issued.
* ``termino``        -- término, terminación, fin, finaliza, cese, conclusión, end; ``hasta`` and
  ``until`` are weak words.
* ``inicio``         -- inicio, comienzo, start, effective, commencement; ``vigencia``, ``vigente``,
  ``vigor`` and ``desde`` are weak words.
* ``otro``           -- no keyword applies.

*Weak words* (``plazo``, ``vigencia``, ``vigente``, ``vigor``, ``desde``, ``hasta``, ``until``) say
little on their own (``plazo de pago`` is a payment, ``fin de vigencia`` an end), so they only decide
when no other keyword is in the label; among weak words the one closest to the date wins
(``vigente hasta el ...`` is ``termino``, ``vigencia desde el ...`` is ``inicio``).

*Field names* are split into words (``fecha_vencimiento``, ``dueDate``, ``FchEmis``) and the rules
above apply to them. When the name says nothing (``date``, ``fecha``) the literal snippet of the
field is read as page text.

*Page text*: the label of a date is the text right before it, back to the previous date, the start
of a sentence (``. ``, ``;``, ``|``) or 80 characters, whichever comes first. Keywords there decide,
by the rules above. If there are none, the text right after the date (up to 30 characters, until the
next date or sentence end) is read the same way (``15/03/2026 (fecha de emisión)``).

Deduplication
-------------
A date found in the text of a document that also has a date field with that same date is the same
event: it is not listed again, and the field's event records ``also_in_text`` (and borrows the page
and fragment when the field has none). Text mentions of one date with the same type in one document
are listed once, on the first page that has it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.intelligence import _DATE_RE, extract_entities

# ---------------------------------------------------------------------------------------------
# Event types
# ---------------------------------------------------------------------------------------------

EVENT_TYPES: dict[str, str] = {
    "emision": "Emisión",
    "vencimiento": "Vencimiento",
    "pago": "Pago",
    "firma": "Firma",
    "inicio": "Inicio",
    "termino": "Término",
    "renovacion": "Renovación",
    "plazo_procesal": "Plazo procesal / audiencia",
    "otro": "Otro",
}

ORIGIN_FIELD = "campo_extraido"
ORIGIN_TEXT = "texto"
ORIGIN_LABELS = {ORIGIN_FIELD: "Campo extraído", ORIGIN_TEXT: "Texto"}

# Evidence statuses (app.provenance) that place an unverified field's value in the document text.
LOCATED_EVIDENCE = frozenset({"exact", "normalized", "weak", "ambiguous_date"})

# Text dates read per document: extract_entities keeps at most this many per document.
MAX_TEXT_DATES_PER_DOCUMENT = 50
MAX_FRAGMENT_CHARS = 300


@dataclass(frozen=True)
class _TypeRule:
    code: str
    exact: frozenset[str]
    prefixes: tuple[str, ...] = ()
    weak: frozenset[str] = frozenset()


# Priority order (see the module docstring). Words are written without accents, in lower case.
_TYPE_RULES: tuple[_TypeRule, ...] = (
    _TypeRule(
        "renovacion",
        frozenset({"renueva", "renuevan", "renovara", "renewal", "renew", "renews", "renewed"}),
        ("renov", "prorrog"),
    ),
    _TypeRule(
        "plazo_procesal",
        frozenset(
            {
                "audiencia", "audiencias", "comparendo", "demanda", "recurso", "tribunal", "juzgado",
                "hearing", "deadline", "court",
            }
        ),
        ("comparec", "notific", "contestac", "apelac"),
        weak=frozenset({"plazo", "plazos"}),
    ),
    _TypeRule(
        "vencimiento",
        frozenset({"vence", "vencen", "vencera", "due", "expiry", "expires", "expira", "maturity"}),
        ("venc", "expir", "caduc"),
    ),
    _TypeRule(
        "pago",
        frozenset(
            {
                "pago", "pagos", "pagado", "pagada", "pagar", "pagadero", "pagadera", "abono", "cuota",
                "cuotas", "payment", "payments", "paid",
            }
        ),
    ),
    _TypeRule(
        "firma",
        frozenset(
            {
                "firma", "firmas", "firmado", "firmada", "firmaron", "suscrito", "suscrita",
                "celebrado", "celebrada", "signature", "signed",
            }
        ),
        ("suscrip", "signat"),
    ),
    _TypeRule(
        "emision",
        frozenset({"emitido", "emitida", "emite", "factura", "invoice", "issued", "issue"}),
        ("emis", "expedic", "otorg"),
    ),
    _TypeRule(
        "termino",
        frozenset(
            {
                "termino", "terminacion", "termina", "terminara", "fin", "finaliza", "finalizacion",
                "cese", "conclusion", "end", "ends",
            }
        ),
        weak=frozenset({"hasta", "until"}),
    ),
    _TypeRule(
        "inicio",
        frozenset({"inicio", "inicia", "comienzo", "comienza", "start", "starts", "effective"}),
        ("commenc",),
        weak=frozenset({"vigencia", "vigente", "vigor", "desde"}),
    ),
)
_PRIORITY = {rule.code: index for index, rule in enumerate(_TYPE_RULES)}


def _fold(text: str) -> str:
    """Lower case without accents, one character per input character (positions are kept)."""
    out: list[str] = []
    for ch in text:
        base = unicodedata.normalize("NFD", ch)[0].lower()
        out.append(base[0] if base else " ")
    return "".join(out)


def _word_type(word: str) -> tuple[str, bool] | None:
    """(type, weak) of one folded word, or None."""
    for rule in _TYPE_RULES:
        if word in rule.exact or any(word.startswith(p) for p in rule.prefixes):
            return rule.code, False
    for rule in _TYPE_RULES:
        if word in rule.weak:
            return rule.code, True
    return None


def _choose(typed: Sequence[tuple[str, bool]]) -> str | None:
    """Strong keywords by priority; else the last weak keyword (the one nearest the date)."""
    strong = [code for code, weak in typed if not weak]
    if strong:
        return min(strong, key=lambda code: _PRIORITY[code])
    if typed:
        return typed[-1][0]
    return None


_WORD = re.compile(r"[a-z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def type_from_field_name(name: str) -> str:
    """The event type a field name states, or ``otro``."""
    words = _WORD.findall(_fold(_CAMEL.sub(" ", name)))
    typed = [t for t in (_word_type(w) for w in words) if t is not None]
    return _choose(typed) or "otro"


_SENTENCE_BREAK = re.compile(r"\.\s|[;|\n]")
_LABEL_BEFORE = 80
_LABEL_AFTER = 30


def type_from_context(text: str, start: int, end: int) -> str:
    """The event type stated by the literal text around the date at ``text[start:end]``."""
    folded = _fold(text)
    others = [(m.start(), m.end()) for m in _DATE_RE.finditer(text) if not (m.start() < end and m.end() > start)]

    # Label before the date: back to the previous date, a sentence break or _LABEL_BEFORE chars.
    left = max(0, start - _LABEL_BEFORE)
    for o_start, o_end in others:
        if o_end <= start:
            left = max(left, o_end)
    for brk in _SENTENCE_BREAK.finditer(folded, left, start):
        left = max(left, brk.end())
    before = [t for t in (_word_type(m.group(0)) for m in _WORD.finditer(folded, left, start)) if t]
    chosen = _choose(before)
    if chosen:
        return chosen

    # Text right after the date: up to the next date, a sentence break or _LABEL_AFTER chars.
    right = min(len(text), end + _LABEL_AFTER)
    for o_start, _o_end in others:
        if o_start >= end:
            right = min(right, o_start)
    brk_after = _SENTENCE_BREAK.search(folded, end, right)
    if brk_after:
        right = brk_after.start()
    after = [t for t in (_word_type(m.group(0)) for m in _WORD.finditer(folded, end, right)) if t]
    # After the date the nearest weak word is the first one, not the last.
    strong_after = [code for code, weak in after if not weak]
    if strong_after:
        return min(strong_after, key=lambda code: _PRIORITY[code])
    return after[0][0] if after else "otro"


# ---------------------------------------------------------------------------------------------
# Date parser
# ---------------------------------------------------------------------------------------------

MIN_YEAR = 1900  # OCR noise ("0026", "9999") is not a date of a business document
MAX_YEAR = 2199

_MONTHS: dict[str, int] = {}
for _number, _names in enumerate(
    (
        ("enero", "ene", "january", "jan"),
        ("febrero", "feb", "february"),
        ("marzo", "mar", "march"),
        ("abril", "abr", "april", "apr"),
        ("mayo", "may"),
        ("junio", "jun", "june"),
        ("julio", "jul", "july"),
        ("agosto", "ago", "august", "aug"),
        ("septiembre", "setiembre", "sep", "sept", "set", "september"),
        ("octubre", "oct", "october"),
        ("noviembre", "nov", "november"),
        ("diciembre", "dic", "december", "dec"),
    ),
    start=1,
):
    for _name in _names:
        _MONTHS[_name] = _number

_ISO_DATE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})(?:[t ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:z|[+-]\d{2}:?\d{2})?)?"
)
# Day first (Chile): dd-mm-aaaa, dd/mm/aaaa, dd.mm.aaaa, one separator used twice.
_DMY_DATE = re.compile(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4})")
# "15 de marzo de 2026", "1° de marzo de 2026", "15 mar. 2026", "15 de marzo del año 2026".
_WORD_DATE = re.compile(r"(\d{1,2})(?:o|°|º)?\s+(?:de\s+)?([a-z]+)\.?,?\s+(?:del?\s+)?(?:ano\s+)?(\d{4})")


def _build(year: int, month: int, day: int) -> date | None:
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date(value: object) -> date | None:
    """A complete calendar date written in ``value``, or None.

    Accepted, as the whole value: ISO ``2026-03-15`` (optionally with a time, whose date part is
    taken as written), ``15-03-2026``, ``15/03/2026``, ``15.03.2026`` (day first) and
    ``15 de marzo de 2026`` (Spanish or English month names and their abbreviations). A value
    without a year or a day, a two-digit year, an impossible day (``31/02/2026``) or a year outside
    1900-2199 is not a date: nothing is guessed.
    """
    if not isinstance(value, str):
        return None
    text = " ".join(_fold(value).split())
    if not text or len(text) > 64:
        return None
    if m := _ISO_DATE.fullmatch(text):
        return _build(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m := _DMY_DATE.fullmatch(text):
        return _build(int(m.group(4)), int(m.group(3)), int(m.group(1)))
    if m := _WORD_DATE.fullmatch(text):
        month = _MONTHS.get(m.group(2))
        if month is None:
            return None
        return _build(int(m.group(3)), month, int(m.group(1)))
    return None


# ---------------------------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DocumentInfo:
    id: str
    filename: str
    project_id: str
    project_name: str | None
    category: str | None


@dataclass(frozen=True)
class FieldInput:
    name: str
    value: Any
    page: int | None
    source_text: str | None
    confidence: float | None
    manually_verified: bool
    evidence_status: str | None


@dataclass
class TimelineEvent:
    date: date
    type: str
    document: DocumentInfo
    page: int | None
    fragment: str | None
    origin: str
    field_name: str | None = None
    verified: bool = False
    confidence: float | None = None
    evidence_status: str | None = None
    also_in_text: bool = False
    text_pages: list[int] = field(default_factory=list)

    def key(self) -> str:
        source = f"f:{self.field_name}" if self.origin == ORIGIN_FIELD else f"t:{self.page}"
        return f"{self.document.id}:{source}:{self.date.isoformat()}:{self.type}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.key(),
            "date": self.date.isoformat(),
            "type": self.type,
            "type_label": EVENT_TYPES[self.type],
            "document": {
                "id": self.document.id,
                "filename": self.document.filename,
                "project_id": self.document.project_id,
                "project_name": self.document.project_name,
                "category": self.document.category,
            },
            "page": self.page,
            "fragment": self.fragment,
            "origin": self.origin,
            "origin_label": ORIGIN_LABELS[self.origin],
            "field_name": self.field_name,
            "verified": self.verified,
            "confidence": self.confidence,
            "evidence_status": self.evidence_status,
            "also_in_text": self.also_in_text,
            "text_pages": sorted(self.text_pages),
        }


def _fragment(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = " ".join(text.split())
    return cleaned[:MAX_FRAGMENT_CHARS] or None


def _locate(snippet: str, value: str) -> tuple[int, int] | None:
    """Where ``value`` sits in its snippet: the occurrence nearest the snippet's centre."""
    hay, needle = snippet.casefold(), " ".join(value.split()).casefold()
    if not needle:
        return None
    starts: list[int] = []
    pos = hay.find(needle)
    while pos != -1:
        starts.append(pos)
        pos = hay.find(needle, pos + 1)
    if not starts:
        return None
    centre = len(hay) // 2
    best = min(starts, key=lambda s: abs(s + len(needle) // 2 - centre))
    return best, best + len(needle)


def _field_context_type(source_text: str | None, when: date) -> str:
    """Type read from a field's snippet, at the occurrence of the field's own date."""
    if not source_text:
        return "otro"
    for m in _DATE_RE.finditer(source_text):
        if parse_date(m.group(0)) == when:
            return type_from_context(source_text, m.start(), m.end())
    return "otro"


def field_events(doc: DocumentInfo, fields: Iterable[FieldInput]) -> list[TimelineEvent]:
    events: list[TimelineEvent] = []
    for f in fields:
        when = parse_date(f.value)
        if when is None:
            continue
        located = f.evidence_status in LOCATED_EVIDENCE and f.page is not None and bool(f.source_text)
        if not (f.manually_verified or located):
            continue  # no evidence in the document and no person vouched for it
        kind = type_from_field_name(f.name)
        if kind == "otro":
            kind = _field_context_type(f.source_text, when)
        events.append(
            TimelineEvent(
                date=when,
                type=kind,
                document=doc,
                page=f.page,
                fragment=_fragment(f.source_text),
                origin=ORIGIN_FIELD,
                field_name=f.name,
                verified=bool(f.manually_verified),
                confidence=f.confidence,
                evidence_status=f.evidence_status,
            )
        )
    return events


def text_events(doc: DocumentInfo, pages_text: Sequence[str]) -> list[TimelineEvent]:
    found = extract_entities(pages_text, limit_per_kind=MAX_TEXT_DATES_PER_DOCUMENT)["dates"]
    events: list[TimelineEvent] = []
    for item in found:
        when = parse_date(item["value"])
        if when is None:
            continue
        snippet = item["snippet"]
        span = _locate(snippet, item["value"])
        kind = type_from_context(snippet, *span) if span else "otro"
        events.append(
            TimelineEvent(
                date=when,
                type=kind,
                document=doc,
                page=int(item["page"]),
                fragment=_fragment(snippet),
                origin=ORIGIN_TEXT,
            )
        )
    return events


def document_events(
    doc: DocumentInfo, fields: Iterable[FieldInput], pages_text: Sequence[str]
) -> list[TimelineEvent]:
    """All events of one document, deduplicated (see the module docstring)."""
    from_fields = field_events(doc, fields)
    by_date: dict[date, list[TimelineEvent]] = {}
    for ev in from_fields:
        by_date.setdefault(ev.date, []).append(ev)

    from_text: list[TimelineEvent] = []
    seen: set[tuple[date, str]] = set()
    for ev in text_events(doc, pages_text):
        twins = by_date.get(ev.date)
        if twins:
            for twin in twins:
                twin.also_in_text = True
                if ev.page is not None and ev.page not in twin.text_pages:
                    twin.text_pages.append(ev.page)
                if twin.page is None and twin.fragment is None:
                    twin.page, twin.fragment = ev.page, ev.fragment
            continue
        if (ev.date, ev.type) in seen:
            continue
        seen.add((ev.date, ev.type))
        from_text.append(ev)
    return from_fields + from_text


def sort_events(events: list[TimelineEvent]) -> list[TimelineEvent]:
    return sorted(
        events,
        key=lambda e: (
            e.date,
            e.document.filename.casefold(),
            e.document.id,
            e.page if e.page is not None else 0,
            0 if e.origin == ORIGIN_FIELD else 1,
            _PRIORITY.get(e.type, len(_PRIORITY)),
            e.field_name or "",
        ),
    )


def filter_events(
    events: Iterable[TimelineEvent],
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    types: set[str] | None = None,
) -> list[TimelineEvent]:
    return [
        e
        for e in events
        if (date_from is None or e.date >= date_from)
        and (date_to is None or e.date <= date_to)
        and (not types or e.type in types)
    ]
