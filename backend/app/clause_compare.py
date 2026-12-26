"""Clause-level structural comparison of documents (DocuMind 2.0, module M1).

Splits each document into clauses or sections (numbered headings such as ``PRIMERO:``, ``1.``,
``Cláusula 3``, ``Artículo 5``; paragraphs or sentences when there are none), aligns them between two
documents by heading and by text similarity (difflib), and classifies every clause as ``igual``,
``modificada``, ``agregada`` or ``eliminada``. Aligned clauses are compared for the key values that
change a contract's meaning (amounts, percentages, dates, terms in days or months, RUT, obligation
words and negations), and every difference gets a severity with an explicit reason.

Alignment work is bounded (``ALIGN_WORK_BUDGET``, one budget per request): identical clauses pair for free,
every other pair passes two cheap upper bounds before ``SequenceMatcher.ratio()``, and when the budget runs
out the result says ``alignment.truncated`` instead of taking seconds per pair of documents.

Document text is untrusted data: it is only matched with fixed regular expressions and compared, never
interpreted. Every reported difference carries the page and the literal text of each side; nothing is
inferred without that evidence.

Severity criteria (``SEVERITY_RULES`` repeats them for the API and the exported reports):

* ``alta``: in an aligned clause, an amount, percentage, date, term (days/months/years) or RUT changes;
  an obligation word changes modality (``podrá`` → ``deberá``, ``deberá`` → ``no podrá``, ...); a negation
  is added or removed. An added or removed clause that contains any of those values or obligations.
* ``media``: an added or removed clause without key values; a substantive rewording of an aligned clause
  (6 or more words changed, or similarity under 0.80) without key-value changes.
* ``baja``: a minor rewording (fewer than 6 words changed), only punctuation or capitalization, or only the
  clause number (the clause was renumbered).
"""

import itertools
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any

from app import rut
from app.rag.text import split_sentences

SAME, MODIFIED, ADDED, REMOVED = "igual", "modificada", "agregada", "eliminada"
HIGH, MEDIUM, LOW = "alta", "media", "baja"
SEVERITIES = (HIGH, MEDIUM, LOW)
STATUSES = (SAME, MODIFIED, ADDED, REMOVED)

SEVERITY_RULES: dict[str, str] = {
    HIGH: (
        "Cambia un monto, porcentaje, fecha, plazo o RUT en una cláusula alineada; cambia la modalidad de una "
        "obligación (podrá/deberá/no podrá); se agrega o quita una negación; o se agrega o elimina una cláusula "
        "que contiene montos, plazos, fechas, RUT, porcentajes u obligaciones."
    ),
    MEDIUM: (
        "Se agrega o elimina una cláusula sin valores clave, o una cláusula alineada cambia su redacción de forma "
        "sustantiva (6 o más palabras, o similitud menor a 0,80) sin cambiar valores clave."
    ),
    LOW: "Cambio menor de redacción (menos de 6 palabras), solo de puntuación o mayúsculas, o solo de numeración.",
}

MAX_CLAUSES = 300  # per document; the rest is reported as truncated
# Work allowed for aligning clauses in one request (shared by every pair of documents of the request).
# Every pair visited costs PAIR_VISIT_COST; the shared-word set (intersected in C) costs
# min(distinct a, distinct b) * SET_PROBE_COST; the exact shared-token count over those words costs
# shared words * PREFILTER_UNIT_COST; a SequenceMatcher.ratio() between clauses of a and b tokens costs
# a*b + RATIO_TOKEN_COST * (a + b) + RATIO_CALL_COST. Clauses are cut to MAX_COMPARE_TOKENS tokens, so one
# ratio() is at most about 2.3 million units. Measured on this code, a unit is 20-35 ns whatever the text
# (few distinct words, many unrelated words, long or short clauses), so alignment stays under about 0.75 s
# per request; a 300-clause contract compared with an edited copy uses a small part of it. When the budget
# runs out, the pairs not yet scored are left unaligned and the result says so (``alignment.truncated``).
ALIGN_WORK_BUDGET = 20_000_000
PREFILTER_UNIT_COST = 12
SET_PROBE_COST = 2
PAIR_VISIT_COST = 40
RATIO_CALL_COST = 2_000
RATIO_TOKEN_COST = 32
MAX_TEXT_CHARS = 6000  # literal text returned per side of a clause
MAX_COMPARE_TOKENS = 1500  # tokens used for similarity and the word diff
MATCH_THRESHOLD = 0.55
SAME_KEY_BONUS = 0.3
SUBSTANTIVE_WORDS = 6
SUBSTANTIVE_SIMILARITY = 0.80
VALUE_KINDS_HIGH = frozenset({"monto", "porcentaje", "fecha", "plazo", "rut"})
KIND_LABELS = {
    "monto": "monto",
    "porcentaje": "porcentaje",
    "fecha": "fecha",
    "plazo": "plazo",
    "rut": "RUT",
    "obligacion": "obligación",
    "negacion": "negación",
}


