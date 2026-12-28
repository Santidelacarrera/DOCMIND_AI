"""Deterministic contractual-risk detector (DocuMind 2.0, module M21).

Reads the processed text of a document's pages (``DocumentPage.text``) and flags clauses that usually
deserve a closer legal look: penalties, automatic renewal, guarantees, early termination, exclusivity,
unilateral changes, notice periods, liability limits, jurisdiction/arbitration, assignment,
confidentiality terms and internal contradictions.

How it works
------------
* The page text is cut into clauses (sentence ends, blank lines, a line that ends in ``.`` or ``:``
  and a line that starts a heading or a list item). A line wrapped in the middle of a sentence stays
  in the same clause.
* Each clause is matched against Spanish rules written without accents on a *folded* copy of the
  text (lower case, accents removed, one character per character), so "Renovación Automática",
  "renovacion automatica" and "RENOVACIÓN AUTOMÁTICA" match alike and every offset in the folded copy
  is the same offset in the original text.
* A finding is only produced from a literal match: it carries the page, the clause exactly as it is
  written in the document, its character offsets in the page text and the matched phrase. With no
  literal evidence there is no finding. Nothing in the document is ever executed or followed: the text
  is only matched against fixed patterns.
* Internal contradictions reuse ``app.rag.conflicts`` (the detector ``compare_documents`` uses): two
  clauses of the same document that state the same thing with different dates or figures, or one of
  them negated.

Severity criteria (explicit, per category)
------------------------------------------
=========================  =====================================================================
Category                   Criterion
=========================  =====================================================================
multas                     alta: no cap ("sin tope/límite"), a daily penalty with no cap, or a
                           rate of 20 % or more. media: any other quantified penalty.
renovacion_automatica      alta: automatic/tacit renewal with no notice to prevent it in the
                           clause. media: the clause gives a way to give notice.
garantias                  alta: the guarantee can be cashed on demand ("a primer requerimiento",
                           "a la vista", "sin expresión de causa"...). media: otherwise.
termino_anticipado         alta: one party may end the contract at any time, without cause or
                           without compensation. media: termination tied to listed causes.
exclusividad               alta: exclusivity or non-compete with no time limit (or "indefinida").
                           media: limited in time.
modificacion_unilateral    alta: one party may change terms with no notice. media: with notice.
preaviso                   alta: notice of 180 days or more. media: 60 to 179 days.
                           baja: under 60 days (recorded so the date is not missed). The term
                           is the duration written next to the notice word, not the longest
                           one in the clause (renewal ``notice_days`` uses the same rule).
limitacion_responsabilidad alta: total exclusion of liability. media: liability capped.
jurisdiccion_arbitraje     alta: waiver of appeals. media: arbitration. baja: ordinary courts.
cesion                     media: one party may assign freely (no consent). baja: assignment
                           forbidden or subject to consent.
confidencialidad           media: confidentiality with no term, an indefinite term or more than
                           five years. baja: a term of five years or less.
contradicciones            alta: different dates/figures for the same statement. media: the same
                           statement affirmed and negated.
=========================  =====================================================================

This is orientative help, never legal advice: every response carries ``DISCLAIMER``.
"""

from __future__ import annotations

import bisect
import csv
import io
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from app.api_support import neutralize_formula, strip_xml_illegal
from app.rag.conflicts import _score as conflict_score  # same detector compare_documents uses
from app.rag.text import CORPORATE_SUFFIXES, is_abbreviation

DISCLAIMER = "Análisis orientativo; no reemplaza revisión legal"
METHOD = "reglas deterministas en español v1 (sin modelo de lenguaje)"

SEVERITIES = ("baja", "media", "alta")
SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES, start=1)}

# Bounds on work per request (a document is untrusted input).
MAX_PAGES = 500
MAX_PAGE_CHARS = 60_000
MAX_FINDINGS = 300
MAX_QUOTE_CHARS = 600
MAX_CONTRADICTION_CLAUSES = 400
MAX_CONTRADICTION_PAIRS = 80_000
MAX_CONTRADICTIONS = 50


