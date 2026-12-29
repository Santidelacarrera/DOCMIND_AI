"""The one reader of amounts and dates written in documents, Chilean first.

Every module that turns an extracted value into a number or a calendar date uses these readers
(``field_index`` for search filters and the financial panel, ``reports``, ``timeline``,
``clause_compare`` and the assistant's tools), so the same text means the same thing everywhere.
Callers that need something else (a float, a currency filter, a canonical string) keep a thin
adapter over :func:`read_amount`, :func:`read_number` and :func:`read_date`.

Amounts
-------
Chilean usage first: "." groups thousands and "," marks decimals.

* ``1.234.567`` and ``12.500`` are thousands; ``12,5`` and ``1.234,56`` have decimals;
* with both separators the last one is the decimal mark (``1,234.56`` is 1234.56);
* a lone comma is always the decimal mark (``12,500`` is 12.5), as in Chile;
* a lone dot is a thousands separator only before exactly three digits and after one to three
  digits that are not ``0`` (``1.234`` is 1234; ``0.234``, ``12.5`` and ``1234.567`` are decimals);
* spaces may group thousands (``1 234 567``);
* a currency may come before or after the number (``$``, ``US$``, ``€``, ``£``, a code such as
  ``CLP``, ``USD`` or ``UF``, or ``pesos``/``dólares``/``euros``); a bare ``$`` is reported as ``"$"``
  because it does not say which dollar or peso it is;
* ``-`` before the number or the currency, or parentheses around either, make it negative;
* the Chilean closing ``.-`` (``$ 15.000.-``) is accepted.

Anything else (badly grouped digits, two currencies, words around the number, a RUT, a date) is not
an amount: nothing is guessed.

Dates
-----
The whole value must be one complete date: ISO ``2025-03-03`` (with an optional time, whose date is
taken as written), day first ``03-03-2025``, ``3/3/2025`` or ``03.03.2025`` (one separator used twice),
``3 de marzo de 2025`` (Spanish or English month names and abbreviations) or ``March 3, 2025``. Numeric
dates are always day first, as in Chile; the provenance check, which must find a value in the page
text, still reports a page date that also reads month first as ``ambiguous_date``. A value without a
day or a year, a two-digit year, an impossible day or a year outside 1900-2199 is not a date. Only case and
the usual Spanish accents are folded: a month written with look-alike characters ("ſep" with a long s,
full-width letters) is not a month, here or in any caller (:func:`month_number`).
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# ------------------------------------------------------------------------------------------ amounts

MAX_AMOUNT_CHARS = 64

CURRENCY_CODES = ("CLP", "USD", "EUR", "GBP", "UF", "UTM", "MXN", "ARS", "PEN", "COP", "BRL")
_CURRENCY_WORDS = {
    "us$": "USD",
    "€": "EUR",
    "£": "GBP",
    "pesos chilenos": "CLP",
    "pesos": "CLP",
    "dolares": "USD",
    "euros": "EUR",
    "$": "$",
}
_MARKER = (
    r"us\$|\$|€|£|"
    + "|".join(code.lower() for code in CURRENCY_CODES)
    + r"|pesos\s+chilenos|pesos|dolares|euros"
)
# A number: digits, with "." and "," anywhere between digits and single spaces only between digits.
_NUM = r"\d(?:[\d.,]|\s(?=\d))*"
_AMOUNT = re.compile(
    rf"(?P<sign1>[-+])?\s*(?P<pre>{_MARKER})?(?![a-z])\s*(?P<sign2>[-+])?\s*"
    rf"(?:\((?P<paren>{_NUM})\)|(?P<num>{_NUM}))"
    rf"(?:[.,]-)?\s*(?P<post>{_MARKER})?"
)


@dataclass(frozen=True)
class Amount:
    """A number and the currency written next to it (``None`` when none was; ``"$"`` for a bare $)."""

    number: Decimal
    currency: str | None


def _fold(text: str) -> str:
    """Lower case without accents."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