# --------------------------------------------------------------------------- text helpers


def fold(text: str) -> str:
    """Lower-case, accent-free copy of ``text`` with exactly one character per input character.

    Callers pass NFC text; each precomposed letter maps to its base letter, so offsets in the folded
    copy are offsets in the original and the literal matched text can be sliced from it.
    """
    if text.isascii():
        return text.lower()  # one character per character for ASCII; the common case, done in C
    return "".join(map(_fold_char, text))


@lru_cache(maxsize=4096)
def _fold_char(ch: str) -> str:
    base = unicodedata.normalize("NFD", ch)[0]
    low = base.lower()
    return low if len(low) == 1 else base


def _collapse(text: str) -> str:
    return " ".join(text.split())


# --------------------------------------------------------------------------- headings

_ORD_UNIT = (
    r"primer[oa]?|segund[oa]|tercer[oa]?|cuart[oa]|quint[oa]|sext[oa]|s[eé]ptim[oa]|setim[oa]|octav[oa]|noven[oa]"
)
_ORD = (
    rf"(?:(?:decim[oa]|vigesim[oa])\s*(?:{_ORD_UNIT})|undecim[oa]|duodecim[oa]|decim[oa]|vigesim[oa]|{_ORD_UNIT})"
)
_UNITS = {
    "primer": 1, "primero": 1, "primera": 1, "segundo": 2, "segunda": 2, "tercer": 3, "tercero": 3,
    "tercera": 3, "cuarto": 4, "cuarta": 4, "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6,
    "septimo": 7, "septima": 7, "setimo": 7, "setima": 7, "octavo": 8, "octava": 8, "noveno": 9, "novena": 9,
}
_TENS = {"decimo": 10, "decima": 10, "vigesimo": 20, "vigesima": 20}
_ROMAN = re.compile(r"^[ivxlc]{1,7}$")
_LABELLED = re.compile(
    r"^\s*(?:clausula|articulo|art\.|seccion|capitulo|titulo|anexo|parrafo)\s+"
    rf"(?P<num>\d{{1,3}}(?:\.\d{{1,3}})*|{_ORD}|[ivxlc]{{1,7}})(?![\w])"
)
_ORDINAL = re.compile(rf"^\s*(?P<num>{_ORD})\s*(?:[:.\-–—)]|$)")
_NUMBERED = re.compile(r"^\s*(?P<num>\d{1,3}(?:\.\d{1,2})*)(?:[.)]\s+|[.)]?\s*[-–—]\s*)(?=\S)")
_NOT_A_TITLE = (
    r"(?!(?:uf|utm|usd|clp|eur|pesos|dolares|euros|dias?|meses|mes|anos?|horas?|semanas?|por\s*ciento)\b)"
)
_NUMBERED_MULTI = re.compile(rf"^\s*(?P<num>\d{{1,2}}(?:\.\d{{1,2}})+)\s+{_NOT_A_TITLE}(?=[^\W\d_])")
_ROMAN_HEAD = re.compile(r"^\s*(?P<num>[IVXLC]{1,7})(?:[.)]\s*|\s*[-–—]\s*)(?=[^\W\d_])")


def _roman_to_int(value: str) -> int | None:
    if not _ROMAN.match(value):
        return None
    numerals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
    total = 0
    for idx, ch in enumerate(value):
        current = numerals[ch]
        nxt = numerals[value[idx + 1]] if idx + 1 < len(value) else 0
        total += -current if current < nxt else current
    return total if total > 0 else None


def _ordinal_value(word: str) -> int | None:
    word = word.replace("é", "e")
    if word in ("undecimo", "undecima"):
        return 11
    if word in ("duodecimo", "duodecima"):
        return 12
    parts = word.split()
    if len(parts) == 1:
        for tens in _TENS:
            if parts[0].startswith(tens) and parts[0] != tens:
                parts = [tens, parts[0][len(tens):]]
                break
    if len(parts) == 2:
        return _TENS.get(parts[0], 0) + _UNITS.get(parts[1], 0) or None
    return _TENS.get(word) or _UNITS.get(word)


def _number_key(raw: str) -> str | None:
    raw = raw.strip().lower()
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3})*", raw):
        return ".".join(str(int(p)) for p in raw.split("."))
    roman = _roman_to_int(raw)
    if roman is not None:
        return str(roman)
    value = _ordinal_value(_collapse(raw))
    return str(value) if value else None


