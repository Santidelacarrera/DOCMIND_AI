"""XLSX writer for the agent's "generar Excel" step (M8).

Every text cell is cleaned of the characters XML 1.0 cannot hold (``api_support.strip_xml_illegal``:
C0 controls, lone surrogates, U+FFFE/U+FFFF) *before* formula neutralization: "\\x01=HYPERLINK(...)"
would otherwise lose its control character when written and reach the spreadsheet as a live formula.
Cleaning first leaves "=HYPERLINK(...)", which is then neutralized. Text cells are written with
``data_type="s"`` (a shared string), so openpyxl never stores one as a formula whatever it starts with.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import datetime

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import Cell
from openpyxl.worksheet._write_only import WriteOnlyWorksheet

from app.api_support import neutralize_formula, strip_xml_illegal

MAX_CELL_CHARS = 2000


def safe_cell(value: object) -> object:
    """A value that openpyxl writes as inert data: illegal XML characters removed, then formulas neutralized."""
    if isinstance(value, bool) or value is None:
        return "" if value is None else ("sí" if value else "no")
    if isinstance(value, (int, float)):
        return value
    text = strip_xml_illegal(str(value))[:MAX_CELL_CHARS]
    return neutralize_formula(text)


def _row(ws: WriteOnlyWorksheet, values: Sequence[object]) -> list[Cell | float | int]:
    cells: list[Cell | float | int] = []
    for raw in values:
        value = safe_cell(raw)
        if isinstance(value, str):
            cell = WriteOnlyCell(ws, value=value)
            cell.data_type = "s"  # text stays text, whatever it looks like
            cells.append(cell)
        elif isinstance(value, (int, float)):
            cells.append(value)
        else:  # safe_cell returns only text and numbers
            raise TypeError("unexpected cell value")
    return cells


def build_xlsx(
    title: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[object]],
    *,
    generated_at: datetime,
    note: str,
) -> bytes:
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Resultados")
    ws.append(_row(ws, columns))
    for row in rows:
        ws.append(_row(ws, row))
    info = wb.create_sheet("Origen")
    info.append(_row(info, ["Título", title]))
    info.append(_row(info, ["Generado (UTC)", generated_at.strftime("%Y-%m-%d %H:%M:%S")]))
    info.append(_row(info, ["Filas", len(rows)]))
    info.append(_row(info, ["Nota", note]))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
