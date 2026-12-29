"""The one reader of amounts and dates (``app.values``) and the callers that use it.

Before this module each caller had its own reader and they disagreed on the same text ("12,500" was
12.5 for the search index and 12500 for reports, the assistant and clause comparison). The cases
below pin the Chilean-first reading and check that every caller now gives the same answer.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app import clause_compare, field_index, timeline, values
from app.agent import tools
from app.reports import parsing

# ------------------------------------------------------------------------------------------ amounts


@pytest.mark.parametrize(
    ("raw", "number", "currency"),
    [
        (15000, "15000", None),
        (12.5, "12.5", None),
        (Decimal("7.25"), "7.25", None),
        ("$ 1.234.567", "1234567", "$"),
        ("$1.234.567", "1234567", "$"),
        ("12.500", "12500", None),
        ("12,5", "12.5", None),
        ("1.234,56", "1234.56", None),
        ("USD 1,234.56", "1234.56", "USD"),
        ("US$ 1.500,50", "1500.50", "USD"),
        ("USD 12,500", "12500", "USD"),  # dollars, euros and pounds group thousands with a comma
        ("US$ 1,234,567", "1234567", "USD"),
        ("12,500 EUR", "12500", "EUR"),
        ("£ 3,000", "3000", "GBP"),
        ("USD 12,5", "12.5", "USD"),  # not a group of three: still a decimal comma
        ("CLP 12,500", "12.5", "CLP"),  # pesos keep the Chilean reading
        ("$ 12,500", "12.5", "$"),
        ("UF 1.234,56", "1234.56", "UF"),
        ("1.234,56 UF", "1234.56", "UF"),
        ("CLP 1.250.000", "1250000", "CLP"),
        ("1.250,50 CLP", "1250.50", "CLP"),
        ("$ 1.234 CLP", "1234", "CLP"),
        ("€ 12,5", "12.5", "EUR"),
        ("1.000 EUR", "1000", "EUR"),
        ("3.000 pesos", "3000", "CLP"),
        ("1.500 dólares", "1500", "USD"),
        ("-12,5", "-12.5", None),
        ("$ -1.234", "-1234", "$"),
        ("-$ 1.234", "-1234", "$"),
        ("(1.234)", "-1234", None),
        ("($ 1.234.567)", "-1234567", "$"),
        ("$ (1.234.567)", "-1234567", "$"),
        ("$ 15.000.-", "15000", "$"),
        ("1 234 567", "1234567", None),
        ("1\u00a0234\u00a0567,50", "1234567.50", None),
        ("0.234", "0.234", None),
        ("000.123", "0.123", None),  # a group of thousands never starts with a zero
        ("1234.567", "1234.567", None),
        ("12,500", "12.5", None),
        ("1,234,567", "1234567", None),
        ("+42", "42", None),
    ],
)
def test_read_amount_reads_chilean_first(raw: Any, number: str, currency: str | None) -> None:
    amount = values.read_amount(raw)
    assert amount is not None, raw
    assert amount.number == Decimal(number) and amount.currency == currency


@pytest.mark.parametrize(
    "raw",
    [
        None, True, False, [1, 2], {"a": 1}, float("nan"), float("inf"), "", "   ", "abc", "30 días",
        "12345678-5",  # a RUT
        "2026-01-15", "15.01.2026", "15/01/2026",  # dates
        "1.23.4", "1.2,3", "1.2.3,4,5", "1,23,456", "1.234.56", "12 34",  # broken grouping
        "1.234,5,6", "5.", ".5", "1-2", "10 a 20",
        "USD 1.000 EUR",  # two currencies
        "-(1.234)", "--5",  # two signs
        "x" * 80,
    ],
)
def test_read_amount_refuses_what_is_not_one_amount(raw: Any) -> None:
    assert values.read_amount(raw) is None


def test_read_number_is_the_bare_number_reader() -> None:
    assert values.read_number("1.000") == Decimal(1000)
    assert values.read_number("-1.234,5") == Decimal("-1234.5")
    assert values.read_number("$ 1.000") is None  # a currency is not part of a bare number
    assert values.read_number("1.2,3") is None


# -------------------------------------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2025-03-03", date(2025, 3, 3)),
        ("2025-03-03T10:30:00Z", date(2025, 3, 3)),
        ("2025-03-03T10:30:00.123456-03:00", date(2025, 3, 3)),
        ("03-03-2025", date(2025, 3, 3)),
        ("3/3/2025", date(2025, 3, 3)),
        ("03.03.2025", date(2025, 3, 3)),
        ("3 de marzo de 2025", date(2025, 3, 3)),
        ("3 de Marzo del 2025", date(2025, 3, 3)),
        ("1º de marzo de 2025", date(2025, 3, 1)),
        ("3 mar. 2025", date(2025, 3, 3)),
        ("March 3, 2025", date(2025, 3, 3)),
        ("marzo 3, 2025", date(2025, 3, 3)),
        (date(2025, 3, 3), date(2025, 3, 3)),
        (datetime(2025, 3, 3, 10, 30, tzinfo=UTC), date(2025, 3, 3)),
    ],
)
def test_read_date_reads_day_first_and_month_names(raw: Any, expected: date) -> None:
    assert values.read_date(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None, 20250303, 3.3, "", "marzo de 2025", "3 de marzo", "03/03/25", "31/02/2025", "2025-3-3",
        "03/03-2025", "Santiago, 03/03/2025", "2025-03-03 y 2025-04-03", "0025-01-01", "03/03/2300",
        "2025-03-03 hasta el viernes", "x" * 200,
    ],
)
def test_read_date_refuses_incomplete_or_embedded_dates(raw: Any) -> None:
    assert values.read_date(raw) is None


# ------------------------------------------------------------- every caller gives the same answer


def _callers_amount(raw: str) -> dict[str, Any]:
    reported = parsing.parse_amount(raw)
    return {
        "field_index": field_index.parse_number(raw),
        "reports": None if reported is None else float(reported[0]),
        "agent": tools._parse_amount(raw),
        "clause_compare": float(clause_compare.parse_number(raw)),
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Readers that disagreed before this change (see the table in the pull request).
        ("12,500", 12.5),  # was 12500 in reports, the assistant and clause comparison
        ("0.234", 0.234),  # was 234 in reports and clause comparison
        ("1,2345", 1.2345),  # was 12345 in the assistant
        ("1234.567", 1234.567),  # was refused by the search index and 1234567 in clause comparison
        # Readers that already agreed.
        ("1.234.567", 1234567.0),
        ("1.234", 1234.0),
        ("1.234,56", 1234.56),
        ("1,234.56", 1234.56),
        ("12.5", 12.5),
        ("12,50", 12.5),
    ],
)
def test_every_caller_reads_a_bare_number_the_same_way(raw: str, expected: float) -> None:
    assert set(_callers_amount(raw).values()) == {expected}


@pytest.mark.parametrize("raw", ["1.23.4", "1.2,3"])
def test_broken_grouping_is_refused_by_every_caller(raw: str) -> None:
    # Clause comparison keeps the literal when it cannot read the number; the others say None.
    assert field_index.parse_number(raw) is None
    assert parsing.parse_amount(raw) is None
    assert tools._parse_amount(raw) is None
    assert clause_compare.parse_number(raw) == raw


def test_parentheses_are_a_negative_amount_for_every_caller() -> None:
    assert field_index.parse_number("($ 1.234)") == -1234.0
    assert parsing.parse_amount("($ 1.234)") == (Decimal(-1234), "$")
    assert tools._parse_amount("($ 1.234)") == -1234.0  # was +1234


def test_amount_with_words_around_it_is_not_an_amount() -> None:
    # The assistant used to take the first number found anywhere in the value.
    assert tools._parse_amount("Total: 1.250.000") is None
    assert tools._parse_amount("1.250.000 pesos") == 1250000.0


def test_search_index_keeps_only_chilean_pesos() -> None:
    assert field_index.parse_number("3.000 pesos") == 3000.0
    assert field_index.parse_number("$ 15.000.-") == 15000.0
    assert field_index.parse_number("1.500 dólares") is None
    assert field_index.parse_number("UF 1.234,56") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("3 de marzo de 2025", date(2025, 3, 3)),  # was refused by the search index
        ("1° de marzo de 2025", date(2025, 3, 1)),
        ("March 3, 2025", date(2025, 3, 3)),  # was refused by the timeline and the search index
        ("2025-03-03T10:30:00Z", date(2025, 3, 3)),
    ],
)
def test_every_caller_reads_a_date_the_same_way(raw: str, expected: date) -> None:
    assert field_index.parse_date(raw) == expected
    assert timeline.parse_date(raw) == expected
    assert parsing.parse_date_value(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "Vence el 03/03/2025",  # was read by reports
        "2025-03-03 hasta el viernes",  # was read by the search index
        "2025-3-3",  # was read by the search index
        "03/03-2025",  # was read by the search index and reports
        "03/03/2200",  # was read by the search index and reports
    ],
)
def test_every_caller_refuses_the_same_non_dates(raw: str) -> None:
    assert field_index.parse_date(raw) is None
    assert timeline.parse_date(raw) is None
    assert parsing.parse_date_value(raw) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("El precio es USD 12,500 al año.", "USD 12500"),
        ("Se paga US$ 1,500 al inicio.", "USD 1500"),
        ("Un total de 12,500 dólares.", "USD 12500"),
        ("Pagará USD 12,5 por hora.", "USD 12.5"),
        ("Pagará $ 12,500 en total.", "$ 12.5"),
        ("Pagará CLP 1.250.000.", "CLP 1250000"),
    ],
)
def test_clause_comparison_reads_amounts_with_their_currency(text: str, expected: str) -> None:
    """QA #267: clause comparison read the number apart from its currency, so "USD 12,500" became 12.5 while
    every other reader of amounts takes it as 12500 (and "USD 12,500" against "USD 12.500" looked changed)."""
    amounts = [kv.norm for kv in clause_compare.extract_key_values(text) if kv.kind == "monto"]
    assert amounts == [expected]


def test_clause_comparison_sees_the_same_dollar_amount_written_two_ways() -> None:
    first = [kv.norm for kv in clause_compare.extract_key_values("Monto: USD 12,500.") if kv.kind == "monto"]
    second = [kv.norm for kv in clause_compare.extract_key_values("Monto: USD 12.500.") if kv.kind == "monto"]
    assert first == second == ["USD 12500"]


@pytest.mark.parametrize("text", ["Vence el 15 ſep 2026.", "Firmado el ſeptiembre 3, 2026."])
def test_report_date_scan_skips_a_month_that_only_folds_to_one(text: str) -> None:
    """Seguridad #267: IGNORECASE matched "ſ" (long s) as "s", the month table had no such key and the scan
    raised KeyError, failing reports and the legal module on a document with that character."""
    assert parsing.find_dates(text) == []


@pytest.mark.parametrize("raw", ["3 ſep 2025", "ſeptiembre 3, 2025", "3 de ｍａｒｚｏ de 2025", "3 abrİl 2025"])
def test_a_month_that_only_folds_to_one_is_no_date_anywhere(raw: str) -> None:
    """QA #149: ``read_date`` folded "ſ" (long s) to "s" and full-width letters to ASCII, so it took "3 ſep 2025"
    as a date while the report's date scan skips it. Only case and the usual accents are folded now."""
    assert values.read_date(raw) is None
    assert field_index.parse_date(raw) is None
    assert timeline.parse_date(raw) is None
    assert parsing.parse_date_value(raw) is None
    assert parsing.find_dates(f"Vence el {raw}.") == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("3 de SEPTIEMBRE del año 2025", date(2025, 9, 3)),
        ("3 de marzo del AÑO 2025", date(2025, 3, 3)),
        ("3 de marzo del an\u0303o 2025", date(2025, 3, 3)),  # "año" with a combining tilde
        ("15 Sep. 2025", date(2025, 9, 15)),
        ("1º de marzo de 2025", date(2025, 3, 1)),
    ],
)
def test_case_and_usual_accents_are_still_folded(raw: str, expected: date) -> None:
    assert values.read_date(raw) == expected