def heading_key(line: str) -> str | None:
    """The normalized clause number of a heading line (``"3"``, ``"1.2"``), or None if not a heading."""
    line = line[:200]  # a heading is at the start of the line; the clause text may follow on it
    if not line.strip():
        return None
    folded = fold(line)
    for pattern in (_LABELLED, _ORDINAL, _NUMBERED, _NUMBERED_MULTI):
        match = pattern.match(folded)
        if match:
            return _number_key(match.group("num"))
    match = _ROMAN_HEAD.match(line)  # roman numerals only when written in capitals
    if match:
        return _number_key(match.group("num"))
    return None


def _strip_marker(text: str) -> str:
    """Comparison body of a clause: its text without the leading number or label."""
    first, _, rest = text.partition("\n")
    folded = fold(first)
    for pattern in (_LABELLED, _ORDINAL, _NUMBERED, _NUMBERED_MULTI):
        match = pattern.match(folded)
        if match:
            first = first[match.end():].lstrip(" :.-–—)")
            break
    else:
        match = _ROMAN_HEAD.match(first)
        if match:
            first = first[match.end():].lstrip(" :.-–—)")
    return _collapse(f"{first}\n{rest}")


# --------------------------------------------------------------------------- segmentation


@dataclass
class Clause:
    index: int
    heading: str | None
    key: str | None
    page: int
    page_end: int
    text: str
    body: str = ""
    tokens: list[str] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    vocab: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        self.body = _strip_marker(self.text) if self.heading else _collapse(self.text)
        self.tokens = fold(self.body).split()[:MAX_COMPARE_TOKENS]
        self.counts = Counter(self.tokens)
        self.vocab = frozenset(self.counts)


@dataclass
class Segmentation:
    clauses: list[Clause]
    mode: str  # "encabezados" | "parrafos" | "oraciones" | "vacio"
    truncated: bool


def _lines(pages: Sequence[str]) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for page_no, text in enumerate(pages, start=1):
        for line in unicodedata.normalize("NFC", text or "").splitlines():
            out.append((page_no, line.rstrip()))
    return out


def _make(index: int, units: list[tuple[int, str]], heading: str | None, key: str | None) -> Clause | None:
    while units and not units[0][1].strip():
        units = units[1:]
    while units and not units[-1][1].strip():
        units = units[:-1]
    if not units:
        return None
    text = "\n".join(line for _, line in units).strip()
    return Clause(index, heading, key, units[0][0], units[-1][0], text)


def segment_clauses(pages: Sequence[str]) -> Segmentation:
    """Split a document's pages into clauses with page and literal text."""
    lines = _lines(pages)
    heads = [i for i, (_, line) in enumerate(lines) if heading_key(line) is not None]
    clauses: list[Clause] = []
    mode = "encabezados"
    if heads:
        preamble = _make(0, lines[: heads[0]], None, None)
        if preamble is not None:
            clauses.append(preamble)
        for pos, start in enumerate(heads):
            end = heads[pos + 1] if pos + 1 < len(heads) else len(lines)
            line = lines[start][1].strip()
            clause = _make(len(clauses), lines[start:end], line[:160], heading_key(line))
            if clause is not None:
                clauses.append(clause)
    else:
        blocks: list[list[tuple[int, str]]] = [[]]
        for page_no, line in lines:
            if not line.strip():
                if blocks[-1]:
                    blocks.append([])
                continue
            blocks[-1].append((page_no, line))  # a paragraph runs across pages until a blank line
        blocks = [b for b in blocks if b]
        pages_with_text = len({p for p, line in lines if line.strip()})
        mode = "parrafos"
        if len(blocks) <= max(1, pages_with_text):
            mode = "oraciones"
            sentence_units: list[list[tuple[int, str]]] = []
            for page_no, text in enumerate(pages, start=1):
                normalized = unicodedata.normalize("NFC", text or "")
                carry = ""  # a fragment without letters ("1.", "2)") joins the next sentence
                for sentence, _, _ in split_sentences(normalized):
                    piece = _collapse(f"{carry} {sentence}")
                    if not piece:
                        continue
                    if not re.search(r"[^\W\d_]", piece):
                        carry = piece
                        continue
                    carry = ""
                    sentence_units.append([(page_no, piece)])
                if carry:
                    sentence_units.append([(page_no, carry)])
            blocks = sentence_units
        for block in blocks:
            clause = _make(len(clauses), block, None, None)
            if clause is not None:
                clauses.append(clause)
    if not clauses:
        mode = "vacio"
    truncated = len(clauses) > MAX_CLAUSES
    return Segmentation(clauses[:MAX_CLAUSES], mode, truncated)


# --------------------------------------------------------------------------- alignment


