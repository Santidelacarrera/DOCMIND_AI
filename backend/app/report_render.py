"""DOCX and PDF rendering of document comparison reports, with no third-party writer.

A report is first turned into a list of neutral blocks (title, heading, paragraph, table); one renderer
writes them as an OOXML word-processing package and another as a PDF with the standard Helvetica fonts in
WinAnsiEncoding, so accented letters and ``ñ`` survive. Every piece of text comes from the comparison
report, which quotes the documents literally: it is escaped for XML or for PDF strings and never
interpreted. Output is deterministic (fixed timestamps, no random ids).
"""

import io
import re
import unicodedata
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from xml.sax.saxutils import escape

Style = Literal["", "bold", "del", "ins"]
Segment = tuple[str, Style]
Cell = str | list[Segment]

MAX_CELL_CHARS = 1200
SEVERITY_FILL = {"alta": "F8D7DA", "media": "FFF3CD", "baja": "E7EEF7"}
SEVERITY_LABEL = {"alta": "Alta", "media": "Media", "baja": "Baja"}
STATUS_LABEL = {
    "igual": "Igual",
    "modificada": "Modificada",
    "agregada": "Agregada",
    "eliminada": "Eliminada",
    "different": "Diferente",
    "missing_in_some": "Falta en alguno",
    "identical": "Idéntico",
}


@dataclass
class Table:
    headers: list[str]
    widths: list[float]  # fractions of the usable width
    rows: list[list[Cell]]
    fills: list[list[str | None]] = field(default_factory=list)  # per-cell hex fill, optional


@dataclass
class Block:
    kind: Literal["title", "heading", "paragraph", "table"]
    text: str = ""
    table: Table | None = None


# --------------------------------------------------------------------------- report -> blocks


def _clip(text: Any, limit: int = MAX_CELL_CHARS) -> str:
    value = "" if text is None else str(text)
    return value if len(value) <= limit else value[:limit].rstrip() + " […]"


def _side_text(side: dict[str, Any] | None) -> str:
    if not side:
        return "—"
    pages = f"Pág. {side['page']}" if side["page"] == side["page_end"] else f"Págs. {side['page']}-{side['page_end']}"
    suffix = " […]" if side.get("text_truncated") else ""
    return f"{pages}\n{_clip(side['text'])}{suffix}"


def _diff_segments(item: dict[str, Any], context: int = 8) -> list[Segment]:
    """Reasons, then the word diff with long unchanged runs shortened to ``context`` words each side."""
    segments: list[Segment] = []
    for reason in item.get("reasons", []):
        segments.append((reason + "\n", "bold"))
    ops = item.get("word_diff") or []
    for idx, op in enumerate(ops):
        text = op["text"]
        if op["op"] == "equal":
            words = text.split()
            if len(words) > context * 2:
                head = " ".join(words[:context]) if idx > 0 else ""
                tail = " ".join(words[-context:]) if idx < len(ops) - 1 else ""
                text = " … ".join(part for part in (head, tail) if part) or "…"
            segments.append((text + " ", ""))
        elif op["op"] == "delete":
            segments.append((text + " ", "del"))
        else:
            segments.append((text + " ", "ins"))
    total = 0
    clipped: list[Segment] = []
    for text, style in segments:
        if total + len(text) > MAX_CELL_CHARS:
            clipped.append((text[: max(0, MAX_CELL_CHARS - total)] + " […]", style))
            break
        clipped.append((text, style))
        total += len(text)
    return clipped


def _fmt_value(value: Any) -> str:
    if value is None or value == "":
        return "—"
    return str(value)