def test_month_number_ignores_case_only() -> None:
    assert values.month_number("Marzo") == 3 and values.month_number("SEPT") == 9
    assert values.month_number("ſep") is None and values.month_number("ｍａｒｚｏ") is None


@pytest.mark.parametrize(
    ("pages", "iso", "ambiguous"),
    [
        (["Emitida el 3 de marzo de 2025."], "2025-03-03", False),
        (["Effective as of Sept 1, 2025."], "2025-09-01", False),
        (["Fecha: 03/04/2025"], "2025-04-03", True),
    ],
)
def test_provenance_reads_page_dates_with_the_shared_month_names(pages: list[str], iso: str, ambiguous: bool) -> None:
    from app.provenance import NORMALIZED, locate

    found = locate(iso, pages)
    assert (found.status, found.ambiguous_date) == (NORMALIZED, ambiguous)


@pytest.mark.parametrize("page", ["Emitida el 3 ſep 2025.", "Emitida el 31/02/2025.", "Emitida el 3 de marzo de 0025."])
def test_provenance_finds_no_date_the_shared_reader_refuses(page: str) -> None:
    from app.provenance import NOT_FOUND, locate

    assert locate("2025-09-03", [page]).status == NOT_FOUND
    assert locate("0025-03-03", [page]).status == NOT_FOUND


def test_legal_scan_reads_dates_through_the_shared_reader() -> None:
    from app import legal_cl

    found = [d for _, _, d in legal_cl.find_dates("Santiago, quince de setiembre de dos mil veinticinco. 31/02/2025")]
    assert found == [date(2025, 9, 15)]
    assert legal_cl.find_dates("Santiago, 3 de ſeptiembre de 2025.") == []