@dataclass
class AlignBudget:
    """Work left for clause alignment in one request; see ``ALIGN_WORK_BUDGET``."""

    remaining: int = ALIGN_WORK_BUDGET
    ratio_calls: int = 0
    exhausted: bool = False

    def spend(self, units: int) -> bool:
        """Take ``units`` from the budget; False (and ``exhausted``) when they are not there."""
        if units > self.remaining:
            self.exhausted = True
            return False
        self.remaining -= units
        return True


def _multiset_overlap(a: Counter[str], b: Counter[str], shared: frozenset[str] | None = None) -> int:
    """Tokens two clauses share, counted with repetition (the numerator of ``quick_ratio``). ``shared``,
    when given, is the set of words both have, so only those are counted."""
    if shared is None:
        shared = frozenset(a) & frozenset(b)
    return sum(min(a[token], b[token]) for token in shared)


def _pair_order(n_old: int, n_new: int) -> Iterator[tuple[int, int]]:
    """Every ``(i, j)`` pair, nearest the diagonal first: clauses usually keep their order, so the pairs
    most likely to align are scored before the budget can run out. Generated lazily, no sort."""
    for distance in range(max(n_old, n_new)):
        for i in range(n_old):
            j = i + distance
            if j < n_new:
                yield i, j
            if distance and i - distance >= 0 and i - distance < n_new:
                yield i, i - distance


def align(
    old: Sequence[Clause], new: Sequence[Clause], budget: AlignBudget | None = None
) -> list[tuple[int, int, float]]:
    """Pairs ``(old_index, new_index, similarity)`` of aligned clauses (greedy, best score first).

    Identical bodies pair at no cost. Other pairs are scored in order: same clause number first, then
    nearest the diagonal. Before ``SequenceMatcher.ratio()`` three upper bounds are checked, cheapest first,
    each with the same-number bonus added: the length bound (``real_quick_ratio``), the shared-word bound
    (shared distinct words plus the fewer repeats of either clause, from sets built once per clause) and the
    shared-token bound (``quick_ratio``), so a pair that cannot reach ``MATCH_THRESHOLD`` is never scored.
    Scoring stops when ``budget`` runs out (``budget.exhausted``)."""
    budget = budget if budget is not None else AlignBudget()
    candidates: list[tuple[float, int, int, int, float]] = []
    exact_old: dict[str, list[int]] = {}
    for i, clause in enumerate(old):
        if clause.body:
            exact_old.setdefault(clause.body, []).append(i)
    exact: set[tuple[int, int]] = set()
    exact_new: dict[str, list[int]] = {}
    for j, b in enumerate(new):
        for i in exact_old.get(b.body, []) if b.body else []:
            same_key = old[i].key is not None and old[i].key == b.key
            candidates.append((3.0 + (SAME_KEY_BONUS if same_key else 0.0), -abs(i - j), i, j, 1.0))
            exact.add((i, j))
            exact_new.setdefault(b.body, []).append(j)
    # A body that appears once in each document is paired with its twin before any scored pair (an exact
    # pair scores 3 or more, a scored one at most 1 + SAME_KEY_BONUS), so neither clause needs scoring.
    settled_old = {ids[0] for body, ids in exact_old.items() if len(ids) == 1 and len(exact_new.get(body, ())) == 1}
    settled_new = {ids[0] for ids in exact_new.values() if len(ids) == 1 and len(exact_old[new[ids[0]].body]) == 1}

    old_by_key: dict[str, list[int]] = {}
    for i, clause in enumerate(old):
        if clause.key is not None:
            old_by_key.setdefault(clause.key, []).append(i)
    keyed = [(i, j) for j, b in enumerate(new) if b.key is not None for i in old_by_key.get(b.key, [])]
    keyed_set = set(keyed)
    order = itertools.chain(keyed, (p for p in _pair_order(len(old), len(new)) if p not in keyed_set))

    matcher = SequenceMatcher(None, autojunk=False)
    current_b = -1
    for i, j in order:
        if (i, j) in exact or i in settled_old or j in settled_new:
            continue
        if not budget.spend(PAIR_VISIT_COST):
            break
        a, b = old[i], new[j]
        la, lb = len(a.tokens), len(b.tokens)
        if not la or not lb:
            continue
        bonus = SAME_KEY_BONUS if (i, j) in keyed_set else 0.0
        if 2.0 * min(la, lb) / (la + lb) + bonus < MATCH_THRESHOLD:
            continue  # length bound, free
        if not budget.spend(min(len(a.vocab), len(b.vocab)) * SET_PROBE_COST):
            break
        shared = a.vocab & b.vocab  # C-level; unrelated clauses stop here with few or no shared words
        # Shared tokens with repetition are at most the shared words plus the repeats of either clause.
        repeats = min(la - len(a.vocab), lb - len(b.vocab))
        if 2.0 * (len(shared) + repeats) / (la + lb) + bonus < MATCH_THRESHOLD:
            continue
        if not budget.spend(len(shared) * PREFILTER_UNIT_COST):
            break
        if 2.0 * _multiset_overlap(a.counts, b.counts, shared) / (la + lb) + bonus < MATCH_THRESHOLD:
            continue
        if not budget.spend(la * lb + RATIO_TOKEN_COST * (la + lb) + RATIO_CALL_COST):
            break
        if current_b != j:
            matcher.set_seq2(b.tokens)
            current_b = j
        matcher.set_seq1(a.tokens)
        budget.ratio_calls += 1
        ratio = matcher.ratio()
        score = ratio + bonus
        if score >= MATCH_THRESHOLD:
            candidates.append((score, -abs(i - j), i, j, ratio))
    candidates.sort(reverse=True)
    used_old: set[int] = set()
    used_new: set[int] = set()
    pairs: list[tuple[int, int, float]] = []
    for _score, _closeness, i, j, ratio in candidates:
        if i in used_old or j in used_new:
            continue
        used_old.add(i)
        used_new.add(j)
        pairs.append((i, j, ratio))
    return pairs