def comparison_blocks(report: dict[str, Any]) -> list[Block]:
    """The neutral block list for a comparison report (see ``app.intelligence.compare_documents``)."""
    blocks: list[Block] = [
        Block("title", "Informe de comparación de documentos"),
        Block(
            "paragraph",
            "Generado por DocuMind. Cada diferencia indica la página y el texto literal de cada documento; "
            "los textos se reproducen tal como aparecen en los documentos, sin interpretarlos.",
        ),
    ]
    docs = report.get("documents", [])
    clause_report = report.get("clause_comparison") or {}
    base_id = clause_report.get("base_document_id")
    blocks.append(Block("heading", "Documentos comparados"))
    blocks.append(
        Block(
            "table",
            table=Table(
                ["#", "Documento", "Rol", "ID"],
                [0.05, 0.45, 0.12, 0.38],
                [
                    [str(n), _clip(d["filename"], 200), "Base" if d["document_id"] == base_id else "Comparado", d["document_id"]]
                    for n, d in enumerate(docs, start=1)
                ],
            ),
        )
    )

    severity = report.get("severity_summary") or {}
    clause_counts = (clause_report.get("summary") or {}).get("by_status", {})
    summary = report.get("summary") or {}
    rows: list[list[Cell]] = [
        ["Diferencias de severidad alta", str(severity.get("alta", 0))],
        ["Diferencias de severidad media", str(severity.get("media", 0))],
        ["Diferencias de severidad baja", str(severity.get("baja", 0))],
        ["Cláusulas iguales", str(clause_counts.get("igual", 0))],
        ["Cláusulas modificadas", str(clause_counts.get("modificada", 0))],
        ["Cláusulas agregadas", str(clause_counts.get("agregada", 0))],
        ["Cláusulas eliminadas", str(clause_counts.get("eliminada", 0))],
        ["Campos extraídos con diferencias", str(summary.get("differences_found", 0))],
        ["Contradicciones textuales", str(summary.get("conflicts_found", 0))],
    ]
    fills: list[list[str | None]] = [[SEVERITY_FILL[s], None] for s in ("alta", "media", "baja")]
    blocks.append(Block("heading", "Resumen"))
    blocks.append(Block("table", table=Table(["Indicador", "Cantidad"], [0.7, 0.3], rows, fills)))

    rules = clause_report.get("severity_rules") or {}
    if rules:
        blocks.append(Block("heading", "Criterios de severidad"))
        blocks.append(
            Block(
                "table",
                table=Table(
                    ["Severidad", "Criterio"],
                    [0.15, 0.85],
                    [[SEVERITY_LABEL[k], v] for k, v in rules.items()],
                    [[SEVERITY_FILL[k], None] for k in rules],
                ),
            )
        )

    for comparison in clause_report.get("comparisons", []):
        blocks.append(
            Block("heading", f"Cláusulas: {_clip(comparison['base_filename'], 120)} frente a {_clip(comparison['filename'], 120)}")
        )
        diffs = [c for c in comparison["clauses"] if c["status"] != "igual"]
        same = len(comparison["clauses"]) - len(diffs)
        blocks.append(Block("paragraph", f"{len(diffs)} diferencia(s) por cláusula; {same} cláusula(s) iguales."))
        if not diffs:
            continue
        table_rows: list[list[Cell]] = []
        table_fills: list[list[str | None]] = []
        for item in diffs:
            table_rows.append(
                [
                    SEVERITY_LABEL.get(item["severity"] or "", "—"),
                    STATUS_LABEL.get(item["status"], item["status"]),
                    _clip(item["label"], 200),
                    _side_text(item["base"]),
                    _side_text(item["compared"]),
                    _diff_segments(item) if item["status"] == "modificada" else [(r, "bold") for r in item["reasons"]],
                ]
            )
            table_fills.append([SEVERITY_FILL.get(item["severity"] or ""), None, None, None, None, None])
        blocks.append(
            Block(
                "table",
                table=Table(
                    ["Severidad", "Estado", "Cláusula", "Base (texto literal)", "Comparado (texto literal)", "Cambios y motivo"],
                    [0.08, 0.09, 0.13, 0.25, 0.25, 0.20],
                    table_rows,
                    table_fills,
                ),
            )
        )

    field_rows: list[list[Cell]] = []
    field_fills: list[list[str | None]] = []
    for item in report.get("field_comparisons", []):
        if item.get("status") == "identical":
            continue
        values = "\n".join(
            f"{_clip(v.get('filename'), 120)}: {_clip(_fmt_value(v.get('value')), 300)}"
            + (f" (pág. {v['page']})" if v.get("page") else "")
            for v in item.get("values", [])
        )
        field_rows.append(
            [_clip(item["field"], 120), STATUS_LABEL.get(item["status"], item["status"]), SEVERITY_LABEL.get(item.get("severity") or "", "—"), values]
        )
        field_fills.append([None, None, SEVERITY_FILL.get(item.get("severity") or ""), None])
    blocks.append(Block("heading", "Campos extraídos con diferencias"))
    if field_rows:
        blocks.append(
            Block("table", table=Table(["Campo", "Estado", "Severidad", "Valores por documento"], [0.18, 0.12, 0.1, 0.6], field_rows, field_fills))
        )
    else:
        blocks.append(Block("paragraph", "Sin diferencias entre campos extraídos."))

    conflict_rows: list[list[Cell]] = []
    for conflict in report.get("conflicts", []):
        sources = conflict.get("sources", [])
        cells = [
            f"{_clip(s.get('document'), 120)}, pág. {s.get('page')}\n{_clip(s.get('text'), 600)}" for s in sources[:2]
        ]
        while len(cells) < 2:
            cells.append("—")
        conflict_rows.append(
            [str(conflict.get("kind", "")), SEVERITY_LABEL.get(conflict.get("severity") or "", "—"), cells[0], cells[1]]
        )
    blocks.append(Block("heading", "Contradicciones textuales"))
    if conflict_rows:
        blocks.append(
            Block(
                "table",
                table=Table(
                    ["Tipo", "Severidad", "Fuente 1", "Fuente 2"],
                    [0.12, 0.1, 0.39, 0.39],
                    conflict_rows,
                    [[None, SEVERITY_FILL.get(c.get("severity") or ""), None, None] for c in report.get("conflicts", [])],
                ),
            )
        )
    else:
        blocks.append(Block("paragraph", "No se detectaron contradicciones textuales."))
    return blocks