class CriteriaError(ValueError):
    """An unknown category or severity in the request; ``code`` is the stable API error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Criteria:
    categories: tuple[str, ...]
    min_severity: str


# --- text folding and clause segmentation ---------------------------------------------------------


@lru_cache(maxsize=8192)
def _fold_char(ch: str) -> str:
    base = "".join(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c))
    if len(base) != 1:
        base = ch
    low = base.lower()
    return low if len(low) == 1 else base


def fold(text: str) -> str:
    """Lower case without accents, one output character per input character (offsets are kept)."""
    return "".join(_fold_char(ch) for ch in text)


_HEADING_START = re.compile(
    r"(?:cl[aá]usula\b|CL[AÁ]USULA\b|[A-ZÁÉÍÓÚÑ]{4,}[\s.:,\-]|\d{1,2}[.)]\s|[a-zA-Z]\)\s|[•·\-–]\s)"
)


def _no_break_period(text: str, start: int, i: int, first_nonspace: int = -1) -> bool:
    """True when the period at ``i`` belongs to an abbreviation, an initial or a list number.

    ``first_nonspace`` is the index of the clause's first non-blank character before ``i`` (-1 if none),
    kept by :func:`clauses` so this check never rescans the clause from ``start``."""
    j = i
    while j > start and (text[j - 1].isalnum() or text[j - 1] == "."):
        j -= 1
    word = text[j:i]
    bare = word.rstrip(".")
    if not bare:
        return False
    if is_abbreviation(word) or word.lower() in CORPORATE_SUFFIXES:
        return True
    if len(bare.replace(".", "")) == 1 and bare[-1].isalpha():
        return True  # an initial, or the "A" of "S.A."
    return bare.isdigit() and len(bare) <= 2 and not (start <= first_nonspace < j)


def clauses(text: str) -> list[tuple[int, int]]:
    """Character spans ``[start, end)`` of the clauses of ``text``.

    One forward scan in linear time: the first and last non-blank characters of the current clause are
    carried along instead of being searched for again at each line break or period."""
    spans: list[tuple[int, int]] = []
    n = len(text)

    def add(a: int, b: int) -> None:
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if b > a:
            spans.append((a, b))

    start = 0
    first_nonspace = -1  # first non-blank character of the current clause, -1 while there is none
    last_nonspace = -1  # last non-blank character seen in the current clause
    i = 0
    while i < n:
        c = text[i]
        if c in ".!?" and i + 1 < n and text[i + 1].isspace():
            if c != "." or not _no_break_period(text, start, i, first_nonspace):
                j = i + 1
                while j < n and text[j].isspace():
                    j += 1
                if j >= n or not text[j].islower():
                    add(start, i + 1)
                    start = i = j
                    first_nonspace = last_nonspace = -1
                    continue
        elif c == "\n":
            j = i + 1
            while j < n and text[j] in " \t\r":
                j += 1
            blank = j < n and text[j] == "\n"
            prev = text[last_nonspace] if last_nonspace >= start else ""
            if blank or prev in ".:!?" or (j < n and _HEADING_START.match(text, j)):
                add(start, i)
                start = i = j
                first_nonspace = last_nonspace = -1
                continue
        if not c.isspace():
            last_nonspace = i
            if first_nonspace < start:
                first_nonspace = i
        i += 1
    add(start, n)
    return spans


# --- durations and figures ------------------------------------------------------------------------

_NUMBER_WORDS = {
    "trescientos sesenta y cinco": 365, "ciento ochenta": 180, "ciento veinte": 120,
    "cuarenta y cinco": 45, "noventa": 90, "sesenta": 60, "cuarenta": 40, "treinta": 30,
    "veinte": 20, "quince": 15, "doce": 12, "diez": 10, "nueve": 9, "ocho": 8, "siete": 7,
    "seis": 6, "cinco": 5, "cuatro": 4, "tres": 3, "dos": 2, "uno": 1, "una": 1, "un": 1,
}
_UNIT_DAYS = {"dia": 1, "semana": 7, "mes": 30, "ano": 365}
_DURATION = re.compile(
    r"(?:\b(\d{1,4})|\b(" + "|".join(_NUMBER_WORDS) + r"))"
    r"\s*(?:\(\s*[0-9a-z ]{1,30}\s*\)\s*)?"
    r"(dias?|semanas?|mes(?:es)?|anos?)\b"
)
_PERCENT = re.compile(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*(?:%|por\s*ciento)")


def _duration_spans(folded: str) -> list[tuple[int, int, int]]:
    """Every duration written in ``folded`` as ``(start, end, days)``, in text order."""
    out: list[tuple[int, int, int]] = []
    for m in _DURATION.finditer(folded):
        amount = int(m.group(1)) if m.group(1) else _NUMBER_WORDS[m.group(2)]
        unit = m.group(3)
        key = "mes" if unit.startswith("mes") else unit.rstrip("s")
        out.append((m.start(), m.end(), amount * _UNIT_DAYS[key]))
    return out


def durations_days(folded: str) -> list[int]:
    """Every duration written in ``folded`` ("treinta (30) días", "2 años"), in days."""
    return [days for _, _, days in _duration_spans(folded)]


def nearest_duration_days(folded: str, anchor: re.Pattern[str]) -> int | None:
    """The duration written closest to a word of ``anchor`` ("aviso", "renovación"...), in days.

    A clause often states several terms ("vigencia de dos años ... con aviso previo de 30 días"):
    the one that belongs to the notice is the one next to the notice word, not the longest. Distance
    is the gap in characters between the two spans; on a tie the duration written after the word
    wins ("aviso de 30 días"), then the earlier one. ``None`` when the clause has no duration or no
    anchor word. Linear-logarithmic in the clause length (a bisect per duration)."""
    spans = _duration_spans(folded)
    anchors = [(m.start(), m.end()) for m in anchor.finditer(folded)]
    if not spans or not anchors:
        return None
    starts = [a for a, _ in anchors]
    best: tuple[int, int, int] | None = None
    best_days = 0
    for d_start, d_end, days in spans:
        k = bisect.bisect_right(starts, d_start)
        for a_start, a_end in anchors[max(k - 1, 0):k + 1]:
            if d_start >= a_end:
                key = (d_start - a_end, 0, d_start)  # after the word
            elif d_end <= a_start:
                key = (a_start - d_end, 1, d_start)  # before the word
            else:
                key = (0, 0, d_start)  # the spans touch
            if best is None or key < best:
                best, best_days = key, days
    return best_days


def _percentages(folded: str) -> list[float]:
    return [float(m.group(1).replace(",", ".")) for m in _PERCENT.finditer(folded)]


def _has(pattern: re.Pattern[str], folded: str) -> bool:
    return pattern.search(folded) is not None


# --- rules ----------------------------------------------------------------------------------------


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


Assessment = tuple[str, str, dict[str, Any]]  # severity, reason, details
Assess = Callable[[str], Assessment | None]


@dataclass(frozen=True)
class Rule:
    category: str
    label: str
    triggers: tuple[re.Pattern[str], ...]
    assess: Assess
    explanation: str
    recommendation: str
    requires: re.Pattern[str] | None = None
    excludes: tuple[re.Pattern[str], ...] = field(default_factory=tuple)


_NOTICE = _rx(r"\b(aviso|preaviso|anticipacion|antelacion|notifica\w*|comunica\w*|desahucio)\b")
_NO_CAP = _rx(r"\bsin\s+(tope|limite|maximo)\b")
_CAP = _rx(r"\b(tope|maximo|limite|no\s+podra\s+exceder|no\s+excedera|no\s+superara|hasta\s+un)\b")
# "diario/diaria" is a daily rate, but "Diario Oficial" is the official gazette, not a unit of time.
_DAILY = _rx(r"\b(por\s+cada\s+dia|diari[oa]s?(?!\s+oficial(?:es)?\b)|por\s+dia\s+de\s+atraso|por\s+dia)\b")


def _assess_penalty(folded: str) -> Assessment:
    pct = _percentages(folded)
    if _has(_NO_CAP, folded):
        return "alta", "Multa expresamente sin tope", {}
    if _has(_DAILY, folded) and not _has(_CAP, folded):
        return "alta", "Multa que se acumula por día sin tope máximo", {}
    if pct and max(pct) >= 20:
        return "alta", f"Multa de {max(pct):g} % o más", {"max_percent": max(pct)}
    return "media", "Multa o penalidad cuantificada en el contrato", (
        {"max_percent": max(pct)} if pct else {}
    )


def _assess_renewal(folded: str) -> Assessment:
    if not _has(_NOTICE, folded):
        return "alta", "Renovación automática sin plazo de aviso para evitarla", {}
    # The renewal period ("por períodos de un año") is not the notice term: take the duration next
    # to the notice word, not the longest one in the clause.
    notice = nearest_duration_days(folded, _NOTICE)
    details: dict[str, Any] = {"notice_days": notice} if notice is not None else {}
    return "media", "Renovación automática con aviso para evitarla", details


_ON_DEMAND = _rx(
    r"\b(a\s+primer\s+requerimiento|a\s+la\s+vista|sin\s+expresion\s+de\s+causa"
    r"|sin\s+necesidad\s+de\s+(acreditar|justificar|juicio|declaracion)"
    r"|a\s+su\s+(solo|sola)\s+(arbitrio|discrecion|requerimiento)|unilateralmente)"
)


def _assess_guarantee(folded: str) -> Assessment:
    if _has(_ON_DEMAND, folded):
        return "alta", "Garantía cobrable a simple requerimiento, sin acreditar incumplimiento", {}
    return "media", "Garantía o caución exigida por el contrato", {}


_AT_WILL = _rx(
    r"\b(en\s+cualquier\s+momento|sin\s+expresion\s+de\s+causa|sin\s+causa|sin\s+justa\s+causa"
    r"|a\s+su\s+(sola|solo)\s+(discrecion|arbitrio|criterio)|unilateralmente"
    r"|sin\s+(derecho\s+a\s+)?(indemnizacion|compensacion|pago)\w*)"
)


def _assess_termination(folded: str) -> Assessment:
    if _has(_AT_WILL, folded):
        return "alta", "Término anticipado a voluntad de una parte o sin indemnización", {}
    return "media", "Causales de término anticipado definidas en el contrato", {}


_INDEFINITE = _rx(
    r"\b(indefinid\w*|perpetu\w*|de\s+por\s+vida|sin\s+limite\s+de\s+tiempo|en\s+todo\s+tiempo"
    r"|sin\s+plazo)\b"
)
_BOUNDED = _rx(r"\b(durante\s+(la\s+)?vigencia|mientras\s+(este|dure|se\s+encuentre)|plazo\s+de)\b")


def _assess_exclusivity(folded: str) -> Assessment:
    days = durations_days(folded)
    if _has(_INDEFINITE, folded) or not (days or _has(_BOUNDED, folded)):
        return "alta", "Exclusividad o no competencia sin límite de tiempo", {}
    details: dict[str, Any] = {"duration_days": max(days)} if days else {}
    return "media", "Exclusividad o no competencia limitada en el tiempo", details


def _assess_unilateral(folded: str) -> Assessment:
    if not _has(_NOTICE, folded):
        return "alta", "Una parte puede cambiar condiciones sin aviso previo", {}
    return "media", "Una parte puede cambiar condiciones, con aviso previo", {}


def _assess_notice(folded: str) -> Assessment | None:
    # The notice term is the duration next to the notice word: "vigencia de dos años ... con aviso
    # previo de 30 días" is a 30-day notice, not a 730-day one.
    notice = nearest_duration_days(folded, _NOTICE)
    if notice is None:
        return None  # a notice with no stated term is not a notice period
    details = {"notice_days": notice}
    if notice >= 180:
        return "alta", f"Preaviso de {notice} días o más", details
    if notice >= 60:
        return "media", f"Preaviso extenso ({notice} días)", details
    return "baja", f"Plazo de preaviso de {notice} días", details


_TOTAL_EXCLUSION = _rx(
    r"\b((exclu\w*|exonera\w*|exime\w*|libera\w*)\b[^.;]{0,40}\b(toda|cualquier|ninguna)"
    r"|en\s+ningun\s+caso|no\s+sera\s+responsable|no\s+seran\s+responsables"
    r"|no\s+respondera\w*|no\s+asume\s+(ninguna|responsabilidad))"
)
_LIABILITY_CAP = _rx(
    r"\b(limitad\w*|no\s+excedera|no\s+podra\s+exceder|tope|maximo|hasta\s+(el|un|una)\s+(monto|"
    r"valor|total|maximo|suma))\b"
)


def _assess_liability(folded: str) -> Assessment:
    if _has(_TOTAL_EXCLUSION, folded) and not _has(_LIABILITY_CAP, folded):
        return "alta", "Exclusión total de responsabilidad de una parte", {}
    return "media", "Responsabilidad limitada o con tope", {}


_APPEAL_WAIVER = _rx(
    r"\b(renuncia\w*\b[^.;]{0,60}\brecursos?|no\s+procedera\s+recurso|sin\s+ulterior\s+recurso"
    r"|no\s+procede\w*\s+recurso\s+alguno|inapelable)"
)
_ARBITRATION = _rx(r"\barbitr\w*")


def _assess_jurisdiction(folded: str) -> Assessment:
    if _has(_APPEAL_WAIVER, folded):
        return "alta", "Renuncia a recursos contra la decisión", {}
    if _has(_ARBITRATION, folded):
        return "media", "Conflictos se resuelven por arbitraje", {}
    return "baja", "Fija tribunales o jurisdicción competente", {}


_FREE_ASSIGNMENT = _rx(
    r"\bpodra\w*\s+(libremente\s+)?(ceder|transferir|traspasar)\b[^.;]{0,120}"
    r"\b(sin\s+(necesidad\s+de\s+)?(el\s+|su\s+)?(previo\s+)?(consentimiento|autorizacion|acuerdo"
    r"|aviso)|libremente|a\s+cualquier\s+tercero|empresas?\s+relacionad\w*|filial\w*)"
)
_ASSIGNMENT_FORBIDDEN = _rx(r"\b(no\s+podra\w*|prohibid\w*|queda\s+prohibid\w*)\b")


def _assess_assignment(folded: str) -> Assessment:
    if _has(_FREE_ASSIGNMENT, folded) and not _has(_ASSIGNMENT_FORBIDDEN, folded):
        return "media", "Una parte puede ceder el contrato sin consentimiento de la otra", {}
    return "baja", "Cesión prohibida o sujeta a consentimiento", {}


def _assess_confidentiality(folded: str) -> Assessment:
    days = durations_days(folded)
    if _has(_INDEFINITE, folded):
        return "media", "Confidencialidad por tiempo indefinido", {}
    if not days:
        return "media", "Confidencialidad sin plazo definido", {}
    longest = max(days)
    details = {"duration_days": longest}
    if longest > 5 * 365:
        return "media", "Confidencialidad por más de cinco años", details
    return "baja", "Confidencialidad con plazo definido", details


RULES: tuple[Rule, ...] = (
    Rule(
        "multas", "Multas y penalidades",
        (_rx(r"\b(multas?|penalidad(es)?|penalizacion(es)?|clausula\s+penal|pena\s+convencional)\b"),),
        _assess_penalty,
        "Establece un pago o descuento por incumplimiento o atraso que puede acumularse.",
        "Verificar monto, forma de cálculo y que exista un tope razonable.",
        requires=_rx(r"(\d|%|\buf\b|\butm\b|pesos|monto|valor|pagar|aplicar|cobrar|descontar"
                     r"|equivalente)"),
    ),
    Rule(
        "renovacion_automatica", "Renovación automática o tácita",
        (
            _rx(r"\b(renov|prorrog)\w*\b[^.;]{0,60}?\b(automatica|tacita)"),
            _rx(r"\b(automatica|tacita)\w*\b[^.;]{0,60}?\b(renov|prorrog)\w*"),
        ),
        _assess_renewal,
        "El contrato puede seguir vigente sin una decisión expresa de las partes.",
        "Anotar la fecha límite para dar aviso de no renovación y definir quién la controla.",
        excludes=(
            _rx(r"\bno\s+se\s+(renovara|prorrogara|renueva|prorroga)\b"),
            _rx(r"\bsin\s+(renovacion|prorroga)\s+(automatica|tacita)"),
            _rx(r"\bno\s+(habra|operara|existira|aplicara|procedera)\s+(renovacion|prorroga)"),
        ),
    ),
    Rule(
        "garantias", "Garantías y boletas de garantía",
        (_rx(r"\b(boletas?\s+de\s+garantia|polizas?\s+de\s+garantia|garantias?|vale\s+vista"
             r"|caucion(es)?)\b"),),
        _assess_guarantee,
        "Exige una garantía que la contraparte podría cobrar.",
        "Revisar monto, vigencia, condiciones de cobro y plazo de devolución.",
        requires=_rx(r"\b(boleta|poliza|vale\s+vista|deposito|fiel\s+cumplimiento|seriedad|cobr\w*"
                     r"|ejecut\w*|hacer\s+efectiva|constitu\w*|entregar\w*|otorgar\w*|caucion\w*)\b"),
        excludes=(_rx(r"\bgarantia\s+legal\b"),),
    ),
    Rule(
        "termino_anticipado", "Causales de término anticipado",
        (_rx(r"\b(termino\s+anticipado|terminar\w*\s+anticipadamente|poner\s+termino"
             r"|dar\s+por\s+terminado|resolver\s+el\s+contrato"
             r"|terminar\s+(el|este|el\s+presente)\s+contrato|resolucion\s+(anticipada|del\s+contrato)"
             r"|rescind\w*|rescision|terminacion\s+anticipada)\b"),),
        _assess_termination,
        "Define cuándo una parte puede terminar el contrato antes de su plazo.",
        "Confirmar que las causales sean recíprocas y que haya plazo para corregir el incumplimiento.",
    ),
    Rule(
        "exclusividad", "Exclusividad",
        (_rx(r"\b(exclusividad|en\s+forma\s+exclusiva|de\s+manera\s+exclusiva|con\s+caracter\s+exclusivo"
             r"|proveedor\s+exclusivo|no\s+competencia|no\s+competir)\b"),),
        _assess_exclusivity,
        "Impide contratar con terceros o competir durante un tiempo.",
        "Limitar la exclusividad en alcance, territorio y duración.",
        excludes=(
            _rx(r"\b(sin|no\s+habra|no\s+existira|no\s+implica|no\s+otorga|no\s+confiere)\s+"
                r"(ninguna\s+)?(exclusividad|caracter\s+exclusivo)"),
            _rx(r"\bno\s+(es|sera)\s+exclusiv"),
        ),
    ),
    Rule(
        "modificacion_unilateral", "Modificación unilateral",
        (
            _rx(r"\b(modific|cambi|alter|ajust|actualiz)\w*\b[^.;]{0,80}?\b(unilateral\w*"
                r"|a\s+su\s+(sola|solo)\s+(discrecion|arbitrio|criterio))"),
            _rx(r"\bunilateralmente\b[^.;]{0,80}?\b(modific|cambi|alter|ajust)\w*"),
            _rx(r"\bse\s+reserva\w*\s+el\s+derecho\s+(a|de)\s+(modificar|cambiar|alterar|ajustar"
                r"|actualizar)"),
        ),
        _assess_unilateral,
        "Una parte puede cambiar precio, condiciones o servicios sin acuerdo de la otra.",
        "Exigir aviso previo por escrito y derecho a terminar sin costo si no se acepta el cambio.",
        excludes=(
            _rx(r"\b(no\s+podra\w*|ninguna\s+de\s+las\s+partes\s+podra)\s+(ser\s+)?(modific|cambi"
                r"|alter)\w*"),
            _rx(r"\bsolo\s+podra\w*\s+(ser\s+)?modific\w*\s+(de\s+comun\s+acuerdo|por\s+escrito)"),
        ),
    ),
    Rule(
        "preaviso", "Plazos de preaviso",
        (_rx(r"\b(preaviso|aviso\s+previo|previo\s+aviso|aviso\s+escrito|aviso\s+por\s+escrito"
             r"|de\s+anticipacion|con\s+(una\s+)?anticipacion|de\s+antelacion|con\s+antelacion)\b"),),
        _assess_notice,
        "Fija con cuánta anticipación hay que avisar para terminar, no renovar o cambiar algo.",
        "Registrar el plazo en el calendario de vencimientos y confirmar que sea recíproco.",
    ),
    Rule(
        "limitacion_responsabilidad", "Limitación o exclusión de responsabilidad",
        (
            _rx(r"\b(limita\w*|exclu\w*|exonera\w*|exime\w*|libera\w*)\b[^.;]{0,60}?\bresponsabilidad"),
            _rx(r"\b(no\s+sera|no\s+seran|en\s+ningun\s+caso\s+sera|en\s+ningun\s+caso\s+seran)\s+"
                r"responsables?\b"),
            _rx(r"\bno\s+respondera\w*\b"),
            _rx(r"\ben\s+ningun\s+caso\b[^.;]{0,60}?\bresponsab\w*"),
            _rx(r"\bresponsabilidad\b[^.;]{0,60}?\b(limitada|no\s+excedera|no\s+podra\s+exceder|tope)"),
        ),
        _assess_liability,
        "Reduce o elimina lo que una parte debe responder si causa un daño.",
        "Verificar que el tope cubra los daños probables y que no excluya dolo ni culpa grave.",
    ),
    Rule(
        "jurisdiccion_arbitraje", "Jurisdicción y arbitraje",
        (
            _rx(r"\b(arbitro|arbitraje|arbitrador|arbitral)\w*"),
            _rx(r"\b(se\s+someten?|sometera\w*|prorrogan?\s+competencia|fijan?\s+(su\s+)?domicilio)\b"
                r"[^.;]{0,120}?\b(tribunal\w*|juzgado\w*|jurisdiccion|arbitr\w*)"),
            _rx(r"\bjurisdiccion\s+de\s+los\s+tribunales\b"),
        ),
        _assess_jurisdiction,
        "Determina dónde y cómo se resolverán los conflictos, lo que afecta costos y recursos.",
        "Confirmar el foro o la institución arbitral, sus costos y si se conservan los recursos.",
    ),
    Rule(
        "cesion", "Cesión del contrato",
        (
            _rx(r"\b(ceder|cesion|transferir|traspasar)\w*\b[^.;]{0,80}?\b(contrato|derechos"
                r"|obligaciones|posicion\s+contractual)\b"),
            _rx(r"\b(contrato|derechos|obligaciones)\b[^.;]{0,40}?\b(ceder|cesion|transferi\w*"
                r"|traspas\w*)"),
        ),
        _assess_assignment,
        "Define si el contrato puede pasar a otra empresa sin acuerdo de la contraparte.",
        "Exigir consentimiento previo por escrito para cualquier cesión.",
    ),
    Rule(
        "confidencialidad", "Confidencialidad con plazo",
        (_rx(r"\b(confidencial\w*|reserva\s+de\s+la\s+informacion|deber\s+de\s+reserva"
             r"|no\s+divulga\w*|secreto\s+comercial)\b"),),
        _assess_confidentiality,
        "Obliga a guardar reserva sobre información, a veces más allá del término del contrato.",
        "Definir qué información es confidencial, por cuánto tiempo y sus excepciones.",
        requires=_rx(r"\b(oblig\w*|deber\w*|mantener|mantendra\w*|guardar\w*|divulg\w*|revel\w*"
                     r"|comprometen?)\b"),
    ),
)
RULES_BY_CATEGORY = {rule.category: rule for rule in RULES}

CONTRADICTIONS = "contradicciones"
_CONTRADICTION_LABEL = "Contradicciones internas"
CATEGORY_LABELS: dict[str, str] = {
    **{rule.category: rule.label for rule in RULES},
    CONTRADICTIONS: _CONTRADICTION_LABEL,
}
CATEGORIES: tuple[str, ...] = tuple(CATEGORY_LABELS)


def catalog() -> dict[str, Any]:
    """The categories and severities a client may ask for, with their labels and the disclaimer."""
    return {
        "categories": [{"id": key, "label": label} for key, label in CATEGORY_LABELS.items()],
        "severities": list(reversed(SEVERITIES)),
        "disclaimer": DISCLAIMER,
    }


def parse_criteria(categories: str | Sequence[str] | None, min_severity: str | None) -> Criteria:
    """Validate the request criteria. Unknown values raise ``CriteriaError`` with a stable code."""
    if categories is None:
        wanted: list[str] = []
    elif isinstance(categories, str):
        wanted = [c.strip() for c in categories.split(",")]
    else:
        wanted = [str(c).strip() for c in categories]
    wanted = [c for c in wanted if c]
    if any(c not in CATEGORY_LABELS for c in wanted):
        raise CriteriaError("RISK_CATEGORY_UNKNOWN")
    selected = tuple(c for c in CATEGORIES if c in wanted) if wanted else CATEGORIES
    severity = (min_severity or "baja").strip().lower()
    if severity not in SEVERITY_RANK:
        raise CriteriaError("RISK_SEVERITY_UNKNOWN")
    return Criteria(selected, severity)


# --- detection ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Clause:
    page: int  # 1-based
    start: int
    end: int
    text: str  # original, literal
    folded: str


def _quote(page_text: str, clause: Clause, m_start: int, m_end: int) -> tuple[int, int]:
    """Span of the literal quote: the whole clause, or a window around the match if it is long."""
    if clause.end - clause.start <= MAX_QUOTE_CHARS:
        return clause.start, clause.end
    half = (MAX_QUOTE_CHARS - (m_end - m_start)) // 2
    a = max(clause.start, m_start - max(half, 0))
    b = min(clause.end, a + MAX_QUOTE_CHARS)
    a = max(clause.start, min(a, b - MAX_QUOTE_CHARS))
    while a < b and page_text[a].isspace():
        a += 1
    while b > a and page_text[b - 1].isspace():
        b -= 1
    return a, b


def _match_rule(rule: Rule, clause: Clause) -> tuple[int, int] | None:
    folded = clause.folded
    if rule.requires is not None and not _has(rule.requires, folded):
        return None
    if any(_has(ex, folded) for ex in rule.excludes):
        return None
    for trigger in rule.triggers:
        m = trigger.search(folded)
        if m:
            return m.start(), m.end()
    return None


def _clauses(pages: Sequence[str]) -> Iterable[tuple[str, Clause]]:
    for page_number, raw in enumerate(pages[:MAX_PAGES], start=1):
        text = (raw or "")[:MAX_PAGE_CHARS]
        for start, end in clauses(text):
            literal = text[start:end]
            if len(literal) < 12:
                continue  # a bare heading ("MULTAS") is not a clause
            yield text, Clause(page_number, start, end, literal, fold(literal))


def _finding(
    rule: Rule, page_text: str, clause: Clause, span: tuple[int, int], assessment: Assessment
) -> dict[str, Any]:
    severity, reason, details = assessment
    m_start, m_end = clause.start + span[0], clause.start + span[1]
    q_start, q_end = _quote(page_text, clause, m_start, m_end)
    quote = page_text[q_start:q_end]
    return {
        "id": f"{rule.category}:{clause.page}:{q_start}",
        "category": rule.category,
        "category_label": rule.label,
        "severity": severity,
        "severity_reason": reason,
        "page": clause.page,
        "position": {"start": q_start, "end": q_end},
        "clause": quote,
        "match": {"start": m_start, "end": m_end, "text": page_text[m_start:m_end]},
        "explanation": rule.explanation,
        "recommendation": rule.recommendation,
        "details": details,
        "evidence": [{"page": clause.page, "start": q_start, "end": q_end, "text": quote}],
    }


_TOKEN = re.compile(r"[a-z]{3,}")


def _contradictions(all_clauses: Sequence[tuple[str, Clause]]) -> list[dict[str, Any]]:
    candidates: list[tuple[str, Clause, frozenset[str]]] = []
    for page_text, clause in all_clauses:
        if not 20 <= len(clause.text) <= MAX_QUOTE_CHARS:
            continue
        candidates.append((page_text, clause, frozenset(_TOKEN.findall(clause.folded))))
        if len(candidates) >= MAX_CONTRADICTION_CLAUSES:
            break
    found: list[dict[str, Any]] = []
    budget = MAX_CONTRADICTION_PAIRS
    for i, (text_a, a, words_a) in enumerate(candidates):
        for text_b, b, words_b in candidates[i + 1:]:
            budget -= 1
            if budget < 0 or len(found) >= MAX_CONTRADICTIONS:
                return found
            if not words_a or not words_b or a.folded == b.folded:
                continue
            if len(words_a & words_b) / len(words_a | words_b) < 0.5:
                continue  # cheap pre-filter; the detector itself asks for 0.75 or more
            result = conflict_score(a.text, b.text)
            if result is None:
                continue
            kind, overlap = result
            severity = "alta" if kind == "value_mismatch" else "media"
            reason = (
                "Dos cláusulas dan fechas o cifras distintas para lo mismo"
                if kind == "value_mismatch"
                else "La misma afirmación aparece afirmada y negada"
            )
            found.append({
                "id": f"{CONTRADICTIONS}:{a.page}:{a.start}:{b.page}:{b.start}",
                "category": CONTRADICTIONS,
                "category_label": _CONTRADICTION_LABEL,
                "severity": severity,
                "severity_reason": reason,
                "page": a.page,
                "position": {"start": a.start, "end": a.end},
                "clause": a.text,
                "match": {"start": a.start, "end": a.end, "text": a.text},
                "explanation": "El documento se contradice: no queda claro cuál de las dos cláusulas rige.",
                "recommendation": "Aclarar cuál valor es el correcto y corregir la cláusula que no corresponde.",
                "details": {"kind": kind, "overlap": round(overlap, 4),
                            "method": "fechas, cifras y negación (no semántico)"},
                "evidence": [
                    {"page": a.page, "start": a.start, "end": a.end, "text": text_a[a.start:a.end]},
                    {"page": b.page, "start": b.start, "end": b.end, "text": text_b[b.start:b.end]},
                ],
            })
    return found


def analyze(
    pages: Sequence[str],
    *,
    categories: Sequence[str] | None = None,
    min_severity: str = "baja",
) -> dict[str, Any]:
    """Findings for ``pages`` (page texts in order). ``categories``/``min_severity`` must be valid
    (see ``parse_criteria``); by default every category at every severity."""
    selected = tuple(categories) if categories else CATEGORIES
    threshold = SEVERITY_RANK[min_severity]
    all_clauses = list(_clauses(pages))
    findings: list[dict[str, Any]] = []
    for page_text, clause in all_clauses:
        for rule in RULES:
            if rule.category not in selected:
                continue
            span = _match_rule(rule, clause)
            if span is None:
                continue
            assessment = rule.assess(clause.folded)
            if assessment is None:
                continue
            findings.append(_finding(rule, page_text, clause, span, assessment))
    if CONTRADICTIONS in selected:
        findings.extend(_contradictions(all_clauses))
    findings = [f for f in findings if SEVERITY_RANK[f["severity"]] >= threshold]
    findings.sort(key=lambda f: (-SEVERITY_RANK[f["severity"]], f["page"], f["position"]["start"],
                                 CATEGORIES.index(f["category"])))
    truncated = len(findings) > MAX_FINDINGS
    findings = findings[:MAX_FINDINGS]
    by_severity = {s: 0 for s in reversed(SEVERITIES)}
    by_category = {c: 0 for c in selected}
    for f in findings:
        by_severity[f["severity"]] += 1
        by_category[f["category"]] += 1
    return {
        "disclaimer": DISCLAIMER,
        "method": METHOD,
        "criteria": {"categories": list(selected), "min_severity": min_severity},
        "summary": {
            "total": len(findings),
            "by_severity": by_severity,
            "by_category": by_category,
            "pages_analyzed": min(len(pages), MAX_PAGES),
            "truncated": truncated,
        },
        "findings": findings,
    }


# --- export ---------------------------------------------------------------------------------------

EXPORT_COLUMNS = [
    "severidad", "categoria", "pagina", "inicio", "fin", "clausula", "motivo_severidad",
    "explicacion", "recomendacion",
]


def _rows(report: dict[str, Any]) -> list[list[object]]:
    rows: list[list[object]] = []
    for f in report["findings"]:
        clause = f["clause"]
        if len(f.get("evidence", [])) > 1:
            other = f["evidence"][1]
            clause = f"{clause} || p.{other['page']}: {other['text']}"
        rows.append([
            neutralize_formula(f["severity"]),
            neutralize_formula(f["category_label"]),
            f["page"],
            f["position"]["start"],
            f["position"]["end"],
            neutralize_formula(clause),
            neutralize_formula(f["severity_reason"]),
            neutralize_formula(f["explanation"]),
            neutralize_formula(f["recommendation"]),
        ])
    return rows


def export_report(report: dict[str, Any], fmt: str) -> tuple[bytes, str, str]:
    """Serialize a report to json, csv or xlsx. Every text cell is formula-neutralized."""
    if fmt == "json":
        return (json.dumps(report, ensure_ascii=False, default=str).encode("utf-8"),
                "application/json", "riesgos-contractuales.json")
    rows = _rows(report)
    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(EXPORT_COLUMNS)
        writer.writerows(rows)
        writer.writerow([])
        writer.writerow(["aviso", DISCLAIMER])
        return out.getvalue().encode("utf-8"), "text/csv; charset=utf-8", "riesgos-contractuales.csv"

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Riesgos"
    ws.append(EXPORT_COLUMNS)
    for row in rows:
        # Characters XML cannot hold (controls, lone surrogates, U+FFFE/U+FFFF) are already gone from
        # the neutralized cells; strip again so no cell of the row is written without that check.
        ws.append([strip_xml_illegal(v) if isinstance(v, str) else v for v in row])
    notice = wb.create_sheet("Aviso")
    notice.append([DISCLAIMER])
    notice.append([f"Método: {METHOD}"])
    buf = io.BytesIO()
    wb.save(buf)
    return (
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "riesgos-contractuales.xlsx",
    )
