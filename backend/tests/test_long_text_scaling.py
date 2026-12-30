"""Long texts: e-mail and amount patterns, entity detection and PII span selection scale
linearly; values in long docx / csv lines stay whole and are masked; the csv header repeated on
later pages is capped; csv files the reader refuses are reported as invalid."""

import csv
import random
import time
import unicodedata
from collections.abc import Sequence

import pytest

from app import clause_compare, intelligence
from app.ingestion import docx, formats, pii
from app.ingestion import text as text_mod
from app.ingestion.docxgen import docx_bytes
from app.ingestion.entities import RuleEntityDetector
from app.ingestion.pii import Span

PAGE = formats.ESTIMATED_PAGE_CHARS
LONG = PAGE * 50
TIME_LIMIT_S = 2.0  # generous on purpose: the check is about the growth, not the machine

LONG_TEXTS = {
    "letters": "a" * LONG,
    "dotted": "a." * (LONG // 2),
    "digits": "1" * LONG,
    "after_at": "x@" + "1." * (LONG // 2),
    "many_at": "a@" * (LONG // 2),
    "mixed": "ab1-." * (LONG // 5),
    "grouped_digits": "123 " * (LONG // 4),
    "grouped_digits_dots": "123." * (LONG // 4),
    "many_labels": ("a@" + "b1." * 35) * (LONG // 107),
}


def _elapsed(fn, *args) -> float:  # type: ignore[no-untyped-def]
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


# --------------------------------------------------------------------- e-mail patterns
@pytest.mark.parametrize("shape", sorted(LONG_TEXTS))
def test_email_pattern_scales_linearly(shape: str) -> None:
    text = LONG_TEXTS[shape]
    assert _elapsed(lambda t: list(pii.EMAIL_PATTERN.finditer(t)), text) < TIME_LIMIT_S


@pytest.mark.parametrize("shape", sorted(LONG_TEXTS))
def test_intelligence_email_pattern_scales_linearly(shape: str) -> None:
    text = LONG_TEXTS[shape]
    assert _elapsed(lambda t: list(intelligence._EMAIL_RE.finditer(t)), text) < TIME_LIMIT_S


@pytest.mark.parametrize("shape", sorted(LONG_TEXTS))
def test_extract_entities_scales_linearly(shape: str) -> None:
    assert _elapsed(intelligence.extract_entities, [LONG_TEXTS[shape]]) < TIME_LIMIT_S


@pytest.mark.parametrize("shape", sorted(LONG_TEXTS))
def test_pii_detect_scales_linearly(shape: str) -> None:
    assert _elapsed(pii.detect, LONG_TEXTS[shape]) < TIME_LIMIT_S


@pytest.mark.parametrize("shape", sorted(LONG_TEXTS))
def test_amount_pattern_scales_linearly(shape: str) -> None:
    text = LONG_TEXTS[shape]
    assert _elapsed(lambda t: list(intelligence._AMOUNT_RE.finditer(t)), text) < TIME_LIMIT_S


@pytest.mark.parametrize("shape", sorted(LONG_TEXTS))
def test_clause_compare_amount_pattern_scales_linearly(shape: str) -> None:
    text = LONG_TEXTS[shape]
    assert _elapsed(lambda t: list(clause_compare._AMOUNT_RE.finditer(t)), text) < TIME_LIMIT_S


@pytest.mark.parametrize("shape", sorted(LONG_TEXTS))
def test_rule_entity_detector_scales_linearly(shape: str) -> None:
    assert _elapsed(RuleEntityDetector().detect, LONG_TEXTS[shape]) < TIME_LIMIT_S


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Total USD 1.500 a pagar", ["USD 1.500"]),
        ("Monto $1,234,567.89 neto", ["$1,234,567.89"]),
        ("Saldo € 12.000,50 al cierre", ["€ 12.000,50"]),
        ("Pago de 1 500 000 CLP en marzo", ["1 500 000 CLP"]),
        ("Ajuste -2.000 EUR aplicado", ["-2.000 EUR"]),
        ("Cuota £99 mensual", ["£99"]),
        ("Valor UF 1.234,56 reajustable", ["UF 1.234,56"]),
        ("Capital 1.234.567.890 usd", ["1.234.567.890 usd"]),
        (
            "Tope $ 123.456.789.012.345.678.901.234.567 fijo",
            ["$ 123.456.789.012.345.678.901.234.567"],
        ),
        ("Dos montos: USD 10 y 20 EUR", ["USD 10", "20 EUR"]),
        ("Sin moneda 1.234.567 ni signo", []),
    ],
)
def test_common_amounts_are_found_as_before(text: str, expected: list[str]) -> None:
    assert [m.group(0) for m in intelligence._AMOUNT_RE.finditer(text)] == expected


def test_email_that_starts_where_another_ends_is_still_found() -> None:
    text = "ana@uno.cl1beto@dos.cl y caro@tres.com-dani@cuatro.org"
    found = [m.group(0) for m in pii.EMAIL_PATTERN.finditer(text)]
    assert found == ["ana@uno.cl", "1beto@dos.cl", "caro@tres.com", "-dani@cuatro.org"]
    assert [m.group(0) for m in intelligence._EMAIL_RE.finditer(text)] == found
    assert pii.PiiMasker().mask(text).counts == {"EMAIL": 4}
    emails = [e["value"] for e in intelligence.extract_entities([text])["emails"]]
    assert emails == found


@pytest.mark.parametrize(
    "address",
    [
        "maria.fernandez@example.org",
        "a@b.co",
        "first+tag@mail.sub.example.travel",
        "x" * 64 + "@example.com",
        "user@" + "d" * 63 + ".com",
        "user@" + ".".join(f"l{i}" for i in range(29)) + ".example.com",
    ],
)
def test_common_addresses_still_match_whole(address: str) -> None:
    match = pii.EMAIL_PATTERN.search(f"escribir a {address} hoy")
    assert match is not None and match.group(0) == address


def test_long_run_before_an_address_still_masks_the_address() -> None:
    text = "a" * LONG + "@example.com"
    result = pii.PiiMasker().mask(text)
    assert result.counts == {"EMAIL": 1}
    assert "@example.com" not in result.text


# --------------------------------------------------------------------- span selection
def _detect_reference(text: str, extra: Sequence[pii.EntityDetector] = ()) -> list[Span]:
    """The previous selection (every candidate against every chosen span), kept as the oracle."""
    candidates: list[tuple[Span, int]] = []
    for rule in pii.RULES:
        for m in rule.pattern.finditer(text):
            value = m.group(0).strip()
            if rule.validate is None or rule.validate(pii.ascii_digits(value)):
                end = m.start() + len(m.group(0).rstrip())
                candidates.append((Span(m.start(), end, rule.kind), rule.priority))
    for detector in extra:
        candidates.extend((s, 5) for s in detector.detect(text))
    candidates.sort(key=lambda c: (-(c[0].end - c[0].start), -c[1], c[0].start))
    chosen: list[Span] = []
    for span, _ in candidates:
        if all(span.end <= o.start or span.start >= o.end for o in chosen):
            chosen.append(span)
    return sorted(chosen, key=lambda s: s.start)


class _FixedSpans:
    deterministic = True

    def __init__(self, spans: list[Span]) -> None:
        self._spans = spans

    def detect(self, text: str) -> list[Span]:
        return list(self._spans)


OVERLAPPING = [
    "Contact maria.fernandez@example.org or +34 612 345 678, IBAN ES91 2100 0418 4502 0005 1332",
    "host 192.168.10.25 and 10.0.0.1.5 card 4111 1111 1111 1111 SSN 078-05-1120",
    "ana@uno.cl1beto@dos.cl 12345678Z X1234567L 12.345.678-5 sk-abcdefghijklmnopqrstuvwx1234",
    "1.1.1.1.1.1.1.1 4111111111111111 +56 9 1234 5678 a@1.2.3.4.com",
]


@pytest.mark.parametrize("text", OVERLAPPING)
def test_span_selection_matches_the_previous_result(text: str) -> None:
    assert pii.detect(text) == _detect_reference(text)


def test_span_selection_matches_the_previous_result_with_ties_and_empty_spans() -> None:
    text = "0123456789" * 5
    extra = _FixedSpans(
        [
            Span(0, 10, "X"),
            Span(5, 15, "X"),
            Span(10, 20, "Y"),
            Span(10, 10, "Z"),
            Span(12, 12, "Z"),
            Span(3, 3, "Z"),
            Span(20, 30, "X"),
            Span(25, 35, "Y"),
            Span(30, 30, "Z"),
            Span(40, 41, "Y"),
        ]
    )
    assert pii.detect(text, [extra]) == _detect_reference(text, [extra])


def test_span_selection_matches_the_previous_result_on_random_spans() -> None:
    rng = random.Random(1234)
    text = "x" * 300
    for _ in range(200):
        spans = []
        for _ in range(rng.randint(0, 40)):
            start = rng.randint(0, 299)
            spans.append(Span(start, min(300, start + rng.randint(0, 25)), rng.choice("ABC")))
        extra = _FixedSpans(spans)
        assert pii.detect(text, [extra]) == _detect_reference(text, [extra])


def test_span_selection_scales_with_many_findings() -> None:
    text = " ".join(f"u{i}@example.com" for i in range(LONG // 20))
    start = time.perf_counter()
    spans = pii.detect(text)
    assert time.perf_counter() - start < TIME_LIMIT_S
    assert len(spans) == LONG // 20


# --------------------------------------------------------------------- values in long lines
EMAIL = "maria.fernandez@example.org"
RUT = "12.345.678-5"
CARD = "4111 1111 1111 1111"


def _line_with_value_at(value: str, position: int = PAGE - 10) -> str:
    # The value starts a few characters before the 3.000th character of the line and ends after it.
    return "x" * position + " " + value + " " + "y" * 50


def _pages_for(fmt: str, line: str) -> list[str]:
    if fmt == "docx":
        return docx.extract_docx(docx_bytes([["Inicio", line, "Fin"]])).pages
    if fmt == "docx_explicit":
        return docx.extract_docx(docx_bytes([["Portada"], [line], ["Cierre"]])).pages
    return formats.extract_csv(f"id;nota\n1;{line}\n2;fin\n".encode()).pages


@pytest.mark.parametrize("fmt", ["docx", "docx_explicit", "csv"])
@pytest.mark.parametrize(
    ("value", "kind"), [(EMAIL, "EMAIL"), (RUT, "CL_RUT"), (CARD, "CREDIT_CARD")]
)
@pytest.mark.parametrize("position", [PAGE - 20, PAGE - 5, PAGE])
def test_value_near_the_3000th_character_stays_whole_and_is_masked(
    fmt: str, value: str, kind: str, position: int
) -> None:
    line = _line_with_value_at(value, position)
    pages = _pages_for(fmt, line)
    holding = [p for p in pages if line in p]
    assert len(holding) == 1
    masked = pii.PiiMasker().mask(holding[0])
    assert masked.counts.get(kind) == 1
    assert value not in masked.text
    for p in pages:
        assert value not in pii.PiiMasker().mask(p).text


def test_docx_long_line_is_kept_whole() -> None:
    line = "".join(chr(ord("a") + i % 26) for i in range(PAGE * 4 + 123))
    result = docx.extract_docx(docx_bytes([["Encabezado", line, "Cierre"]]))
    assert result.page_basis == "estimated"
    assert any(line in p.split("\n") for p in result.pages)


def test_csv_long_row_is_kept_whole() -> None:
    cell = "c" * (PAGE * 3 + 50)
    data = f"id;nota\n1;corta\n2;{cell}\n3;otra\n".encode()
    result = formats.extract_csv(data)
    lines = [line for p in result.pages for line in p.split("\n")]
    assert f"2 | {cell}" in lines
    assert "1 | corta" in lines and "3 | otra" in lines
    assert all(p.startswith("id | nota") for p in result.pages)


def test_csv_short_rows_are_unchanged() -> None:
    data = b"item;amount;currency\nConsulting;1500;USD\nSupport;500;USD\n"
    result = formats.extract_csv(data)
    assert result.pages == [
        "item | amount | currency\nConsulting | 1500 | USD\nSupport | 500 | USD"
    ]


# --------------------------------------------------------------------- csv repeated header
def _long_header(columns: int = 100) -> tuple[str, str]:
    names = [f"columna_{i:03d}_" + "n" * 40 for i in range(columns)]
    return ";".join(names), " | ".join(names)


def _total_chars(pages: Sequence[str]) -> int:
    return sum(len(p) for p in pages)


def test_csv_long_header_with_many_short_rows_stays_bounded() -> None:
    raw_header, header = _long_header()
    assert len(header) > PAGE
    data = (raw_header + "\n" + "\n".join(f"{i};ok" for i in range(5000)) + "\n").encode()
    result = formats.extract_csv(data)
    assert _total_chars(result.pages) <= 3 * len(data)
    # The whole header once, at the top of the first page; later pages start with the cut copy.
    assert result.pages[0].split("\n")[0] == header
    assert sum(p.count(header) for p in result.pages) == 1
    label = formats._repeated_header(header.split(" | "))
    assert label.endswith(formats.CSV_HEADER_CUT_MARK)
    assert len(label) <= formats.CSV_REPEATED_HEADER_CHARS
    assert header.startswith(label.removesuffix(formats.CSV_HEADER_CUT_MARK) + " | ")
    assert all(p.split("\n")[0] == label for p in result.pages[1:])
    rows = [line for p in result.pages for line in p.split("\n") if line.endswith(" | ok")]
    assert rows == [f"{i} | ok" for i in range(5000)]


def test_csv_long_header_with_a_long_row_stays_bounded() -> None:
    raw_header, header = _long_header()
    cell = " ".join("palabra" for _ in range(PAGE))
    data = f"{raw_header}\n1;{cell}\n2;corta\n".encode()
    result = formats.extract_csv(data)
    assert _total_chars(result.pages) <= 3 * len(data)
    lines = [line for p in result.pages for line in p.split("\n")]
    assert lines.count(header) == 1
    assert f"1 | {cell}" in lines and "2 | corta" in lines


def test_csv_medium_header_is_whole_on_the_first_page_and_cut_on_later_ones() -> None:
    names = [f"campo_{i:02d}" for i in range(60)]
    raw_header, header = ";".join(names), " | ".join(names)
    assert formats.CSV_REPEATED_HEADER_CHARS < len(header) <= PAGE
    data = (raw_header + "\n" + "\n".join(f"{i};v" for i in range(300)) + "\n").encode()
    result = formats.extract_csv(data)
    assert result.pages[0].split("\n")[0] == header
    assert len(result.pages) > 1
    label = formats._repeated_header(names)
    assert all(p.split("\n")[0] == label for p in result.pages[1:])
    rows = [line for p in result.pages for line in p.split("\n") if line.endswith(" | v")]
    assert rows == [f"{i} | v" for i in range(300)]


def test_csv_short_header_is_repeated_whole() -> None:
    data = ("id;nota\n" + "\n".join(f"{i};v" for i in range(300)) + "\n").encode()
    result = formats.extract_csv(data)
    assert len(result.pages) > 1
    assert all(p.split("\n")[0] == "id | nota" for p in result.pages)


def test_csv_repeated_header_keeps_whole_columns_only() -> None:
    assert formats._repeated_header(["a" * 300, "b"]) == formats.CSV_HEADER_CUT_MARK.strip()
    cells = ["x" * 90, EMAIL, "z" * 90]
    label = formats._repeated_header(cells)
    assert label == " | ".join(cells[:2]) + formats.CSV_HEADER_CUT_MARK
    assert len(label) <= formats.CSV_REPEATED_HEADER_CHARS


# --------------------------------------------------------------------- csv fields the reader refuses
def test_csv_field_above_the_reader_limit_is_reported_as_invalid() -> None:
    data = ("id;nota\n1;" + "z" * (csv.field_size_limit() + 10) + "\n").encode()
    with pytest.raises(formats.UnsafeFormat) as excinfo:
        formats.extract_csv(data, max_chars=len(data) + 10)
    assert excinfo.value.code == "DOCUMENT_INVALID"


# ------------------------------------------------------------------- txt: cuts keep values whole
FULLWIDTH_RUT = "\uff11\uff12.\uff13\uff14\uff15.\uff16\uff17\uff18-\uff15"


def _txt_line(value: str, position: int, fill: str) -> str:
    # ``position`` filler characters, then the value, then more text: a cut at the 3.000th
    # character of the line would fall inside the value for most positions.
    pad = (fill * position)[:position]
    return pad + " " + value + " " + "y" * 50


@pytest.mark.parametrize("fmt", ["txt", "md"])
@pytest.mark.parametrize(
    ("value", "kind"),
    [(EMAIL, "EMAIL"), (RUT, "CL_RUT"), (CARD, "CREDIT_CARD"), (FULLWIDTH_RUT, "CL_RUT")],
)
@pytest.mark.parametrize("fill", ["x", "ab ", "a,"])
def test_txt_value_around_the_cut_stays_whole_and_is_masked(
    fmt: str, value: str, kind: str, fill: str
) -> None:
    mime = formats.MD_MIME if fmt == "md" else formats.TXT_MIME
    for position in range(PAGE - len(value) - 3, PAGE + 3):
        line = _txt_line(value, position, fill)
        pages = formats.extract_txt(f"Inicio\n{line}\nFin".encode(), mime_type=mime).pages
        holding = [p for p in pages if value in p]
        assert len(holding) == 1, position
        assert pii.PiiMasker().mask(holding[0]).counts.get(kind) == 1, position
        for p in pages:
            assert value not in pii.PiiMasker().mask(p).text, position


@pytest.mark.parametrize("value", [EMAIL, RUT, CARD])
def test_txt_value_with_no_separator_before_it_stays_whole(value: str) -> None:
    # No separator in the 200 characters before the limit: the value still goes whole to a page.
    for position in (PAGE - len(value) // 2, PAGE - 2):
        text = "z" * position + "," + value + "," + "q" * 100
        pages = formats.extract_txt(text.encode()).pages
        assert sum(value in p for p in pages) == 1
        for p in pages:
            assert value not in pii.PiiMasker().mask(p).text


def test_txt_long_line_keeps_every_character() -> None:
    words = [f"w{i}" for i in range(PAGE)]
    line = " ".join(words)
    pages = formats.extract_txt(line.encode()).pages
    assert len(pages) > 1
    assert " ".join(pages).split() == words
    assert all(len(p) <= PAGE for p in pages)


def test_txt_long_line_without_separators_is_cut_at_the_page_size() -> None:
    line = "".join(chr(ord("a") + i % 26) for i in range(PAGE * 4 + 123))
    pages = formats.extract_txt(line.encode()).pages
    assert [len(p) for p in pages] == [PAGE] * 4 + [123]
    assert "".join(pages) == line


@pytest.mark.parametrize(
    "shape",
    ["letters", "dotted", "digits", "many_at", "mixed", "grouped_digits", "many_labels", "accents"],
)
def test_txt_long_line_cut_scales_linearly(shape: str) -> None:
    text = "\u00e1" * LONG if shape == "accents" else LONG_TEXTS[shape]
    assert _elapsed(lambda t: formats.extract_txt(t.encode(), max_chars=len(t)), text) < TIME_LIMIT_S


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        ("4111  1111  1111  1111", "CREDIT_CARD"),
        ("ES91  2100  0418  4502  0005  1332", "IBAN"),
        ("+34  612  345  678", "PHONE"),
        ("4111\t1111\t1111\t1111", "CREDIT_CARD"),
        ("4111\u00a0\u00a01111\u00a01111\u00a01111", "CREDIT_CARD"),
    ],
)
def test_txt_value_with_repeated_spaces_around_the_cut_stays_whole(value: str, kind: str) -> None:
    # Columns in plain text often use two or more spaces (or tabs) between groups of digits.
    for position in range(PAGE - len(value) - 3, PAGE + 3):
        line = "x" * position + " " + value + " " + "y" * 50
        pages = formats.extract_txt(f"Inicio\n{line}\nFin".encode()).pages
        holding = [p for p in pages if value in p]
        assert len(holding) == 1, position
        assert pii.PiiMasker().mask(holding[0]).counts.get(kind) == 1, position


def _normalised_line(line: str) -> str:
    # What normalise() does to one line, without the strip of its ends.
    folded = unicodedata.normalize("NFKC", line).translate(text_mod._INVISIBLE)
    return text_mod._SPACES.sub(" ", text_mod._CONTROL.sub("", folded))


def test_normalised_chars_folds_a_line_as_normalise_does() -> None:
    alphabet = list("ab1 2.-@\tK") + [
        "\u00a0", "\u3000", "\u2009", "\u0301", "\u0327", "\u0316", "e", "\uff11", "\uff0e",
        "\u200b", "\x07", "\u1100", "\u1161", "\u11a8", "\ufb01", "\u00ad", "\u0663", "\u2460",
        "\u3099", "\u304b",
    ]
    rng = random.Random(7)
    for _ in range(20_000):
        line = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30)))
        folded, origin = text_mod.normalised_chars(line)
        assert folded == _normalised_line(line), ascii(line)
        assert len(origin) == len(folded)
        assert list(origin) == sorted(origin)
        assert all(0 <= i < len(line) for i in origin)
        stripped = folded.strip()
        assert stripped == text_mod.normalise(line), ascii(line)


def test_normalised_chars_output_stays_close_to_the_input_length() -> None:
    growing = [
        chr(code)
        for code in range(0x80, 0x30000)
        if len(unicodedata.normalize("NFKC", chr(code))) > text_mod.MAX_FOLD_GROWTH
    ]
    assert growing
    for ch in growing:
        line = "a " + ch * 1_000 + " b"
        folded, origin = text_mod.normalised_chars(line)
        assert len(folded) <= text_mod.MAX_FOLD_GROWTH * len(line)
        assert len(origin) == len(folded)
    line = "".join(growing) * 2_000
    folded, origin = text_mod.normalised_chars(line)
    assert len(folded) <= text_mod.MAX_FOLD_GROWTH * len(line)
    assert _elapsed(lambda t: formats.extract_txt(t.encode(), max_chars=len(t)), line) < TIME_LIMIT_S
