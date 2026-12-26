"""One table, four file formats (CSV, XLSX, DOCX, PDF) for the advanced exports (M16).

Every exported value is untrusted (file names, tags and extracted text come from documents and users),
so each cell goes through the same steps before it is written:

1. characters XML 1.0 forbids (``\\x00``-``\\x08``, ``\\x0b``, ``\\x0c``, ``\\x0e``-``\\x1f``, lone
   surrogates ``\\ud800``-``\\udfff`` and the non-characters ``\\ufffe``/``\\uffff``) are removed.
   This happens *before* step 2: removing them afterwards would turn ``"\\x01=HYPERLINK(...)"`` back
   into a formula;
2. in the spreadsheet formats a value that a spreadsheet would read as a formula (it starts, after any
   blanks, with ``=``, ``+``, ``-``, ``@``, a tab or a line break) is prefixed with ``'``;
3. text is always written as text: an XLSX string cell is never a formula, and dicts and lists are
   written as JSON text.

DOCX and PDF reuse the dependency-free writers of :mod:`app.report_render`, which escape the text for
XML and PDF strings. A ``notice`` (for example that the export was truncated) is written into the file
itself: last row of a CSV or XLSX, a paragraph before the table of a DOCX or PDF.

Size: CSV and XLSX are written in one pass (XLSX in openpyxl's write-only mode, so 5000 rows take a
fraction of a second). DOCX and PDF lay every row out and cost far more per row, so they hold at most
``MAX_RENDERED_ROWS`` rows: a longer table is cut there, with a notice in the file and the
``X-Export-Truncated``/``X-Export-Rows`` headers.
"""

import csv
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

from fastapi.responses import Response

from app import report_render
from app.api_support import XML_ILLEGAL_PATTERN, content_disposition, sanitize_filename

ExportFormat = Literal["csv", "xlsx", "docx", "pdf"]
FORMATS: tuple[ExportFormat, ...] = ("csv", "xlsx", "docx", "pdf")
FORMAT_PATTERN = "^(csv|xlsx|docx|pdf)$"
MEDIA_TYPES: dict[str, str] = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}
# Every character XML 1.0 forbids: the set of api_support.neutralize_formula, wider than openpyxl's own
# ILLEGAL_CHARACTERS_RE (which lets U+FFFE/U+FFFF and lone surrogates through and so breaks the XLSX).
ILLEGAL_CHARACTERS_RE = re.compile(XML_ILLEGAL_PATTERN)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
MAX_DOC_CELL_CHARS = 1200  # a DOCX/PDF cell; CSV/XLSX keep the whole value
_XLSX_CELL_LIMIT = 32767  # Excel refuses longer cells
RENDERED_FORMATS: tuple[ExportFormat, ...] = ("docx", "pdf")
# DOCX/PDF lay out every row (5000 long rows took 9.5-14 s as PDF): at most this many rows per file.
MAX_RENDERED_ROWS = 1000


def row_limit(fmt: str, spreadsheet_limit: int) -> int:
    """How many rows an export of ``fmt`` may hold: ``spreadsheet_limit`` for CSV/XLSX, at most
    ``MAX_RENDERED_ROWS`` for DOCX/PDF."""
    return min(spreadsheet_limit, MAX_RENDERED_ROWS) if fmt in RENDERED_FORMATS else spreadsheet_limit


@dataclass(frozen=True)
class ExportFile:
    content: bytes
    media_type: str
    filename: str
    headers: dict[str, str] = field(default_factory=dict)


def clean_text(value: str) -> str:
    """``value`` without the characters XML 1.0 (and so XLSX and DOCX) cannot hold."""
    return ILLEGAL_CHARACTERS_RE.sub("", value)


def neutralize(value: str) -> str:
    """Text a spreadsheet will never evaluate: a formula-like value gets a leading ``'``."""
    if value.startswith(_FORMULA_PREFIXES) or value.lstrip(" \u00a0").startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _as_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def spreadsheet_cell(value: object) -> object:
    """A CSV/XLSX cell: numbers and booleans as they are, anything else as cleaned, neutralized text."""
    if value is None:
        return None
    if isinstance(value, (bool, int, float)):
        return value
    return neutralize(clean_text(_as_text(value)))


def document_cell(value: object) -> str:
    """A DOCX/PDF cell: cleaned text, clipped to a readable length."""
    if isinstance(value, bool):
        return "Sí" if value else "No"
    text = clean_text(_as_text(value))
    return text if len(text) <= MAX_DOC_CELL_CHARS else text[:MAX_DOC_CELL_CHARS].rstrip() + " […]"


