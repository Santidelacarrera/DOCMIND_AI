"""Long texts: e-mail patterns and PII span selection scale linearly, and docx / csv pages never
carry a single line longer than an estimated page (same rule as plain text)."""

import random
import time
from collections.abc import Sequence

import pytest

from app import intelligence
from app.ingestion import docx, formats, pii
from app.ingestion.docxgen import docx_bytes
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
        "user@a.b.c.d.e.f.g.h.i.example.com",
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


# --------------------------------------------------------------------- docx / csv lines
def _longest_line(pages: Sequence[str]) -> int:
    return max(len(line) for p in pages for line in p.split("\n"))


def test_docx_long_line_is_cut_like_plain_text() -> None:
    line = "".join(chr(ord("a") + i % 26) for i in range(PAGE * 4 + 123))
    result = docx.extract_docx(docx_bytes([["Encabezado", line, "Cierre"]]))
    txt = formats.extract_txt(f"Encabezado\n{line}\nCierre".encode())
    assert result.page_basis == "estimated"
    assert result.pages == txt.pages
    assert _longest_line(result.pages) <= PAGE
    assert line in "".join(result.pages).replace("\n", "").replace("Encabezado", "").replace(
        "Cierre", ""
    )


def test_docx_explicit_page_with_long_line_keeps_its_page_and_all_text() -> None:
    line = "b" * (PAGE * 3 + 7)
    result = docx.extract_docx(docx_bytes([["Portada"], [line]]))
    assert result.page_basis == "explicit" and len(result.pages) == 2
    assert _longest_line(result.pages) <= PAGE
    assert result.pages[1].replace("\n", "") == line


def test_csv_long_row_is_cut_and_keeps_all_text() -> None:
    cell = "c" * (PAGE * 3 + 50)
    data = f"id;nota\n1;corta\n2;{cell}\n3;otra\n".encode()
    result = formats.extract_csv(data)
    assert _longest_line(result.pages) <= PAGE
    body = "".join(line for p in result.pages for line in p.split("\n") if line != "id | nota")
    assert "1 | corta" in body and "3 | otra" in body
    assert f"2 | {cell}" in body
    assert all(p.startswith("id | nota") for p in result.pages)


def test_csv_single_long_row_is_cut_and_keeps_all_text() -> None:
    row = ",".join(["d" * 1000] * 10)
    result = formats.extract_csv(row.encode())
    assert _longest_line(result.pages) <= PAGE
    assert "".join(result.pages).replace("\n", "") == " | ".join(["d" * 1000] * 10)


def test_csv_short_rows_are_unchanged() -> None:
    data = b"item;amount;currency\nConsulting;1500;USD\nSupport;500;USD\n"
    result = formats.extract_csv(data)
    assert result.pages == [
        "item | amount | currency\nConsulting | 1500 | USD\nSupport | 500 | USD"
    ]
