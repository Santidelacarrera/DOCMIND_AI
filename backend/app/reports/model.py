"""The neutral report model every renderer (JSON, DOCX, PDF) reads.

A report is a title, user notes and an ordered list of sections. A section holds paragraphs and
tables; a table row is built from an ``item``: the structured record (document, page, literal
fragment...) that backs it, kept as-is in the JSON output. Every string that comes from a
document or from the user goes through :func:`clean_text` here, so the renderers only receive
printable text; each renderer still escapes it for its own format.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field
from typing import Any

# Longest literal fragment or value a report quotes. Longer text is cut and marked with "…", so a
# fragment stays literal (a prefix of the source) and never silently changes meaning.
MAX_CELL_CHARS = 300
# Most rows a single table renders; the section says how many were left out.
MAX_TABLE_ROWS = 500

_ALLOWED_CONTROL = {"\n", "\t"}


def clean_text(value: object, *, limit: int | None = MAX_CELL_CHARS, keep_newlines: bool = False) -> str:
    """Printable text for any renderer: no control or format characters, bounded length.

    Values that are not strings (numbers, JSON objects from an extraction) are serialized
    deterministically. Unicode format characters (bidi overrides, zero-width joiners) are dropped,
    so a document cannot reorder or hide text in the rendered report.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    elif isinstance(value, bool):
        text = "sí" if value else "no"
    elif isinstance(value, (int, float)):
        text = str(value)
    else:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    out: list[str] = []
    for ch in unicodedata.normalize("NFC", text):
        if ch in _ALLOWED_CONTROL:
            out.append(ch if keep_newlines and ch == "\n" else " ")
            continue
        category = unicodedata.category(ch)
        if category in ("Cc", "Cf", "Cs", "Co", "Cn") or ch in ("\u2028", "\u2029"):
            out.append(" " if category == "Cc" else "")
            continue
        out.append(ch)
    cleaned = "".join(out)
    if not keep_newlines:
        cleaned = " ".join(cleaned.split())
    else:
        cleaned = "\n".join(" ".join(line.split()) for line in cleaned.split("\n")).strip()
    if limit is not None and len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def column_weights(labels: list[str], rows: list[list[str]]) -> list[int]:
    """Relative column widths for the renderers: wide enough for the header's longest word, and
    proportional to the content up to a cap, so one long fragment cannot squeeze the rest."""
    weights = []
    for i, label in enumerate(labels):
        longest_word = max((len(w) for w in label.split()), default=1) + 2
        content = max([len(label)] + [len(r[i]) for r in rows])
        word = min(14, max((len(w) for r in rows for w in r[i].split()), default=0) + 1)
        weights.append(max(6, longest_word, word, min(40, content)))
    return weights


@dataclass
class Column:
    key: str
    label: str


@dataclass
class Table:
    columns: list[Column]
    items: list[dict[str, Any]]
    total_items: int | None = None  # set when the table was cut to MAX_TABLE_ROWS

    def rows(self) -> list[list[str]]:
        return [[clean_text(item.get(c.key)) for c in self.columns] for item in self.items]

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "table",
            "columns": [{"key": c.key, "label": c.label} for c in self.columns],
            "items": self.items,
            "total_items": self.total_items if self.total_items is not None else len(self.items),
            "truncated": self.total_items is not None,
        }


@dataclass
class Paragraph:
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"type": "paragraph", "text": self.text}


Block = Paragraph | Table

NO_DATA = "No hay datos para esta sección en el alcance seleccionado."


@dataclass
class Section:
    id: str
    title: str
    blocks: list[Block] = field(default_factory=list)
    empty: bool = False

    def paragraph(self, text: str) -> None:
        self.blocks.append(Paragraph(text))

    def table(self, columns: list[tuple[str, str]], items: list[dict[str, Any]]) -> None:
        total = len(items)
        cut = items[:MAX_TABLE_ROWS]
        self.blocks.append(
            Table([Column(k, label) for k, label in columns], cut, total if total > MAX_TABLE_ROWS else None)
        )
        if total > MAX_TABLE_ROWS:
            self.paragraph(f"Se muestran las primeras {MAX_TABLE_ROWS} filas de {total}.")

    def mark_empty(self, reason: str = NO_DATA) -> None:
        self.empty = True
        self.blocks = [Paragraph(reason)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "empty": self.empty,
            "blocks": [b.to_dict() for b in self.blocks],
        }


@dataclass
class Report:
    template: str
    template_name: str
    title: str
    notes: str
    generated_at: str
    cutoff_date: str
    scope: dict[str, Any]
    disclaimer: str
    sections: list[Section]

    def to_dict(self) -> dict[str, Any]:
        return {
            "template": self.template,
            "template_name": self.template_name,
            "title": self.title,
            "notes": self.notes,
            "generated_at": self.generated_at,
            "cutoff_date": self.cutoff_date,
            "scope": self.scope,
            "disclaimer": self.disclaimer,
            "sections": [s.to_dict() for s in self.sections],
        }

    def header_lines(self) -> list[str]:
        """The metadata lines every rendered format prints under the title."""
        scope = self.scope
        if scope.get("kind") == "project":
            where = f"Proyecto: {clean_text(scope.get('project_name'))}"
        else:
            where = "Documentos seleccionados"
        lines = [
            f"Plantilla: {self.template_name}",
            f"{where} · {scope.get('documents', 0)} documento(s)",
            f"Fecha de corte: {self.cutoff_date} · Generado: {self.generated_at}",
        ]
        partial = scope.get("text_partial_documents") or []
        if partial:
            lines.append(
                f"El texto de {len(partial)} documento(s) se revisó solo en parte por los límites de "
                "tamaño del informe; sus fechas en texto pueden estar incompletas."
            )
        if scope.get("truncated"):
            lines.append(
                f"El alcance tiene más documentos que el tope de {scope.get('limit')}: "
                "se incluyen los más recientes."
            )
        return lines
