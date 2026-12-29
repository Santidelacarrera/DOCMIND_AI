"""Deterministic date and amount parsing for reports. Nothing is guessed: what does not parse is
reported as not interpretable, never filled in."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from app import values

_MONTH_ALT = "|".join(sorted(values.MONTHS, key=len, reverse=True))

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
                value = values.build_date(int(a), int(b), int(c))
            elif kind == "dmy":
                value = values.build_date(int(c), int(b), int(a))
            else:
                # IGNORECASE also matches letters that only fold to a month's letters ("ſep" for "sep"); such a
                # text is no month name here, and is skipped instead of failing the report (seguridad #267).
                month = values.MONTHS.get((b if kind == "d_month_y" else a).lower())
                if month is None:
                    continue
                day, year = (int(a), int(c)) if kind == "d_month_y" else (int(b), int(c))
                value = values.build_date(year, month, day)
            if value is not None:
                found.append((start, end, value, match.group(0)))
                taken.append((start, end))
    return sorted(found, key=lambda x: x[0])


def parse_date_value(value: object) -> date | None:
    """A field value that is exactly one date, read by the shared reader (``app.values.read_date``):
    ISO, dd/mm/aaaa (day first) or a written month. A date inside other text is not a date value."""
    if not isinstance(value, str):
        return None
    return values.read_date(value)


_CURRENCY_CODES = values.CURRENCY_CODES
_CODE_ALT = "|".join(_CURRENCY_CODES)
_SYMBOLS = {"€": "EUR", "£": "GBP", "US$": "USD"}
_CODE_IN_TEXT = re.compile(rf"(?<![A-Za-z])({_CODE_ALT})(?![A-Za-z])|(US\$|€|£)")


def parse_amount(value: object) -> tuple[Decimal, str | None] | None:
    """A numeric field value (or money-shaped text such as "$ 1.250.000" or "1.250,50 CLP").

    Read by the shared reader (``app.values.read_amount``, Chilean first). Returns the number and the
    currency written next to it, if any (``"$"`` for a bare dollar sign). Text with words around the
    number ("30 días") is not an amount.
    """
    amount = values.read_amount(value)
    if amount is None:
        return None
    return amount.number, amount.currency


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