def word_diff(old_text: str, new_text: str) -> list[dict[str, str]]:
    """Word-level diff of two literal texts: ``equal``, ``delete`` and ``insert`` operations, in order."""
    a = old_text.split()[:MAX_COMPARE_TOKENS]
    b = new_text.split()[:MAX_COMPARE_TOKENS]
    ops: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.append({"op": "equal", "text": " ".join(a[i1:i2])})
            continue
        if i2 > i1:
            ops.append({"op": "delete", "text": " ".join(a[i1:i2])})
        if j2 > j1:
            ops.append({"op": "insert", "text": " ".join(b[j1:j2])})
    return ops


# --------------------------------------------------------------------------- key values


@dataclass(frozen=True)
class KeyValue:
    kind: str
    norm: str
    literal: str


_NUM = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?"
_CUR_PREFIX = r"(?:\b(?:US\$|USD|EUR|CLP|UF|UTM)|\$|€|£)"
_CUR_SUFFIX = r"(?:USD|EUR|CLP|UF|UTM|pesos(?:\s+chilenos)?|d[oó]lares|euros|unidades\s+de\s+fomento)"
_AMOUNT_RE = re.compile(
    rf"(?P<pc>{_CUR_PREFIX})\s?(?P<pn>{_NUM})(?![\d])|(?<![\d.,])(?P<sn>{_NUM})\s?(?P<sc>{_CUR_SUFFIX})\b",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"(?<![\d.,])(?P<n>\d+(?:[.,]\d+)?)\s?(?:%|por\s*ciento\b)", re.IGNORECASE)
_TERM_RE = re.compile(
    r"(?<![\d.,])\(?(?P<n>\d{1,4})\)?\s*(?P<pq>business\s+|calendar\s+)?"
    r"(?P<u>d[ií]as?|mes(?:es)?|a[ñn]os?|semanas?|horas?|days?|months?|years?|weeks?|hours?)\b"
    r"(?:\s+(?P<q>h[aá]biles|corridos|calendario|naturales)\b)?",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|"
    r"\d{1,2}\s+(?:de\s+)?(?:ene(?:ro)?|feb(?:rero)?|mar(?:zo)?|abr(?:il)?|may(?:o)?|jun(?:io)?|"
    r"jul(?:io)?|ago(?:sto)?|sep(?:tiembre)?|set(?:iembre)?|oct(?:ubre)?|nov(?:iembre)?|dic(?:iembre)?|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(?:de\s+|del\s+)?\d{4})\b",
    re.IGNORECASE,
)
# Obligation words, matched on the folded text. Prohibitions first, so that "no podrá" is not also
# counted as a faculty.
_MODALITIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prohibicion",
        re.compile(
            r"\bno\s+(?:podra|podran|debera|deberan|puede|pueden|debe|deben|se\s+permite|esta\s+permitido)\b"
            r"|\b(?:se\s+prohibe|queda(?:n)?\s+prohibid[oa]s?|prohibid[oa]s?|prohibe)\b"
        ),
    ),
    (
        "obligacion",
        re.compile(
            r"\b(?:debera|deberan|debe|deben|se\s+obliga|se\s+obligan|esta(?:n)?\s+obligad[oa]s?"
            r"|tendra(?:n)?\s+que|obligatori[oa]s?)\b"
        ),
    ),
    (
        "facultad",
        re.compile(r"\b(?:podra|podran|puede|pueden|tendra(?:n)?\s+derecho|facultad[oa]s?)\b"),
    ),
)
# "No." or "No" before a number is an abbreviation of "número" ("Factura No. 123"), not a negation. The
# lookahead is bounded by the blanks right after each "no", so the scan stays linear.
_NEGATION_RE = re.compile(r"\b(?:no\b(?!\.?[ \t]*[\d°º])|(?:nunca|jamas|ningun[oa]?|tampoco)\b)")
_MODALITY_LABELS = {"prohibicion": "prohibición", "obligacion": "obligación", "facultad": "facultad"}


