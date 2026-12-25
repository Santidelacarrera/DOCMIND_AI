"""Minimal PDF writer for reports: several pages, wrapped paragraphs and simple tables.

Standard Type1 fonts (Helvetica, Helvetica-Bold) with WinAnsiEncoding, so Spanish text (tildes,
ñ, ¿, ¡, €) is written as single bytes that every reader maps back correctly. Characters outside
Windows-1252 become "?". Every string is escaped for a PDF literal string (backslash and
parentheses), so document text can never close the string and add operators. Output is
reproducible: no timestamps or random ids.
"""

from __future__ import annotations

import io

from app.reports.model import Paragraph, Report, Table, column_weights

# Landscape A4, in points.
_PAGE_W, _PAGE_H = 842, 595
_MARGIN = 40
_TEXT_W = _PAGE_W - 2 * _MARGIN
_BOTTOM = _MARGIN + 18  # room for the footer
_CELL_PAD = 3
_MAX_CELL_LINES = 25

# Helvetica advance widths (1/1000 em) for ASCII 32..126, from the standard AFM metrics.
_ASCII_WIDTHS = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)
_WIDTHS = {chr(32 + i): w for i, w in enumerate(_ASCII_WIDTHS)}
_WIDTHS.update({
    "á": 556, "é": 556, "í": 278, "ó": 556, "ú": 556, "ü": 556, "ñ": 556,
    "Á": 667, "É": 667, "Í": 278, "Ó": 778, "Ú": 722, "Ü": 722, "Ñ": 722,
    "¿": 611, "¡": 333, "°": 400, "º": 365, "ª": 370, "€": 556, "…": 1000, "·": 278,
    "«": 556, "»": 556, "—": 1000, "–": 556, "“": 333, "”": 333, "‘": 222, "’": 222,
})
_BOLD_FACTOR = 1.1  # Helvetica-Bold is a little wider; over-estimating only wraps earlier


def _encode(text: str) -> bytes:
    raw = text.encode("cp1252", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _width(text: str, size: float, bold: bool = False) -> float:
    units = sum(_WIDTHS.get(ch, 600) for ch in text)
    return units * size / 1000 * (_BOLD_FACTOR if bold else 1.0)


def wrap(text: str, width: float, size: float, bold: bool = False) -> list[str]:
    """Greedy word wrap; a word longer than the line is split by characters."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}" if current else word
            if _width(candidate, size, bold) <= width:
                current = candidate
                continue
            if current:
                lines.append(current)
            current = ""
            while _width(word, size, bold) > width:
                cut = 1
                while cut < len(word) and _width(word[: cut + 1], size, bold) <= width:
                    cut += 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


class _Canvas:
    def __init__(self) -> None:
        self.pages: list[list[bytes]] = []
        self.y = 0.0
        self.new_page()

    def new_page(self) -> None:
        self.pages.append([])
        self.y = _PAGE_H - _MARGIN

    def ensure(self, height: float) -> bool:
        """Start a new page unless ``height`` fits; True when a page was added."""
        if self.y - height < _BOTTOM:
            self.new_page()
            return True
        return False

    def text(self, x: float, y: float, text: str, size: float, bold: bool = False, gray: bool = False) -> None:
        font = b"/F2" if bold else b"/F1"
        color = b"0.35 g " if gray else b"0 g "
        self.pages[-1].append(
            color + b"BT " + font + b" %.2f Tf %.2f %.2f Td (" % (size, x, y) + _encode(text) + b") Tj ET"
        )

    def rect(self, x: float, y: float, w: float, h: float, fill: bool = False) -> None:
        op = b"0.91 0.93 0.95 rg %.2f %.2f %.2f %.2f re f" if fill else b"0.6 G 0.5 w %.2f %.2f %.2f %.2f re S"
        self.pages[-1].append(op % (x, y, w, h))

    def paragraph(self, text: str, size: float = 10, bold: bool = False, gray: bool = False,
                  space_after: float = 4) -> None:
        leading = size * 1.35
        for line in wrap(text, _TEXT_W, size, bold):
            self.ensure(leading)
            self.y -= leading
            self.text(_MARGIN, self.y + size * 0.25, line, size, bold, gray)
        self.y -= space_after

    def table(self, table: Table, size: float = 7.5) -> None:
        labels = [c.label for c in table.columns]
        rows = table.rows()
        weights = column_weights(labels, rows)
        total = sum(weights) or 1
        widths = [_TEXT_W * w / total for w in weights]
        leading = size * 1.3

        def layout(cells: list[str], bold: bool) -> tuple[list[list[str]], float]:
            wrapped = []
            for text, width in zip(cells, widths, strict=True):
                lines = wrap(text, width - 2 * _CELL_PAD, size, bold)
                if len(lines) > _MAX_CELL_LINES:
                    lines = [*lines[: _MAX_CELL_LINES - 1], lines[_MAX_CELL_LINES - 1] + "…"]
                wrapped.append(lines)
            height = max(len(lines) for lines in wrapped) * leading + 2 * _CELL_PAD
            return wrapped, height

        def draw(wrapped: list[list[str]], height: float, bold: bool) -> None:
            x = float(_MARGIN)
            top = self.y
            if bold:
                self.rect(_MARGIN, top - height, _TEXT_W, height, fill=True)
            for lines, width in zip(wrapped, widths, strict=True):
                self.rect(x, top - height, width, height)
                for n, line in enumerate(lines):
                    self.text(x + _CELL_PAD, top - _CELL_PAD - (n + 1) * leading + size * 0.3, line, size, bold)
                x += width
            self.y = top - height

        header, header_h = layout(labels, True)
        self.ensure(header_h + leading * 2)
        draw(header, header_h, True)
        for row in rows:
            wrapped, height = layout(row, False)
            if self.ensure(height):
                draw(header, header_h, True)
            draw(wrapped, height, False)
        self.y -= 8


def render_pdf(report: Report) -> bytes:
    canvas = _Canvas()
    canvas.paragraph(report.title, size=16, bold=True, space_after=6)
    for line in report.header_lines():
        canvas.paragraph(line, size=8.5, gray=True, space_after=1)
    canvas.y -= 4
    canvas.paragraph(report.disclaimer, size=8.5, gray=True, space_after=8)
    if report.notes:
        canvas.paragraph("Notas del usuario (texto libre, no proviene de los documentos)", size=12, bold=True)
        canvas.paragraph(report.notes, size=10, space_after=8)
    for section in report.sections:
        canvas.ensure(60)
        canvas.y -= 6
        canvas.paragraph(section.title, size=12, bold=True)
        for block in section.blocks:
            if isinstance(block, Paragraph):
                canvas.paragraph(block.text)
            else:
                canvas.table(block)
    return _assemble(canvas.pages)


def _assemble(pages: list[list[bytes]]) -> bytes:
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")
    pages_id = add(b"")
    regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    kids: list[int] = []
    count = len(pages)
    for number, ops in enumerate(pages, start=1):
        footer = (
            b"0.35 g BT /F1 7.5 Tf %d %d Td (" % (_MARGIN, _MARGIN)
            + _encode(f"DocuMind · Página {number} de {count}")
            + b") Tj ET"
        )
        stream = b"\n".join([*ops, footer])
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
            f"/Resources << /Font << /F1 {regular} 0 R /F2 {bold} 0 R >> >> /Contents {content} 0 R >>".encode()
        ))
    objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
    refs = " ".join(f"{k} 0 R" for k in kids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{refs}] /Count {len(kids)} >>".encode()
    info = add(b"<< /Producer (DocuMind) >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n")
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()