# --------------------------------------------------------------------------- DOCX



def _xml_allowed(ch: str) -> bool:
    """Characters XML 1.0 accepts (#x9 | #xA | #xD | [#x20-#xD7FF] | [#xE000-#xFFFD] | [#x10000-#x10FFFF]).
    Written as code points, not as a regex character class, so no range can overlap another."""
    code = ord(ch)
    return (
        code in (0x9, 0xA, 0xD)
        or 0x20 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or 0x10000 <= code <= 0x10FFFF
    )


def _xml_clean(text: str) -> str:
    return "".join(ch for ch in text if _xml_allowed(ch))

_FIXED = (2026, 1, 1, 0, 0, 0)
_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_DOCX_CT = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    "</Types>"
)
_DOCX_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
    'Target="docProps/core.xml"/>'
    "</Relationships>"
)
_RUN_PROPS: dict[str, str] = {
    "": "",
    "bold": "<w:b/>",
    "del": '<w:strike/><w:color w:val="B42318"/>',
    "ins": '<w:b/><w:u w:val="single"/><w:color w:val="067647"/>',
}
_TABLE_WIDTH_TWIPS = 14400  # A4 landscape minus margins


def xml_text(text: str) -> str:
    """Text safe inside an XML element: characters XML 1.0 forbids removed, the rest escaped."""
    return escape(_xml_clean(text))


def _runs(segments: Sequence[Segment], size_half_points: int, extra: str = "") -> str:
    out: list[str] = []
    for text, style in segments:
        props = f"<w:rPr>{_RUN_PROPS[style]}{extra}<w:sz w:val=\"{size_half_points}\"/></w:rPr>"
        for n, piece in enumerate(text.split("\n")):
            if n:
                out.append(f"<w:r>{props}<w:br/></w:r>")
            if piece:
                out.append(f'<w:r>{props}<w:t xml:space="preserve">{xml_text(piece)}</w:t></w:r>')
    return "".join(out)


def _paragraph(segments: Sequence[Segment], size: int, *, spacing_after: int = 120, extra: str = "") -> str:
    return f'<w:p><w:pPr><w:spacing w:after="{spacing_after}"/></w:pPr>{_runs(segments, size, extra)}</w:p>'