def parse_number(raw: str) -> str:
    """Canonical decimal string of a number written in Chilean or English style (``1.000,5`` → ``1000.5``)."""
    s = raw.replace(" ", "").replace("\u00a0", "")
    if "," in s and "." in s:
        decimal_sep = "," if s.rfind(",") > s.rfind(".") else "."
        thousands = "." if decimal_sep == "," else ","
        s = s.replace(thousands, "").replace(decimal_sep, ".")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", "") if len(parts) > 2 or len(parts[1]) == 3 else s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 or len(parts[1]) == 3:
            s = s.replace(".", "")
    try:
        value = Decimal(s)
    except InvalidOperation:
        return raw
    text = format(value.normalize(), "f")
    return text


def _currency(raw: str) -> str:
    folded = fold(raw).strip()
    if folded in ("us$", "usd", "dolares"):
        return "USD"
    if folded in ("eur", "euros", "€"):
        return "EUR"
    if folded.startswith("pesos") or folded == "clp":
        return "CLP"
    if folded in ("uf", "unidades de fomento") or folded.startswith("unidades"):
        return "UF"
    return folded.upper()


def _unit(raw: str) -> str:
    folded = fold(raw)
    if folded.startswith(("dia", "day")):
        return "dias"
    if folded.startswith(("mes", "month")):
        return "meses"
    if folded.startswith(("an", "year")):
        return "anos"
    if folded.startswith(("semana", "week")):
        return "semanas"
    return "horas"


def extract_key_values(text: str) -> list[KeyValue]:
    """Amounts, percentages, dates, terms, RUT, obligation words and negations in ``text`` (NFC)."""
    values: list[KeyValue] = []
    for m in _AMOUNT_RE.finditer(text):
        if m.group("pn"):
            norm = f"{_currency(m.group('pc'))} {parse_number(m.group('pn'))}"
        else:
            norm = f"{_currency(m.group('sc'))} {parse_number(m.group('sn'))}"
        values.append(KeyValue("monto", norm, _collapse(m.group(0))))
    for m in _PERCENT_RE.finditer(text):
        values.append(KeyValue("porcentaje", parse_number(m.group("n")), _collapse(m.group(0))))
    for m in _TERM_RE.finditer(text):
        qualifier = fold(m.group("q") or m.group("pq") or "").strip()
        qualifier = {"business": "habiles", "calendar": "corridos", "naturales": "corridos", "calendario": "corridos"}.get(
            qualifier, qualifier
        )
        norm = f"{int(m.group('n'))} {_unit(m.group('u'))} {qualifier}".strip()
        values.append(KeyValue("plazo", norm, _collapse(m.group(0))))
    for m in _DATE_RE.finditer(text):
        values.append(KeyValue("fecha", fold(_collapse(m.group(0))), _collapse(m.group(0))))
    for m in rut.PATTERN.finditer(text):
        literal = m.group(0)
        norm = rut.normalize(literal) or re.sub(r"[.\s]", "", literal).upper()
        values.append(KeyValue("rut", norm, literal))
    folded = fold(text)
    masked = folded
    for modality, pattern in _MODALITIES:
        for m in pattern.finditer(masked):
            values.append(KeyValue("obligacion", modality, _collapse(text[m.start():m.end()])))
        masked = pattern.sub(lambda mm: " " * len(mm.group(0)), masked)
    for m in _NEGATION_RE.finditer(masked):
        values.append(KeyValue("negacion", "negacion", text[m.start():m.end()]))
    return values


def value_changes(old: Sequence[KeyValue], new: Sequence[KeyValue]) -> list[dict[str, Any]]:
    """Key values that differ between two aligned clauses, grouped by kind, with literal text."""
    changes: list[dict[str, Any]] = []
    kinds = list(dict.fromkeys([v.kind for v in old] + [v.kind for v in new]))
    for kind in kinds:
        old_counts = Counter(v.norm for v in old if v.kind == kind)
        new_counts = Counter(v.norm for v in new if v.kind == kind)
        removed = old_counts - new_counts
        added = new_counts - old_counts
        if not removed and not added:
            continue
        old_literals = _literals(old, kind, removed)
        new_literals = _literals(new, kind, added)
        changes.append({"kind": kind, "label": KIND_LABELS[kind], "old": old_literals, "new": new_literals})
    return changes


