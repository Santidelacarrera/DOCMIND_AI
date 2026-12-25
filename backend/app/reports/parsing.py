"""Deterministic date and amount parsing for reports. Nothing is guessed: what does not parse is
reported as not interpretable, never filled in."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

_MONTHS = {
    "ene": 1, "enero": 1, "jan": 1, "january": 1,
    "feb": 2, "febrero": 2, "february": 2,
    "mar": 3, "marzo": 3, "march": 3,
    "abr": 4, "abril": 4, "apr": 4, "april": 4,
    "may": 5, "mayo": 5,
    "jun": 6, "junio": 6, "june": 6,
    "jul": 7, "julio": 7, "july": 7,
    "ago": 8, "agosto": 8, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "septiembre": 9, "setiembre": 9, "september": 9,
    "oct": 10, "octubre": 10, "october": 10,
    "nov": 11, "noviembre": 11, "november": 11,
    "dic": 12, "diciembre": 12, "dec": 12, "december": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))

# Order matters: ISO first, then day-first numeric (Chilean usage), then written months.
_DATE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"), "ymd"),
    (re.compile(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?!\d)"), "dmy"),
    (
        re.compile(rf"(?<!\w)(\d{{1,2}})\s+(?:de\s+)?({_MONTH_ALT})\.?\s+(?:de\s+|del\s+)?(\d{{4}})(?!\d)", re.IGNORECASE),
        "d_month_y",
    ),
    (re.compile(rf"(?<!\w)({_MONTH_ALT})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})(?!\d)", re.IGNORECASE), "month_d_y"),
)


def _build(year: int, month: int, day: int) -> date | None:
    if not 1900 <= year <= 2200:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_dates(text: str) -> list[tuple[date, str]]:
    """Every valid calendar date written in ``text``, with the literal text that expressed it.

    Numeric dates are read day first (dd/mm/aaaa), as in Chile. Impossible dates (31/02) are
    skipped, never corrected.
    """
    return [(value, literal) for _, _, value, literal in find_date_spans(text)]


def find_date_spans(text: str) -> list[tuple[int, int, date, str]]:
    """:func:`find_dates` with the position of each literal in ``text``, in reading order."""
    found: list[tuple[int, int, date, str]] = []
    taken: list[tuple[int, int]] = []
    for pattern, kind in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < e and s < end for s, e in taken):
                continue
            a, b, c = match.group(1), match.group(2), match.group(3)
            if kind == "ymd":
                value = _build(int(a), int(b), int(c))
            elif kind == "dmy":
                value = _build(int(c), int(b), int(a))
            elif kind == "d_month_y":
                value = _build(int(c), _MONTHS[b.lower()], int(a))
            else:
                value = _build(int(c), _MONTHS[a.lower()], int(b))
            if value is not None:
                found.append((start, end, value, match.group(0)))
                taken.append((start, end))
    return sorted(found, key=lambda x: x[0])


def parse_date_value(value: object) -> date | None:
    """A field value that is exactly one date (ISO, dd/mm/aaaa or written month), else None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 60:
        return None
    dates = find_dates(text)
    if len(dates) != 1:
        return None
    return dates[0][0]


_CURRENCY_CODES = ("CLP", "USD", "EUR", "GBP", "UF", "UTM", "MXN", "ARS", "PEN", "COP", "BRL")
_CODE_ALT = "|".join(_CURRENCY_CODES)
_SYMBOLS = {"€": "EUR", "£": "GBP", "US$": "USD"}
_AMOUNT_TEXT = re.compile(
    rf"^\s*(?P<pre>{_CODE_ALT}|US\$|\$|€|£)?\s*(?P<num>-?\d[\d.,\s]*?)\s*(?P<post>{_CODE_ALT})?\s*$",
    re.IGNORECASE,
)
_CODE_IN_TEXT = re.compile(rf"(?<![A-Za-z])({_CODE_ALT})(?![A-Za-z])|(US\$|€|£)")


def parse_amount(value: object) -> tuple[Decimal, str | None] | None:
    """A numeric field value (or money-shaped text such as "$ 1.250.000" or "1.250,50 CLP").

    Returns the number and the currency written next to it, if any. Text with words around the
    number ("30 días") is not an amount.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value)), None
        except InvalidOperation:
            return None
    if not isinstance(value, str) or len(value) > 40:
        return None
    match = _AMOUNT_TEXT.match(value)
    if not match:
        return None
    number = _normalize_number(match.group("num").replace(" ", ""))
    if number is None:
        return None
    marker = (match.group("pre") or match.group("post") or "").upper()
    currency = _SYMBOLS.get(marker, marker if marker in _CURRENCY_CODES else None)
    if marker == "$":
        currency = "$"
    return number, currency


def _normalize_number(token: str) -> Decimal | None:
    if not token or not re.fullmatch(r"-?\d[\d.,]*", token):
        return None
    if "." in token and "," in token:
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "." in token and re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", token):
        token = token.replace(".", "")
    elif "," in token and re.fullmatch(r"-?\d{1,3}(?:,\d{3})+", token):
        token = token.replace(",", "")
    elif "," in token:
        token = token.replace(",", ".")
    try:
        return Decimal(token)
    except InvalidOperation:
        return None


def currency_in_text(text: str | None) -> str | None:
    """The first currency code or unambiguous symbol written in ``text`` (a literal fragment)."""
    if not text:
        return None
    match = _CODE_IN_TEXT.search(text)
    if not match:
        return None
    if match.group(1):
        return match.group(1).upper()
    return _SYMBOLS.get(match.group(2))


def normalize_currency(value: object) -> str | None:
    """A ``currency`` field's value reduced to a known code, or None if it is not one."""
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    if text in _CURRENCY_CODES:
        return text
    if text in ("$", "PESOS", "PESO CHILENO", "PESOS CHILENOS"):
        return "CLP" if text != "$" else "$"
    return _SYMBOLS.get(text)


def format_amount(value: Decimal) -> str:
    """Chilean formatting: thousands with ".", decimals with "," (1.250.000,5)."""
    sign = "-" if value < 0 else ""
    quantized = abs(value).normalize()
    text = format(quantized, "f")
    whole, _, frac = text.partition(".")
    groups: list[str] = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    out = ".".join(groups)
    if frac:
        out += "," + frac
    return sign + out