_COMMA_THOUSANDS = frozenset({"USD", "EUR", "GBP"})


def _currency(marker: str | None) -> str | None:
    if not marker:
        return None
    marker = " ".join(marker.split())
    return _CURRENCY_WORDS.get(marker, marker.upper())


def _grouped(integer: str, sep: str) -> bool:
    """``integer`` is digits grouped by ``sep`` in threes after a first group of one to three."""
    groups = integer.split(sep)
    return (
        len(groups) > 1
        and 1 <= len(groups[0]) <= 3
        and groups[0].isdigit()
        and all(len(g) == 3 and g.isdigit() for g in groups[1:])
    )


def _digits(text: str) -> str | None:
    """The canonical ``digits[.digits]`` form of an unsigned number token, or None."""
    if " " in text:
        # Spaces group thousands; they cannot mix with another thousands separator.
        whole, mark, fraction = text.rpartition(",") if "," in text else (text, "", "")
        if mark and "." in text:
            return None
        if not mark:
            whole = text
        if "." in whole or "," in whole or not _grouped(whole, " "):
            return None
        text = whole.replace(" ", "") + ("," + fraction if mark else "")
    dots, commas = text.count("."), text.count(",")
    if dots and commas:
        decimal_mark = "." if text.rfind(".") > text.rfind(",") else ","
        thousands = "," if decimal_mark == "." else "."
        if text.count(decimal_mark) > 1:
            return None
        whole, fraction = text.split(decimal_mark)
        if not _grouped(whole, thousands) or not fraction.isdigit():
            return None
        return whole.replace(thousands, "") + "." + fraction
    if commas > 1 or dots > 1:
        sep = "," if commas else "."
        return text.replace(sep, "") if _grouped(text, sep) else None
    if commas == 1:
        whole, fraction = text.split(",")
        return whole + "." + fraction if whole.isdigit() and fraction.isdigit() else None
    if dots == 1:
        whole, fraction = text.split(".")
        if not (whole.isdigit() and fraction.isdigit()):
            return None
        if len(fraction) == 3 and len(whole) <= 3 and not whole.startswith("0"):
            return whole + fraction
        return text
    return text if text.isdigit() else None


def _to_decimal(digits: str, negative: bool) -> Decimal | None:
    try:
        number = Decimal(digits)
    except InvalidOperation:
        return None
    return -number if negative else number


def _digits_in(token: str, currency: str | None) -> str | None:
    """:func:`_digits`, except that amounts in dollars, euros or pounds are written the English way: a
    comma-grouped integer ("12,500", "1,234,567") is thousands there, not a decimal. "USD 12,5" stays 12.5 and
    "USD 1.234,56" keeps the Chilean reading."""
    if currency in _COMMA_THOUSANDS and "." not in token and _grouped(token, ","):
        return token.replace(",", "")
    return _digits(token)


def read_number(text: str, currency: str | None = None) -> Decimal | None:
    """A bare number written Chilean first (``-1.234,5``), with an optional sign; None otherwise.

    ``currency`` is the currency written next to the number, when the caller read it apart (a code such as
    ``USD``, or a word such as ``dólares``): in dollars, euros or pounds a comma-grouped integer is
    thousands (see :func:`_digits_in`)."""
    if not isinstance(text, str):
        return None
    token = " ".join(unicodedata.normalize("NFKC", text).split())
    negative = token.startswith("-")
    token = token.lstrip("+-") if token[:1] in "+-" and token[1:2].isdigit() else token
    if not token or not token[0].isdigit():
        return None
    digits = _digits_in(token, _currency(_fold(currency).strip()) if currency else None)
    return None if digits is None else _to_decimal(digits, negative)


