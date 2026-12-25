"""Minimal, valid OOXML (.docx) writer for reports: title, headings, paragraphs and tables.

No dependency. Every string is XML-escaped and stripped of characters XML 1.0 cannot carry, so
document text can never add markup, break the part or inject fields. Output is reproducible
(fixed zip timestamps).
"""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

from app.reports.model import Paragraph, Report, Table, clean_text, column_weights

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_FIXED = (2026, 1, 1, 0, 0, 0)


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


_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/docProps/core.xml" '
    'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    "</Types>"
)
_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
    'officeDocument" Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/'
    'core-properties" Target="docProps/core.xml"/>'
    "</Relationships>"
)
_DOC_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
    'styles" Target="styles.xml"/>'
    "</Relationships>"
)
_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{_W}">'
    '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
    '<w:sz w:val="20"/><w:lang w:val="es-CL"/></w:rPr></w:rPrDefault>'
    '<w:pPrDefault><w:pPr><w:spacing w:after="80"/></w:pPr></w:pPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:spacing w:after="160"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:keepNext/><w:spacing w:before="240" w:after="80"/><w:outlineLvl w:val="0"/></w:pPr>'
    '<w:rPr><w:b/><w:sz w:val="28"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Meta"><w:name w:val="Meta"/><w:basedOn w:val="Normal"/>'
    '<w:rPr><w:color w:val="555555"/><w:sz w:val="18"/></w:rPr></w:style>'
    '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders>'
    '<w:top w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
    '<w:left w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
    '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
    '<w:right w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
    '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
    '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
    "</w:tblBorders></w:tblPr></w:style>"
    "</w:styles>"
)
# Landscape A4 (twips) with 1.5 cm margins: wide tables stay readable.
_PAGE_W, _PAGE_H, _MARGIN = 16838, 11906, 850
_TEXT_W = _PAGE_W - 2 * _MARGIN


def xml_text(value: object) -> str:
    """Text safe inside a ``w:t`` element: escaped, and without XML-invalid characters."""
    return escape(_xml_clean(str(value)), {'"': "&quot;"})


def _run(text: str, *, bold: bool = False, size: int | None = None) -> str:
    props = ""
    if bold or size:
        props = "<w:rPr>" + ("<w:b/>" if bold else "") + (f'<w:sz w:val="{size}"/>' if size else "") + "</w:rPr>"
    return f'<w:r>{props}<w:t xml:space="preserve">{xml_text(text)}</w:t></w:r>'


def _para(text: str, *, style: str | None = None, bold: bool = False, size: int | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{ppr}{_run(text, bold=bold, size=size)}</w:p>"


def _table(table: Table) -> str:
    labels = [c.label for c in table.columns]
    rows = table.rows()
    weights = column_weights(labels, rows)
    total = sum(weights) or 1
    widths = [max(600, _TEXT_W * w // total) for w in weights]
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)

    def cell(text: str, width: int, header: bool) -> str:
        shade = '<w:shd w:val="clear" w:color="auto" w:fill="E8ECF2"/>' if header else ""
        return (
            f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>'
            f"<w:p>{_run(text, bold=header, size=16)}</w:p></w:tc>"
        )

    header = (
        '<w:tr><w:trPr><w:tblHeader/></w:trPr>'
        + "".join(cell(label, widths[i], True) for i, label in enumerate(labels))
        + "</w:tr>"
    )
    body = "".join(
        "<w:tr><w:trPr><w:cantSplit/></w:trPr>"
        + "".join(cell(text, widths[i], False) for i, text in enumerate(row))
        + "</w:tr>"
        for row in rows
    )
    return (
        '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/>'
        '<w:tblLayout w:type="fixed"/></w:tblPr>'
        f"<w:tblGrid>{grid}</w:tblGrid>{header}{body}</w:tbl><w:p/>"
    )


def render_docx(report: Report) -> bytes:
    body: list[str] = [_para(report.title, style="Title")]
    body += [_para(line, style="Meta") for line in report.header_lines()]
    body.append(_para(report.disclaimer, style="Meta"))
    if report.notes:
        body.append(_para("Notas del usuario (texto libre, no proviene de los documentos)", style="Heading1"))
        body += [_para(line) for line in report.notes.split("\n") if line.strip()]
    for section in report.sections:
        body.append(_para(section.title, style="Heading1"))
        for block in section.blocks:
            if isinstance(block, Paragraph):
                body.append(_para(block.text))
            else:
                body.append(_table(block))
    sect = (
        f'<w:sectPr><w:pgSz w:w="{_PAGE_W}" w:h="{_PAGE_H}" w:orient="landscape"/>'
        f'<w:pgMar w:top="{_MARGIN}" w:right="{_MARGIN}" w:bottom="{_MARGIN}" w:left="{_MARGIN}" '
        'w:header="400" w:footer="400" w:gutter="0"/></w:sectPr>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W}"><w:body>{"".join(body)}{sect}</w:body></w:document>'
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{xml_text(clean_text(report.title, limit=160))}</dc:title>"
        "<dc:creator>DocuMind</dc:creator></cp:coreProperties>"
    )
    parts = {
        "[Content_Types].xml": _CONTENT_TYPES,
        "_rels/.rels": _ROOT_RELS,
        "word/_rels/document.xml.rels": _DOC_RELS,
        "word/document.xml": document,
        "word/styles.xml": _STYLES,
        "docProps/core.xml": core,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            info = zipfile.ZipInfo(name, _FIXED)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data.encode("utf-8"))
    return out.getvalue()
