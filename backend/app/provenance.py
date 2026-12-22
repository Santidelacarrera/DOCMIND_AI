"""Evidence for extracted values: where in the document does the value actually appear?

A language model can return a value that is not in the document (a hallucination) or a
normalised one (``2026-04-03`` for ``3 April 2026``). This module checks the value against
the text the pipeline really extracted, page by page, and records what it found:

* ``exact``          -- the value occurs as whole words (case-insensitive, whitespace-tolerant);
* ``normalized``     -- a number or date occurs in a different notation (``1.234,50`` for 1234.5), a
  Chilean RUT is written with or without dots (``77.654.321-7`` for ``77654321-7``), or a text of
  four or more characters differs only in accents (``FACTURA ELECTRONICA`` for ``Factura Electrónica``);
* ``not_found``      -- nothing in the text supports the value;
* ``not_applicable`` -- booleans, nulls, lists and objects are not located.

Only deterministic matching is used, so the cited page and snippet are always real text from the
document, never generated. Two kinds of match are weaker than they look and are flagged, so they go
to human review instead of being presented as support:

* short integers and years (``1``, ``15``, ``2026``) occur in almost any document; a match is ``weak``;
* a single word found only by ignoring accents (``Pago`` for ``Pagó``) that the document prints more
  than once is ``weak`` too: the first occurrence may not be the one the model read;
* ambiguous day/month dates are reported as ``ambiguous_date``.

A located value is *evidence*, not proof of correctness: the page may contain several candidates.
"""

import dataclasses
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

EXACT = "exact"
NORMALIZED = "normalized"
NOT_FOUND = "not_found"
NOT_APPLICABLE = "not_applicable"

SNIPPET_RADIUS = 60