def _cell_segments(cell: Cell) -> list[Segment]:
    return [(cell, "")] if isinstance(cell, str) else list(cell)


def _docx_table(table: Table) -> str:
    grid = "".join(f'<w:gridCol w:w="{int(w * _TABLE_WIDTH_TWIPS)}"/>' for w in table.widths)
    borders = "".join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="9AA4B2"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    parts = [
        (
            f'<w:tbl><w:tblPr><w:tblW w:w="{_TABLE_WIDTH_TWIPS}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders>'
            f'<w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>{grid}</w:tblGrid>'
        )
    ]

    def cell_xml(content: list[Segment], width: float, fill: str | None) -> str:
        shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>' if fill else ""
        return (
            f'<w:tc><w:tcPr><w:tcW w:w="{int(width * _TABLE_WIDTH_TWIPS)}" w:type="dxa"/>{shade}</w:tcPr>'
            f"{_paragraph(content, 16, spacing_after=0)}</w:tc>"
        )

    header = "".join(cell_xml([(h, "bold")], w, "D9DEE5") for h, w in zip(table.headers, table.widths, strict=True))
    parts.append(f'<w:tr><w:trPr><w:tblHeader/></w:trPr>{header}</w:tr>')
    for r, row in enumerate(table.rows):
        fills = table.fills[r] if r < len(table.fills) else []
        cells = "".join(
            cell_xml(_cell_segments(cell), table.widths[c], fills[c] if c < len(fills) else None)
            for c, cell in enumerate(row)
        )
        parts.append(f"<w:tr>{cells}</w:tr>")
    parts.append("</w:tbl>")
    parts.append(_paragraph([("", "")], 16))
    return "".join(parts)


def render_docx(blocks: Sequence[Block], *, title: str = "Informe de comparación") -> bytes:
    body: list[str] = []
    for block in blocks:
        if block.kind == "title":
            body.append(_paragraph([(block.text, "bold")], 32, spacing_after=200))
        elif block.kind == "heading":
            body.append(_paragraph([(block.text, "bold")], 24, spacing_after=120))
        elif block.kind == "paragraph":
            body.append(_paragraph([(block.text, "")], 20))
        elif block.table is not None:
            body.append(_docx_table(block.table))
    section = (
        '<w:sectPr><w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>'
        '<w:pgMar w:top="720" w:right="720" w:bottom="720" w:left="720" w:header="360" w:footer="360" w:gutter="0"/>'
        "</w:sectPr>"
    )
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {_W}><w:body>'
        f'{"".join(body)}{section}</w:body></w:document>'
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{xml_text(title)}</dc:title><dc:creator>DocuMind</dc:creator></cp:coreProperties>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in (
            ("[Content_Types].xml", _DOCX_CT),
            ("_rels/.rels", _DOCX_RELS),
            ("word/document.xml", document),
            ("docProps/core.xml", core),
        ):
            info = zipfile.ZipInfo(name, _FIXED)
            info.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(info, data.encode("utf-8"))
    return out.getvalue()


# --------------------------------------------------------------------------- PDF

# Advance widths (1/1000 em) of Helvetica and Helvetica-Bold for ASCII 32..126 (Adobe AFM metrics).
_HELV = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
    556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667,
    556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556,
    556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722,
    500, 500, 500, 334, 260, 334, 584,
]
_HELV_BOLD = [
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
    556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722,
    611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556,
    611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778,
    556, 556, 500, 389, 280, 389, 584,
]
_PDF_SUBSTITUTES = {"→": "->", "←": "<-", "≥": ">=", "≤": "<=", "\u00a0": " ", "\t": " "}
_PAGE_W, _PAGE_H = 842.0, 595.0  # A4 landscape
_MARGIN = 36.0
_FOOTER = 22.0
_COLORS = {"": (0.0, 0.0, 0.0), "bold": (0.0, 0.0, 0.0), "del": (0.71, 0.14, 0.09), "ins": (0.02, 0.46, 0.28)}


