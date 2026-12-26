"""XLSX writer for the agent's "generar Excel" step (M8).

Every text cell is cleaned of characters that XML 1.0 cannot hold *before* formula neutralization:
"\\x01=HYPERLINK(...)" would otherwise lose its control character when written and reach the
spreadsheet as a live formula. Cleaning first leaves "=HYPERLINK(...)", which is then neutralized.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import datetime

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from app.api_support import neutralize_formula

MAX_CELL_CHARS = 2000


def safe_cell(value: object) -> object:
    """A value that openpyxl writes as inert data: illegal XML characters removed, then formulas neutralized."""
    if isinstance(value, bool) or value is None:
        return "" if value is None else ("sí" if value else "no")
    if isinstance(value, (int, float)):
        return value
    text = ILLEGAL_CHARACTERS_RE.sub("", str(value))[:MAX_CELL_CHARS]
    return neutralize_formula(text)


def build_xlsx(
    title: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[object]],
    *,
    generated_at: datetime,
    note: str,
) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Resultados"
    ws.append([safe_cell(c) for c in columns])
    for row in rows:
        ws.append([safe_cell(v) for v in row])
    info = wb.create_sheet("Origen")
    info.append(["Título", safe_cell(title)])
    info.append(["Generado (UTC)", generated_at.strftime("%Y-%m-%d %H:%M:%S")])
    info.append(["Filas", len(rows)])
    info.append(["Nota", safe_cell(note)])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