def _literals(values: Sequence[KeyValue], kind: str, wanted: Counter[str]) -> list[str]:
    remaining = Counter(wanted)
    out: list[str] = []
    for v in values:
        if v.kind == kind and remaining[v.norm] > 0:
            remaining[v.norm] -= 1
            out.append(v.literal)
    return out


# --------------------------------------------------------------------------- severity


def _changed_words(ops: Sequence[dict[str, str]]) -> int:
    return sum(len(op["text"].split()) for op in ops if op["op"] != "equal")


def _describe(change: dict[str, Any]) -> str:
    old = ", ".join(change["old"]) or "—"
    new = ", ".join(change["new"]) or "—"
    if change["kind"] == "obligacion":
        return f"Cambio de obligación: {old} → {new}"
    if change["kind"] == "negacion":
        what = "agregada" if change["new"] and not change["old"] else "eliminada" if change["old"] else "cambiada"
        return f"Negación {what}: {old} → {new}"
    return f"Cambio de {change['label']}: {old} → {new}"


def classify(
    status: str,
    *,
    changes: Sequence[dict[str, Any]] = (),
    values: Sequence[KeyValue] = (),
    ops: Sequence[dict[str, str]] = (),
    similarity: float = 1.0,
    old_text: str = "",
    new_text: str = "",
    old_body: str = "",
    new_body: str = "",
) -> tuple[str | None, list[str]]:
    """Severity of one clause difference and the reasons for it, following ``SEVERITY_RULES``."""
    if status == SAME:
        return None, []
    if status in (ADDED, REMOVED):
        verb = "agregada" if status == ADDED else "eliminada"
        kinds = sorted({KIND_LABELS[v.kind] for v in values if v.kind in VALUE_KINDS_HIGH or v.kind == "obligacion"})
        if kinds:
            return HIGH, [f"Cláusula {verb} con valores clave: {', '.join(kinds)}"]
        return MEDIUM, [f"Cláusula {verb} sin valores clave"]
    reasons = [_describe(c) for c in changes]
    if reasons:
        return HIGH, reasons
    if old_body and old_body == new_body:
        return LOW, ["Solo cambia la numeración o el rótulo de la cláusula"]
    words = _changed_words(ops)
    if fold(re.sub(r"[^\w]", "", old_text)) == fold(re.sub(r"[^\w]", "", new_text)):
        return LOW, ["Solo cambia puntuación o mayúsculas"]
    if words >= SUBSTANTIVE_WORDS or similarity < SUBSTANTIVE_SIMILARITY:
        return MEDIUM, [f"Cambio de redacción sustantivo ({words} palabras, similitud {similarity:.2f})"]
    return LOW, [f"Cambio menor de redacción ({words} palabras)"]


# --------------------------------------------------------------------------- comparison


def _side(clause: Clause) -> dict[str, Any]:
    return {
        "index": clause.index,
        "heading": clause.heading,
        "page": clause.page,
        "page_end": clause.page_end,
        "text": clause.text[:MAX_TEXT_CHARS],
        "text_truncated": len(clause.text) > MAX_TEXT_CHARS,
    }


def _label(old: Clause | None, new: Clause | None) -> str:
    for clause in (new, old):
        if clause is not None and clause.heading:
            return clause.heading[:120]
    clause = new or old
    assert clause is not None
    preview = _collapse(clause.text)
    preview = preview if len(preview) <= 60 else preview[:60].rstrip() + "…"
    return f"Bloque {clause.index + 1}: {preview}"


ALIGNMENT_TRUNCATED_NOTE = (
    "Los documentos son demasiado extensos para alinear todas sus cláusulas en una consulta: algunas "
    "cláusulas pueden aparecer como agregadas o eliminadas aunque existan en ambos documentos."
)


def empty_counts() -> dict[str, Any]:
    return {"by_status": {s: 0 for s in STATUSES}, "by_severity": {s: 0 for s in SEVERITIES}}