def pdf_text(text: str) -> str:
    """Text reduced to what WinAnsiEncoding can show: known symbols substituted, the rest replaced by ``?``."""
    text = unicodedata.normalize("NFC", text)
    for src, dst in _PDF_SUBSTITUTES.items():
        text = text.replace(src, dst)
    text = "".join(ch for ch in text if ch == "\n" or unicodedata.category(ch)[0] != "C")
    return text.encode("cp1252", errors="replace").decode("cp1252")


def pdf_string(text: str) -> bytes:
    """A PDF literal string body: cp1252 bytes with ``\\``, ``(`` and ``)`` escaped."""
    raw = pdf_text(text).replace("\n", " ").encode("cp1252", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").replace(b"\r", b" ")


def text_width(text: str, size: float, bold: bool = False) -> float:
    table = _HELV_BOLD if bold else _HELV
    total = 0
    for ch in text:
        code = ord(unicodedata.normalize("NFD", ch)[0]) if ch.strip() else 32
        total += table[code - 32] if 32 <= code <= 126 else 600
    return total * size / 1000.0 * 1.02


Line = list[Segment]


def wrap_segments(segments: Sequence[Segment], width: float, size: float) -> list[Line]:
    """Greedy word wrap of styled segments; ``\\n`` forces a line break; over-long words are split."""
    lines: list[Line] = [[]]
    used = 0.0
    for raw_text, style in segments:
        text = pdf_text(raw_text)
        if style == "del":
            text = f"[-{text.rstrip()}-] " if text.strip() else text
        elif style == "ins":
            text = f"[+{text.rstrip()}+] " if text.strip() else text
        for n, chunk in enumerate(text.split("\n")):
            if n:
                lines.append([])
                used = 0.0
            for word in re.findall(r"\S+\s*", chunk):
                bold = style in ("bold", "ins")
                w = text_width(word, size, bold)
                if used + text_width(word.rstrip(), size, bold) > width and lines[-1]:
                    lines.append([])
                    used = 0.0
                while text_width(word.rstrip(), size, bold) > width:  # split a word wider than the column
                    cut = max(1, int(len(word) * width / max(w, 1.0)) - 1)
                    lines[-1].append((word[:cut], style))
                    lines.append([])
                    word = word[cut:]
                    w = text_width(word, size, bold)
                lines[-1].append((word, style))
                used += w
    return lines if any(lines) else [[]]


class _PdfWriter:
    def __init__(self) -> None:
        self.pages: list[list[bytes]] = []
        self.y = 0.0
        self.new_page()

    @property
    def usable_width(self) -> float:
        return _PAGE_W - 2 * _MARGIN

    def new_page(self) -> None:
        self.pages.append([])
        self.y = _PAGE_H - _MARGIN

    def ensure(self, height: float) -> None:
        if self.y - height < _MARGIN + _FOOTER:
            self.new_page()

    def ops(self, *items: bytes) -> None:
        self.pages[-1].extend(items)

    def draw_line(self, x: float, y: float, line: Line, size: float) -> None:
        parts = [b"BT", f"{x:.2f} {y:.2f} Td".encode()]
        current: tuple[str, tuple[float, float, float]] | None = None
        for text, style in line:
            font = "/F2" if style in ("bold", "ins") else "/F1"
            color = _COLORS[style]
            if current != (font, color):
                parts.append(f"{font} {size:g} Tf {color[0]:g} {color[1]:g} {color[2]:g} rg".encode())
                current = (font, color)
            parts.append(b"(" + pdf_string(text) + b") Tj")
        parts.append(b"ET")
        self.ops(b" ".join(parts))

    def text_block(self, segments: Sequence[Segment], size: float, after: float) -> None:
        leading = size * 1.3
        for line in wrap_segments(segments, self.usable_width, size):
            self.ensure(leading)
            self.y -= leading
            self.draw_line(_MARGIN, self.y + size * 0.25, line, size)
        self.y -= after

    def table(self, table: Table, size: float = 7.5) -> None:
        leading = size * 1.25
        pad = 3.0
        widths = [w * self.usable_width for w in table.widths]
        max_body = _PAGE_H - 2 * _MARGIN - _FOOTER - (leading * 3 + 2 * pad)

        def layout(row: Sequence[Cell], bold: bool) -> list[list[Line]]:
            cells: list[list[Line]] = []
            for cell, width in zip(row, widths, strict=True):
                segs: list[Segment] = (
                    [(c, "bold") for c, _ in _cell_segments(cell)] if bold else _cell_segments(cell)
                )
                cells.append(wrap_segments(segs, width - 2 * pad, size))
            return cells

        def draw_row(cells: list[list[Line]], fills: Sequence[str | None]) -> None:
            n_lines = max(len(c) for c in cells)
            height = n_lines * leading + 2 * pad
            x = _MARGIN
            top = self.y
            for c, (lines, width) in enumerate(zip(cells, widths, strict=True)):
                fill = fills[c] if c < len(fills) else None
                if fill:
                    r, g, b = (int(fill[i:i + 2], 16) / 255 for i in (0, 2, 4))
                    self.ops(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {top - height:.2f} {width:.2f} {height:.2f} re f".encode())
                self.ops(f"0.6 0.64 0.7 RG 0.5 w {x:.2f} {top - height:.2f} {width:.2f} {height:.2f} re S".encode())
                for n, line in enumerate(lines):
                    self.draw_line(x + pad, top - pad - (n + 1) * leading + size * 0.25, line, size)
                x += width
            self.y -= height

        header = layout(table.headers, bold=True)
        header_fills: list[str | None] = ["D9DEE5"] * len(widths)
        header_height = max(len(c) for c in header) * leading + 2 * pad
        self.ensure(header_height + leading + 2 * pad)
        draw_row(header, header_fills)
        for r, row in enumerate(table.rows):
            cells = layout(row, bold=False)
            max_lines = int(max_body // leading)
            for c, lines in enumerate(cells):
                if len(lines) > max_lines:  # a single row never runs past one page
                    cells[c] = [*lines[: max_lines - 1], [("[…]", "")]]
            height = max(len(c) for c in cells) * leading + 2 * pad
            if self.y - height < _MARGIN + _FOOTER:
                self.new_page()
                draw_row(header, header_fills)
            draw_row(cells, table.fills[r] if r < len(table.fills) else [])
        self.y -= 10

    def finish(self, title: str) -> bytes:
        objects: list[bytes] = []

        def add(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        catalog = add(b"")
        pages_id = add(b"")
        regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        total = len(self.pages)
        kids: list[int] = []
        for number, page_ops in enumerate(self.pages, start=1):
            footer = [("Página " + str(number) + " de " + str(total) + "  ·  DocuMind", "")]
            label = b"BT /F1 7 Tf 0.4 0.4 0.4 rg " + f"{_MARGIN:.2f} {_MARGIN - 8:.2f} Td".encode()
            label += b" (" + pdf_string("".join(t for t, _ in footer)) + b") Tj ET"
            stream = zlib.compress(b"\n".join([*page_ops, label]))
            content = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream")
            kids.append(
                add(
                    f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {_PAGE_W:g} {_PAGE_H:g}] "
                    f"/Resources << /Font << /F1 {regular} 0 R /F2 {bold} 0 R >> >> /Contents {content} 0 R >>".encode()
                )
            )
        objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
        objects[pages_id - 1] = (
            f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
        )
        info = add(b"<< /Title (" + pdf_string(title) + b") /Producer (DocuMind) >>")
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


def render_pdf(blocks: Sequence[Block], *, title: str = "Informe de comparación") -> bytes:
    writer = _PdfWriter()
    for block in blocks:
        if block.kind == "title":
            writer.text_block([(block.text, "bold")], 16, 8)
        elif block.kind == "heading":
            writer.ensure(40)
            writer.text_block([(block.text, "bold")], 11, 4)
        elif block.kind == "paragraph":
            writer.text_block([(block.text, "")], 9, 6)
        elif block.table is not None:
            writer.table(block.table)
    return writer.finish(title)
