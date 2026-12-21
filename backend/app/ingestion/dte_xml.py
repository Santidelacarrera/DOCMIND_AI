"""Safe parser and canonical text renderer for Chilean SII XML DTE files.

Supports ``<DTE>``, ``<EnvioDTE>``, ``<SetDTE>`` and standalone ``<Documento>`` documents
using ``defusedxml.ElementTree`` to block XXE, external entity expansion and DTD bombs.
Non-DTE well-formed XML files fall back to structured key/value text extraction.
"""

from __future__ import annotations

import re
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from app import rut

XML_MIME = "application/xml"

_SII_DOC_TYPES: dict[str, str] = {
    "33": "Factura Electrónica",
    "34": "Factura No Afecta o Exenta Electrónica",
    "39": "Boleta Electrónica",
    "41": "Boleta No Afecta o Exenta Electrónica",
    "43": "Liquidación Factura Electrónica",
    "46": "Factura de Compra Electrónica",
    "52": "Guía de Despacho Electrónica",
    "56": "Nota de Débito Electrónica",
    "61": "Nota de Crédito Electrónica",
    "110": "Factura de Exportación Electrónica",
    "111": "Nota de Débito de Exportación Electrónica",
    "112": "Nota de Crédito de Exportación Electrónica",
}

_ACTIVE_XML_TAGS = frozenset({"script", "iframe", "object", "embed", "foreignobject"})