def compare_clause_sets(
    old_pages: Sequence[str], new_pages: Sequence[str], budget: AlignBudget | None = None
) -> dict[str, Any]:
    """Clause diff of two documents (``old`` is the base). See the module docstring for the rules.

    ``budget`` bounds the alignment work and may be shared by several comparisons of one request; when it
    runs out, ``alignment.truncated`` is true and clauses that were not scored show as added/removed."""
    old_seg = segment_clauses(old_pages)
    new_seg = segment_clauses(new_pages)
    budget = budget if budget is not None else AlignBudget()
    calls_before = budget.ratio_calls
    pairs = align(old_seg.clauses, new_seg.clauses, budget)
    alignment_truncated = budget.exhausted
    by_new = {j: (i, ratio) for i, j, ratio in pairs}
    old_to_new = {i: j for i, j, _ in pairs}

    entries: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    for j, new_clause in enumerate(new_seg.clauses):
        if j in by_new:
            i, ratio = by_new[j]
            old_clause = old_seg.clauses[i]
            if old_clause.text == new_clause.text or _collapse(old_clause.text) == _collapse(new_clause.text):
                item = _item(SAME, old_clause, new_clause, ratio)
            else:
                ops = word_diff(old_clause.text, new_clause.text)
                changes = value_changes(extract_key_values(old_clause.text), extract_key_values(new_clause.text))
                severity, reasons = classify(
                    MODIFIED, changes=changes, ops=ops, similarity=ratio,
                    old_text=old_clause.text, new_text=new_clause.text,
                    old_body=old_clause.body, new_body=new_clause.body,
                )
                item = _item(MODIFIED, old_clause, new_clause, ratio, severity, reasons, ops, changes)
        else:
            severity, reasons = classify(ADDED, values=extract_key_values(new_clause.text))
            item = _item(ADDED, None, new_clause, 0.0, severity, reasons)
        entries.append(((j, 0, 0), item))
    anchor = -1
    for i, old_clause in enumerate(old_seg.clauses):
        if i in old_to_new:
            anchor = old_to_new[i]
            continue
        severity, reasons = classify(REMOVED, values=extract_key_values(old_clause.text))
        entries.append(((anchor, 1, i), _item(REMOVED, old_clause, None, 0.0, severity, reasons)))
    entries.sort(key=lambda entry: entry[0])
    clauses = [item for _, item in entries]

    counts = empty_counts()
    for item in clauses:
        counts["by_status"][item["status"]] += 1
        if item["severity"]:
            counts["by_severity"][item["severity"]] += 1
    return {
        "segmentation": {
            "base": {"clauses": len(old_seg.clauses), "mode": old_seg.mode, "truncated": old_seg.truncated},
            "compared": {"clauses": len(new_seg.clauses), "mode": new_seg.mode, "truncated": new_seg.truncated},
        },
        "summary": {
            **counts,
            "differences": sum(1 for item in clauses if item["status"] != SAME),
        },
        "clauses": clauses,
        "alignment": {
            "truncated": alignment_truncated,
            "similarity_checks": budget.ratio_calls - calls_before,
            "note": ALIGNMENT_TRUNCATED_NOTE if alignment_truncated else None,
        },
    }


def _item(
    status: str,
    old: Clause | None,
    new: Clause | None,
    similarity: float,
    severity: str | None = None,
    reasons: Sequence[str] = (),
    ops: Sequence[dict[str, str]] = (),
    changes: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    return {
        "status": status,
        "severity": severity,
        "reasons": list(reasons),
        "label": _label(old, new),
        "key": (new.key if new is not None else None) or (old.key if old is not None else None),
        "similarity": round(similarity, 4),
        "base": _side(old) if old is not None else None,
        "compared": _side(new) if new is not None else None,
        "word_diff": list(ops),
        "value_changes": list(changes),
    }


def compare_documents_by_clause(docs_data: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Clause diff of the first document (the base) against each of the others."""
    if not docs_data:
        return {"base_document_id": None, "comparisons": [], "summary": empty_counts(), "alignment_truncated": False}
    base = docs_data[0]
    comparisons: list[dict[str, Any]] = []
    totals = empty_counts()
    # One budget for the whole request, however many documents it compares, split evenly so that the first
    # comparison cannot use all of it (work a comparison leaves unused passes on to the next ones).
    remaining = ALIGN_WORK_BUDGET
    truncated = False
    others = docs_data[1:]
    for position, other in enumerate(others):
        share = AlignBudget(remaining=remaining // (len(others) - position))
        before = share.remaining
        result = compare_clause_sets(base.get("pages", []), other.get("pages", []), share)
        remaining -= before - share.remaining
        truncated = truncated or share.exhausted
        for key in ("by_status", "by_severity"):
            for name, count in result["summary"][key].items():
                totals[key][name] += count
        comparisons.append(
            {
                "base_document_id": base["document_id"],
                "base_filename": base["filename"],
                "document_id": other["document_id"],
                "filename": other["filename"],
                **result,
            }
        )
    return {
        "base_document_id": base["document_id"],
        "comparisons": comparisons,
        "summary": totals,
        "severity_rules": SEVERITY_RULES,
        "alignment_truncated": truncated,
    }