def read_amount(value: object) -> Amount | None:
    """The amount written in ``value`` (a number, or text such as ``"$ 1.234.567"``), or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if isinstance(value, Decimal) and not value.is_finite():
            return None
        return Amount(Decimal(str(value)), None)
    if not isinstance(value, str):
        return None
    text = " ".join(_fold(unicodedata.normalize("NFKC", value)).split())
    if not text or len(text) > MAX_AMOUNT_CHARS:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    match = _AMOUNT.fullmatch(text)
    if not match:
        return None
    signs = [s for s in (match["sign1"], match["sign2"]) if s]
    if len(signs) > 1 or (signs and negative):
        return None
    if match["paren"] is not None:
        if negative or signs:
            return None
        negative = True
    negative = negative or signs == ["-"]
    pre, post = _currency(match["pre"]), _currency(match["post"])
    if pre and post and pre != post:
        if "$" not in (pre, post):
            return None
        pre = post = pre if post == "$" else post  # "$ 1.234 CLP": the code says which one
    currency = pre or post
    digits = _digits_in(match["paren"] if match["paren"] is not None else match["num"], currency)
    if digits is None:
        return None
    number = _to_decimal(digits, negative)
    if number is None:
        return None
    return Amount(number, currency)


# -------------------------------------------------------------------------------------------- dates

MIN_YEAR = 1900  # OCR noise ("0026", "9999") is not a date of a business document
MAX_YEAR = 2199
MAX_DATE_CHARS = 64

MONTHS: dict[str, int] = {}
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
        MONTHS[_name] = _number

_ISO_DATE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})(?:[t ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:z|[+-]\d{2}:?\d{2})?)?"
)
# Day first (Chile): dd-mm-aaaa, dd/mm/aaaa, dd.mm.aaaa, one separator used twice.
_DMY_DATE = re.compile(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4})")
# "15 de marzo de 2026", "1° de marzo de 2026", "15 mar. 2026", "15 de marzo del año 2026".
_WORD_DATE = re.compile(r"(\d{1,2})(?:o|°|º)?\s+(?:de\s+)?([a-z]+)\.?,?\s+(?:del?\s+)?(?:ano\s+)?(\d{4})")
# "March 15, 2026", "marzo 15, 2026".
_MONTH_FIRST_DATE = re.compile(r"([a-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})")


def month_number(name: str) -> int | None:
    """The month a written name or abbreviation stands for (``"Marzo"``, ``"sep"``, ``"December"``), or None.

    Only the case is ignored: a name that becomes a month only after folding unusual characters (``"ſep"``
    with a long s, full-width letters) is not one, as in the report's date scan."""
    return MONTHS.get(name.lower()) if isinstance(name, str) else None


# Accented letters that may appear around a written date ("del año 2026", "Mayo" with an accent typed by
# mistake); every other character is kept as written, so a month name never comes from folding look-alikes.
_DATE_ACCENTS = str.maketrans("áéíóúüàèìòùñ", "aeiouuaeioun")


def _fold_date(text: str) -> str:
    """Lower case, the usual Spanish accents removed (canonical composition first); nothing else folded."""
    return unicodedata.normalize("NFC", text).lower().translate(_DATE_ACCENTS)


def build_date(year: int, month: int, day: int) -> date | None:
    """The date, or None when it does not exist or its year is outside 1900-2199."""
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def read_date(value: object) -> date | None:
    """The one complete calendar date that is the whole of ``value``, or None (see module doc)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    # Only case and the usual accents are folded: "ſep" (long s) or full-width letters are no month here,
    # exactly as in the report's date scan (QA #149). "º" and "°" are kept; the pattern accepts both.
    text = " ".join(_fold_date(value).split())
    if not text or len(text) > MAX_DATE_CHARS:
        return None
    if m := _ISO_DATE.fullmatch(text):
        return build_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m := _DMY_DATE.fullmatch(text):
        return build_date(int(m.group(4)), int(m.group(3)), int(m.group(1)))
    if m := _WORD_DATE.fullmatch(text):
        month = month_number(m.group(2))
        return None if month is None else build_date(int(m.group(3)), month, int(m.group(1)))
    if m := _MONTH_FIRST_DATE.fullmatch(text):
        month = month_number(m.group(1))
        return None if month is None else build_date(int(m.group(3)), month, int(m.group(2)))
    return None