def _local(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _find_child(parent: Element, name: str) -> Element | None:
    for child in parent:
        if _local(child.tag) == name:
            return child
    return None


def _find_all_local(root: Element, name: str) -> list[Element]:
    return [elem for elem in root.iter() if _local(elem.tag) == name]


def _child_text(parent: Element | None, name: str) -> str | None:
    if parent is None:
        return None
    child = _find_child(parent, name)
    if child is None or child.text is None:
        return None
    value = re.sub(r"\s+", " ", child.text).strip()
    return value or None


def _scan_active_xml(root: Element) -> list[str]:
    findings: list[str] = []
    for elem in root.iter():
        lname = _local(elem.tag).lower()
        if lname in _ACTIVE_XML_TAGS:
            findings.append(f"active_tag:{lname}")
        for attr_val in elem.attrib.values():
            low = attr_val.lower()
            if "javascript:" in low or "vbscript:" in low:
                findings.append("active_script_uri")
    return sorted(set(findings))


def _format_rut_line(raw_rut: str | None) -> str | None:
    if not raw_rut:
        return None
    normalized = rut.normalize(raw_rut)
    if normalized and rut.is_valid(normalized):
        return normalized
    return f"{raw_rut} (RUT INVÁLIDO)"


def _render_dte_documento(doc_elem: Element) -> tuple[str, int, dict[str, Any]]:
    enc = _find_child(doc_elem, "Encabezado")
    id_doc = _find_child(enc, "IdDoc") if enc is not None else None
    emisor = _find_child(enc, "Emisor") if enc is not None else None
    receptor = _find_child(enc, "Receptor") if enc is not None else None
    totales = _find_child(enc, "Totales") if enc is not None else None

    tipo = _child_text(id_doc, "TipoDTE") or ""
    tipo_label = _SII_DOC_TYPES.get(tipo, f"DTE {tipo}" if tipo else "DTE")
    folio = _child_text(id_doc, "Folio") or "—"
    fch_emis = _child_text(id_doc, "FchEmis") or "—"

    rut_emisor = _format_rut_line(_child_text(emisor, "RUTEmisor"))
    rzn_emisor = _child_text(emisor, "RznSoc") or _child_text(emisor, "RznSocEmisor")
    giro_emisor = _child_text(emisor, "GiroEmis")

    rut_recep = _format_rut_line(_child_text(receptor, "RUTRecep"))
    rzn_recep = _child_text(receptor, "RznSocRecep")

    mnt_neto = _child_text(totales, "MntNeto")
    mnt_exe = _child_text(totales, "MntExe")
    tasa_iva = _child_text(totales, "TasaIVA")
    iva = _child_text(totales, "IVA")
    mnt_total = _child_text(totales, "MntTotal")

    lines = [
        "Documento Tributario Electrónico SII Chile (DTE XML)",
        f"TipoDTE: {tipo} — {tipo_label}" if tipo else f"TipoDTE: {tipo_label}",
        f"Folio: {folio}",
        f"Fecha Emisión: {fch_emis}",
    ]
    if rzn_emisor:
        lines.append(f"Emisor: {rzn_emisor}")
    if rut_emisor:
        lines.append(f"RUT Emisor: {rut_emisor}")
    if giro_emisor:
        lines.append(f"Giro Emisor: {giro_emisor}")
    if rzn_recep:
        lines.append(f"Receptor: {rzn_recep}")
    if rut_recep:
        lines.append(f"RUT Receptor: {rut_recep}")
    if mnt_neto is not None:
        lines.append(f"Monto Neto: {mnt_neto} CLP")
    if mnt_exe is not None:
        lines.append(f"Monto Exento: {mnt_exe} CLP")
    if iva is not None:
        iva_label = f"IVA ({tasa_iva}%)" if tasa_iva else "IVA"
        lines.append(f"{iva_label}: {iva} CLP")
    if mnt_total is not None:
        lines.append(f"Monto Total: {mnt_total} CLP")

    detalles = [child for child in doc_elem if _local(child.tag) == "Detalle"]
    tables = 0
    if detalles:
        tables = 1
        lines.append("")
        lines.append("Detalle | Cantidad | Precio | Monto")
        for idx, det in enumerate(detalles[:200], start=1):
            nmb = _child_text(det, "NmbItem") or _child_text(det, "DscItem") or f"Ítem {idx}"
            qty = _child_text(det, "QtyItem") or "1"
            prc = _child_text(det, "PrcItem") or "—"
            mnt = _child_text(det, "MontoItem") or "—"
            lines.append(f"{nmb} | {qty} | {prc} | {mnt}")

    meta = {
        "tipo_dte": tipo or None,
        "folio": folio,
        "fecha_emision": fch_emis,
        "rut_emisor_valid": bool(_child_text(emisor, "RUTEmisor") and rut.is_valid(_child_text(emisor, "RUTEmisor") or "")),
    }
    return "\n".join(lines), tables, meta


def _render_generic_xml(root: Element) -> list[str]:
    lines: list[str] = []
    for elem in root.iter():
        text = (elem.text or "").strip()
        if text:
            clean = re.sub(r"\s+", " ", text)
            lines.append(f"{_local(elem.tag)}: {clean}")
    return lines


def extract_xml_document(
    content: bytes,
    *,
    reject_active_content: bool = True,
    max_chars: int = 500_000,
) -> tuple[list[str], str, int, dict[str, list[str]]]:
    """Safely parse XML bytes into canonical ``(pages, page_basis, tables_detected, stripped)``.

    Raises ``ValueError("DOCUMENT_INVALID")`` on malformed/XXE/DTD XML or empty output, and
    ``ValueError("ACTIVE_CONTENT_REJECTED")`` if active XML script tags/URIs are found.
    """
    if len(content) > 20 * 1024 * 1024:
        raise ValueError("DOCUMENT_INVALID")
    try:
        root = SafeET.fromstring(content)
    except (DefusedXmlException, ParseError, ValueError):
        raise ValueError("DOCUMENT_INVALID") from None

    active = _scan_active_xml(root)
    if active and reject_active_content:
        raise ValueError("ACTIVE_CONTENT_REJECTED")

    stripped = {"active_content": active} if active else {}
    docs = [d for d in _find_all_local(root, "Documento") if _find_child(d, "Encabezado") is not None]
    if docs:
        pages: list[str] = []
        tables_total = 0
        for doc in docs:
            page_text, tables, _ = _render_dte_documento(doc)
            pages.append(page_text[:max_chars])
            tables_total += tables
        return pages, "explicit", tables_total, stripped

    generic_lines = _render_generic_xml(root)
    if not generic_lines:
        raise ValueError("NO_TEXT")
    joined = "\n".join(generic_lines)[:max_chars]
    return [joined], "explicit", 0, stripped