def _csv(columns: Sequence[str], rows: Sequence[Sequence[object]], notice: str | None) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([spreadsheet_cell(c) for c in columns])
    writer.writerows([spreadsheet_cell(v) for v in row] for row in rows)
    if notice:
        writer.writerow([spreadsheet_cell(f"# {notice}")])
    return out.getvalue().encode("utf-8")


def _xlsx(columns: Sequence[str], rows: Sequence[Sequence[object]], title: str, notice: str | None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    # Write-only mode streams the rows: no sheet[max_row] lookup per row (that made 5000 rows take ~8 s).
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(re.sub(r"[\[\]:*?/\\]", "", clean_text(title))[:31] or "Datos")

    def put(values: Sequence[object]) -> None:
        cells: list[object] = []
        for value in values:
            cell = spreadsheet_cell(value)
            if isinstance(cell, str):
                text = WriteOnlyCell(sheet, value=cell[:_XLSX_CELL_LIMIT])
                text.data_type = "s"  # text stays text, whatever it looks like
                cells.append(text)
            else:
                cells.append(cell)
        sheet.append(cells)

    put(columns)
    for row in rows:
        put(row)
    if notice:
        put([f"# {notice}"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _blocks(
    columns: Sequence[str],
    rows: Sequence[Sequence[object]],
    title: str,
    notice: str | None,
    details: Sequence[str],
    widths: Sequence[float] | None,
) -> list[report_render.Block]:
    if widths is None or len(widths) != len(columns):
        widths = [1 / len(columns)] * len(columns)
    total = sum(widths)
    table = report_render.Table(
        headers=[document_cell(c) for c in columns],
        widths=[w / total for w in widths],
        rows=[[document_cell(v) for v in row] for row in rows],
    )
    blocks = [report_render.Block("title", document_cell(title))]
    blocks += [report_render.Block("paragraph", document_cell(line)) for line in details if line]
    if notice:
        blocks.append(report_render.Block("paragraph", document_cell(f"Aviso: {notice}")))
    if rows:
        blocks.append(report_render.Block("table", table=table))
    else:
        blocks.append(report_render.Block("paragraph", "Sin filas para exportar con estos criterios."))
    return blocks


def export_table(
    rows: Sequence[Sequence[object]],
    columns: Sequence[str],
    fmt: str,
    title: str,
    notice: str | None = None,
    *,
    filename: str = "export",
    details: Sequence[str] = (),
    widths: Sequence[float] | None = None,
) -> ExportFile:
    """Render ``rows`` (one value per column) as ``fmt``; ``filename`` is the name without extension."""
    if fmt not in FORMATS:
        raise ValueError(f"unsupported export format: {fmt}")
    if not columns:
        raise ValueError("an export needs at least one column")
    headers: dict[str, str] = {}
    if fmt in RENDERED_FORMATS and len(rows) > MAX_RENDERED_ROWS:
        rows = rows[:MAX_RENDERED_ROWS]
        cut = (
            f"El {fmt.upper()} muestra solo las primeras {MAX_RENDERED_ROWS} filas; "
            "exporta en CSV o XLSX para obtener todas."
        )
        notice = f"{notice} {cut}" if notice else cut
        headers = {"X-Export-Truncated": "true", "X-Export-Rows": str(len(rows))}
    if fmt == "csv":
        content = _csv(columns, rows, notice)
    elif fmt == "xlsx":
        content = _xlsx(columns, rows, title, notice)
    else:
        blocks = _blocks(columns, rows, title, notice, details, widths)
        render = report_render.render_docx if fmt == "docx" else report_render.render_pdf
        content = render(blocks, title=document_cell(title))
    return ExportFile(content, MEDIA_TYPES[fmt], export_filename(filename, fmt), headers)


def export_filename(stem: str, fmt: str) -> str:
    """A harmless download name: no path, no control characters, the format's own extension."""
    base = clean_text(stem).replace("\\", "/").rsplit("/", 1)[-1]
    base = re.sub(r"\s+", " ", base).strip(" .")[:120] or "export"
    return sanitize_filename(f"{base}.{fmt}")


def export_response(file: ExportFile, extra_headers: Mapping[str, str] | None = None) -> Response:
    """The download response: RFC 6266/5987 Content-Disposition, no caching, no type sniffing."""
    headers = {
        "Content-Disposition": content_disposition(file.filename),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        **file.headers,
        **(extra_headers or {}),
    }
    return Response(file.content, media_type=file.media_type, headers=headers)