_MONTHS = {
    "jan": 1,
    "january": 1,
    "ene": 1,
    "enero": 1,
    "feb": 2,
    "february": 2,
    "febrero": 2,
    "mar": 3,
    "march": 3,
    "marzo": 3,
    "apr": 4,
    "april": 4,
    "abr": 4,
    "abril": 4,
    "may": 5,
    "mayo": 5,
    "jun": 6,
    "june": 6,
    "junio": 6,
    "jul": 7,
    "july": 7,
    "julio": 7,
    "aug": 8,
    "august": 8,
    "ago": 8,
    "agosto": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "septiembre": 9,
    "oct": 10,
    "october": 10,
    "octubre": 10,
    "nov": 11,
    "november": 11,
    "noviembre": 11,
    "dec": 12,
    "december": 12,
    "dic": 12,
    "diciembre": 12,
}
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})(?!\d)")
_TEXT_DATE = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(?:de\s+)?([A-Za-zÀ-ÿ]{3,10})\.?,?\s+(?:de\s+)?(\d{4})"
)
_MONTH_FIRST = re.compile(r"([A-Za-zÀ-ÿ]{3,10})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})")
# Symbols that name one currency. "$" is deliberately absent: it is USD, CAD, AUD, MXN...
_CURRENCY_SYMBOLS = {"EUR": "€", "GBP": "£", "JPY": "¥"}
# A number token: thousands groups need exactly three digits after the separator, so "1 2024" is two
# numbers, not one; a plain run of digits with an optional decimal part is the other alternative.
# A Chilean RUT: body of 7-8 digits (dotted in groups of three or plain), optional hyphen, check digit.
_RUT_VALUE = re.compile(r"(\d{1,2}(?:\.\d{3}){2}|\d{7,8})\s*-?\s*([0-9kK])")
# In page text the RUT must stand alone: no digit or dot right before it, no word character after it,
# so it never matches inside a longer number (``177.654.321-7`` is not ``77.654.321-7``).
_RUT_TEXT = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d{3}){2}|\d{7,8})\s*-?\s*([0-9kK])(?!\w)")
# Accent-insensitive matching is only tried for texts at least this long: short values stay strict.
_FOLD_MIN_CHARS = 4
_NUMBER = re.compile(r"\d{1,3}(?:[.,'  ]\d{3}(?!\d))+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class Evidence:
    status: str
    page: int | None = None
    snippet: str | None = None
    ambiguous_date: bool = False
    weak: bool = False  # a match that occurs almost anywhere: confirm the location
    weak_reason: str | None = None  # "short_number" or "repeated_word"
    matched: str | None = None  # the exact page text that supports the value (not persisted)


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _snippet(page_text: str, start: int, end: int) -> str:
    left = max(0, start - SNIPPET_RADIUS)
    right = min(len(page_text), end + SNIPPET_RADIUS)
    return " ".join(page_text[left:right].split())


def _parse_number(token: str) -> float | None:
    """Locale-agnostic: the last separator is the decimal point unless exactly three digits
    follow it (then it groups thousands)."""
    token = token.strip().replace(" ", "").replace(" ", "").replace("'", "")
    if not token:
        return None
    last = max(token.rfind(","), token.rfind("."))
    if last == -1:
        return float(token) if token.isdigit() else None
    tail = token[last + 1 :]
    head = token[:last].replace(",", "").replace(".", "")
    if not (head.isdigit() and tail.isdigit()):
        return None
    if len(tail) == 3 and ("," in token[:last] or "." in token[:last] or head != "0"):
        return float(head + tail)  # ``1.234`` / ``1,234`` group thousands
    return float(f"{head}.{tail}")


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        stripped = _nfkc(value).strip()
        if _NUMBER.fullmatch(stripped):
            try:
                return _parse_number(stripped)
            except ValueError:
                return None
    return None


def _is_weak_number(value: Any) -> bool:
    """A whole number that is short (day, month, count) or year-like: it occurs almost anywhere."""
    number = _as_number(value)
    if number is None or not number.is_integer():
        return False
    return abs(number) < 100 or 1900 <= number <= 2100


def _iso_date(value: Any) -> date | None:
    match = _ISO.match(value.strip()) if isinstance(value, str) else None
    if not match:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def _word_pattern(needle: str) -> re.Pattern[str] | None:
    """Whole-word, case-insensitive, whitespace-tolerant pattern for ``needle``.

    Word boundaries are required only where the needle starts or ends with a word character, so
    ``INV-2026-0042`` and ``Acme`` match whole words, while a value never matches inside a longer word
    (``Acme`` must not be evidenced by ``Acmeville``)."""
    words = _nfkc(needle).split()
    if not words:
        return None
    body = r"\s+".join(re.escape(word) for word in words)
    left = r"(?<!\w)" if words[0][0].isalnum() else ""
    right = r"(?!\w)" if words[-1][-1].isalnum() else ""
    return re.compile(left + body + right, re.IGNORECASE)


def _find_exact(needle: str, pages: list[str]) -> Evidence | None:
    pattern = _word_pattern(needle)
    if pattern is None:
        return None
    for number, page in enumerate(pages, start=1):
        text = _nfkc(page)
        match = pattern.search(text)
        if match:
            return Evidence(EXACT, number, _snippet(text, match.start(), match.end()), matched=match.group())
    return None


def _canonical_rut(body: str, check: str) -> str:
    return body.replace(".", "") + "-" + check.upper()


def _rut_value(value: Any) -> str | None:
    """Canonical form of a RUT value; a bare run of digits is a number, not a RUT."""
    if not isinstance(value, str) or _nfkc(value).strip().isdigit():
        return None
    match = _RUT_VALUE.fullmatch(_nfkc(value).strip())
    return _canonical_rut(match[1], match[2]) if match else None


def _find_rut(target: str, pages: list[str]) -> Evidence | None:
    for number, page in enumerate(pages, start=1):
        text = _nfkc(page)
        for match in _RUT_TEXT.finditer(text):
            if _canonical_rut(match[1], match[2]) == target:
                return Evidence(NORMALIZED, number, _snippet(text, match.start(), match.end()), matched=match.group())
    return None


def _fold(text: str) -> tuple[str, list[int]]:
    """``text`` without accents, plus the index in ``text`` of every character of the result."""
    out: list[str] = []
    index: list[int] = []
    for at, char in enumerate(text):
        for part in unicodedata.normalize("NFKD", char):
            if not unicodedata.combining(part):
                out.append(part)
                index.append(at)
    return "".join(out), index


class _FoldedPages:
    """The accent-folded text of each page, made when first needed and kept for one ``evidence_for``
    call only. Every field of a document searches the same pages, so each page is folded once per
    call instead of once per field; nothing outlives the call, so no document text stays in memory
    after the job (a process-wide cache would keep other organizations' pages around)."""

    def __init__(self, pages: list[str]) -> None:
        self.pages = pages
        self._done: dict[int, tuple[str, str, list[int]]] = {}
        self.folds = 0  # pages folded so far (tests)

    def get(self, number: int) -> tuple[str, str, list[int]]:
        """Page ``number`` (0-based) as NFKC text, that text without accents, and the index map."""
        if number not in self._done:
            text = _nfkc(self.pages[number])
            folded, index = _fold(text)
            self._done[number] = (text, folded, index)
            self.folds += 1
        return self._done[number]


def _find_folded(needle: str, folded_pages: _FoldedPages) -> Evidence | None:
    folded_needle, _ = _fold(_nfkc(needle))
    pattern = _word_pattern(folded_needle)
    if pattern is None:
        return None
    for number in range(1, len(folded_pages.pages) + 1):
        text, folded, index = folded_pages.get(number - 1)
        match = pattern.search(folded)
        if match:
            start, end = index[match.start()], index[match.end() - 1] + 1
            found = Evidence(NORMALIZED, number, _snippet(text, start, end), matched=text[start:end])
            if len(folded_needle.split()) == 1 and _occurrences(pattern, folded_pages) > 1:
                return dataclasses.replace(found, weak=True, weak_reason="repeated_word")
            return found
    return None


def _occurrences(pattern: re.Pattern[str], folded_pages: _FoldedPages) -> int:
    """How many times ``pattern`` matches the accent-folded text of all pages (stops counting at 2)."""
    count = 0
    for number in range(len(folded_pages.pages)):
        for _ in pattern.finditer(folded_pages.get(number)[1]):
            count += 1
            if count > 1:
                return count
    return count


def _find_number(target: float, pages: list[str]) -> Evidence | None:
    for number, page in enumerate(pages, start=1):
        text = _nfkc(page)
        for match in _NUMBER.finditer(text):
            try:
                found = _parse_number(match.group())
            except ValueError:
                continue
            if found is not None and abs(found - target) < 0.005:
                return Evidence(NORMALIZED, number, _snippet(text, match.start(), match.end()), matched=match.group())
    return None


def _find_date(target: date, pages: list[str]) -> Evidence | None:
    for number, page in enumerate(pages, start=1):
        for match in _NUMERIC_DATE.finditer(page):
            a, b, year = int(match[1]), int(match[2]), int(match[3])
            readings = set()
            for day, month in ((a, b), (b, a)):  # day-first and month-first
                try:
                    readings.add(date(year, month, day))
                except ValueError:
                    continue
            if target in readings:
                return Evidence(
                    NORMALIZED,
                    number,
                    _snippet(page, match.start(), match.end()),
                    ambiguous_date=len(readings) > 1,
                    matched=match.group(),
                )
        for pattern, order in ((_TEXT_DATE, (1, 2, 3)), (_MONTH_FIRST, (2, 1, 3))):
            for match in pattern.finditer(page):
                day_text, name, year_text = (match[i] for i in order)
                month_number = _MONTHS.get(name.casefold())
                try:
                    if month_number and date(int(year_text), month_number, int(day_text)) == target:
                        return Evidence(
                            NORMALIZED, number, _snippet(page, match.start(), match.end()), matched=match.group()
                        )
                except ValueError:
                    continue
    return None


def _find_currency(code: str, pages: list[str]) -> Evidence | None:
    symbol = _CURRENCY_SYMBOLS.get(code.upper())
    if not symbol:
        return None
    for number, page in enumerate(pages, start=1):
        at = page.find(symbol)
        if at != -1:
            return Evidence(NORMALIZED, number, _snippet(page, at, at + 1), matched=page[at : at + 1])
    return None


def _locate(value: Any, pages: list[str], folded_pages: _FoldedPages) -> Evidence:
    text = str(value).strip()
    found = _find_exact(text, pages)
    if found:
        return found
    rut = _rut_value(value)
    if rut:
        found = _find_rut(rut, pages)
        if found:
            return found
    target_date = _iso_date(value)
    if target_date:
        found = _find_date(target_date, pages)
        if found:
            return found
    if len(text) == 3:
        found = _find_currency(text, pages)
        if found:
            return found
    target_number = _as_number(value)
    if target_number is not None:
        found = _find_number(target_number, pages)
        if found:
            return found
    if isinstance(value, str) and len(text) >= _FOLD_MIN_CHARS and target_number is None:
        found = _find_folded(text, folded_pages)
        if found:
            return found
    return Evidence(NOT_FOUND)


def _flatten_scalars(value: Any, *, limit: int = 25) -> list[Any]:
    out: list[Any] = []
    stack = [value]
    while stack and len(out) < limit:
        cur = stack.pop(0)
        if cur is None or isinstance(cur, bool):
            continue
        if isinstance(cur, list):
            stack.extend(cur[:limit])
        elif isinstance(cur, dict):
            stack.extend(list(cur.values())[:limit])
        elif str(cur).strip():
            out.append(cur)
    return out


def locate(value: Any, pages: list[str], *, folded_pages: _FoldedPages | None = None) -> Evidence:
    """Find ``value`` in the extracted page texts (1-based page numbers).

    Only the first occurrence is returned (pages in order). A value printed on several pages, such
    as a total repeated in a summary, points at the first page that shows it.
    """
    if folded_pages is None:
        folded_pages = _FoldedPages(pages)
    elif folded_pages.pages is not pages:
        # Folded text of another document would quote it as this one's evidence.
        raise ValueError("folded_pages belongs to other pages")
    if value is None or isinstance(value, bool):
        return Evidence(NOT_APPLICABLE)
    if isinstance(value, (list, dict)):
        if not value:
            return Evidence(NOT_APPLICABLE)
        scalars = _flatten_scalars(value)
        if not scalars:
            return Evidence(NOT_APPLICABLE)
        located = [_locate(item, pages, folded_pages) for item in scalars]
        supported = [ev for ev in located if ev.status in (EXACT, NORMALIZED)]
        if not supported:
            return Evidence(NOT_FOUND)
        best = supported[0]
        if len(supported) < len(scalars):
            return dataclasses.replace(best, weak=True)
        return best
    if not str(value).strip():
        return Evidence(NOT_APPLICABLE)
    found = _locate(value, pages, folded_pages)
    if found.status in (EXACT, NORMALIZED) and _is_weak_number(value):
        return dataclasses.replace(found, weak=True, weak_reason="short_number")
    return found


def evidence_for(fields: dict[str, Any], pages: list[str]) -> dict[str, Evidence]:
    folded_pages = _FoldedPages(pages)  # shared by this document's fields, gone when this returns
    return {name: locate(value, pages, folded_pages=folded_pages) for name, value in fields.items()}


_WEAK_MESSAGES = {
    "short_number": "The value is a short number or a year and occurs in the text in other places too; confirm the location.",
    "repeated_word": "The value was found only by ignoring accents, and the document prints that word more than once; "
                     "confirm which occurrence it is.",
}


def evidence_issues(evidence: dict[str, Evidence]) -> list[dict[str, Any]]:
    """Validation issues for values the document does not support, or supports only weakly."""
    issues: list[dict[str, Any]] = []
    for name, found in evidence.items():
        if found.status == NOT_FOUND:
            issues.append(
                {
                    "field": name,
                    "rule": "value_not_in_document",
                    "message": "The value could not be found in the document text; check it against the original.",
                }
            )
        elif found.ambiguous_date:
            issues.append(
                {
                    "field": name,
                    "rule": "ambiguous_date",
                    "message": "The date can be read day-first or month-first; confirm which one the document uses.",
                }
            )
        elif found.weak:
            issues.append(
                {
                    "field": name,
                    "rule": "weak_evidence",
                    "message": _WEAK_MESSAGES.get(found.weak_reason or "", _WEAK_MESSAGES["short_number"]),
                }
            )
    return issues


def ocr_word_issues(evidence: dict[str, Evidence], low_words: list[set[str]]) -> list[dict[str, Any]]:
    """Review a value whose supporting words the OCR engine itself read with low confidence.

    The page-level OCR mean can be high while one word is misread: a scanned issuer printed as
    "Ejemplo" came out as "Eiemplo" with word confidence 0.08 on a page whose mean was 0.9, and the
    value was then found, misread, in the misread text. ``low_words[page - 1]`` holds the
    normalised words below ``OCR_WORD_REVIEW_THRESHOLD`` (see ``app.ocr``).
    """
    from app.ocr import normalise_word

    issues: list[dict[str, Any]] = []
    for name, found in evidence.items():
        if not found.matched or not found.page or found.page > len(low_words):
            continue
        doubtful = {normalise_word(w) for w in found.matched.split()} & low_words[found.page - 1]
        if doubtful:
            issues.append(
                {
                    "field": name,
                    "rule": "ocr_low_confidence",
                    "message": "The OCR engine was unsure of part of this value in the scan; check it against the original.",
                }
            )
    return issues


def ocr_capped_confidence(
    evidence: dict[str, Evidence],
    confidence: dict[str, float | None],
    page_confidences: list[float | None],
    threshold: float,
) -> tuple[dict[str, float | None], list[dict[str, Any]]]:
    """A value read from an OCR page is no surer than the OCR of that page.

    Finding the value in the OCR text shows that the model copied the scan's text, not that the scan
    was read right ("Eiemplo" for "Ejemplo" is an exact match of a misreading). So a field whose
    evidence is on an OCR page keeps at most that page's OCR confidence, and goes to review when the
    capped value falls below ``threshold``. Pages without an OCR confidence (text layer) are untouched.

    ``page_confidences[i]`` is page ``i + 1``'s mean OCR confidence (``None`` for an embedded-text page
    of a mixed PDF). The cap therefore catches a badly scanned *page*. One misread word on a page that
    otherwise reads well (``Eiemplo`` on a page at 0.90) is not caught here: ``ocr_word_issues`` flags
    it from the word's own confidence. A confidence already below ``threshold`` is flagged by the
    existing ``low_confidence`` rule (``app.validation``), so no second issue is added for it.
    """
    capped = dict(confidence)
    issues: list[dict[str, Any]] = []
    for name, found in evidence.items():
        if found.status not in (EXACT, NORMALIZED) or not found.page or found.page > len(page_confidences):
            continue
        page_conf = page_confidences[found.page - 1]
        stated = capped.get(name)
        if page_conf is None or stated is None or stated <= page_conf:
            continue
        capped[name] = page_conf
        if page_conf < threshold <= stated:
            issues.append(
                {
                    "field": name,
                    "rule": "low_confidence",
                    "message": f"Read from a scan whose OCR confidence {page_conf:.2f} is below the "
                               f"{threshold:.2f} review threshold.",
                }
            )
    return capped, issues
