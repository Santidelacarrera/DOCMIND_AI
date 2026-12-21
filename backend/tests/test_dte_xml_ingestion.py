"""Tests for Chilean SII DTE XML ingestion, security (XXE/DTD/active tags), classification and chat."""

from typing import Any

import pytest

from app import rut, vector_index, worker
from app.core import settings
from app.ingestion import formats
from app.ingestion.dte_xml import XML_MIME, extract_xml_document
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore
from app.intelligence import classify_document


def _rut(body: str) -> str:
    return f"{body}-{rut.check_digit(body)}"


def _sample_dte_xml(
    *,
    ns: str = "http://www.sii.cl/SiiDte",
    tipo: str = "33",
    folio: str = "4821",
    rut_emisor: str | None = None,
) -> bytes:
    xmlns = f' xmlns="{ns}"' if ns else ""
    emisor_rut = rut_emisor or _rut("76543210")
    recep_rut = _rut("77123456")
    xml = f"""<?xml version="1.0" encoding="ISO-8859-1"?>
<DTE{xmlns} version="1.0">
  <Documento ID="F{folio}T{tipo}">
    <Encabezado>
      <IdDoc>
        <TipoDTE>{tipo}</TipoDTE>
        <Folio>{folio}</Folio>
        <FchEmis>2026-11-20</FchEmis>
      </IdDoc>
      <Emisor>
        <RUTEmisor>{emisor_rut}</RUTEmisor>
        <RznSoc>Servicios Digitales Andinos SpA</RznSoc>
        <GiroEmis>Desarrollo de software</GiroEmis>
      </Emisor>
      <Receptor>
        <RUTRecep>{recep_rut}</RUTRecep>
        <RznSocRecep>Comercial del Sur Ltda.</RznSocRecep>
      </Receptor>
      <Totales>
        <MntNeto>100000</MntNeto>
        <TasaIVA>19</TasaIVA>
        <IVA>19000</IVA>
        <MntTotal>119000</MntTotal>
      </Totales>
    </Encabezado>
    <Detalle>
      <NroLinDet>1</NroLinDet>
      <NmbItem>Licencia SaaS Mensual</NmbItem>
      <QtyItem>2</QtyItem>
      <PrcItem>50000</PrcItem>
      <MontoItem>100000</MontoItem>
    </Detalle>
  </Documento>
</DTE>"""
    return xml.encode("utf-8")


def test_detect_format_and_extract_sii_dte_xml() -> None:
    payload = _sample_dte_xml()
    spec = formats.detect_format("factura_4821.xml", payload)
    assert spec.format_name == "xml" and spec.mime_type == XML_MIME

    extracted = formats.extract_structured_document(payload, mime_type=XML_MIME)
    assert extracted.format_name == "xml"
    assert extracted.page_basis == "explicit"
    assert extracted.tables_detected == 1
    assert len(extracted.pages) == 1
    page = extracted.pages[0]
    assert "TipoDTE: 33 — Factura Electrónica" in page
    assert "Folio: 4821" in page
    assert "RUT Emisor: 76543210-" in page and "RUT INVÁLIDO" not in page
    assert "IVA (19%): 19000 CLP" in page
    assert "Monto Total: 119000 CLP" in page
    assert "Licencia SaaS Mensual | 2 | 50000 | 100000" in page

    cat, tags = classify_document("factura_4821.xml", extracted.pages, format_name="xml", tables_detected=1)
    assert cat == "invoice"
    assert "sii-dte" in tags and "xml" in tags and "chile-rut" in tags


def test_envio_dte_multi_document_and_invalid_rut() -> None:
    d1 = _sample_dte_xml(ns="", tipo="39", folio="9001").decode("utf-8").split("<DTE", 1)[1]
    d1 = "<DTE" + d1
    d2 = _sample_dte_xml(ns="", tipo="61", folio="9002", rut_emisor="11111111-9").decode("utf-8").split("<DTE", 1)[1]
    d2 = "<DTE" + d2
    envio = f'<?xml version="1.0" encoding="UTF-8"?><EnvioDTE><SetDTE>{d1}{d2}</SetDTE></EnvioDTE>'.encode()

    pages, basis, tables, _ = extract_xml_document(envio)
    assert basis == "explicit" and len(pages) == 2 and tables == 2
    assert "Boleta Electrónica" in pages[0] and "Folio: 9001" in pages[0]
    assert "Nota de Crédito Electrónica" in pages[1] and "11111111-9 (RUT INVÁLIDO)" in pages[1]


def test_xml_security_rejects_xxe_dtd_active_tags_and_malformed() -> None:
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><DTE>&xxe;</DTE>'
    with pytest.raises(ValueError, match="DOCUMENT_INVALID"):
        extract_xml_document(xxe)

    active = b'<?xml version="1.0"?><DTE><script>alert(1)</script></DTE>'
    with pytest.raises(ValueError, match="ACTIVE_CONTENT_REJECTED"):
        extract_xml_document(active, reject_active_content=True)

    with pytest.raises(ValueError, match="DOCUMENT_INVALID"):
        extract_xml_document(b"<DTE><unclosed>")

    generic_pages, _, _, _ = extract_xml_document(b'<?xml version="1.0"?><Reporte><Total>5500</Total></Reporte>')
    assert generic_pages == ["Total: 5500"]


def test_dte_xml_upload_worker_and_assistant_query(register: Any, client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    qdrant_client = pytest.importorskip("qdrant_client")
    qclient = qdrant_client.QdrantClient(":memory:")
    store = QdrantStore(qclient, "dte-xml-test")
    pipeline = IngestionPipeline(store, HashingEmbedder(64), max_chars=400, overlap=40)
    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(vector_index, "get_store", lambda: store)
    monkeypatch.setattr(vector_index, "get_pipeline", lambda: pipeline)

    acct = register("dtexml")
    proj = acct.project("Contabilidad SII")

    # Malformed / XXE XML refused with 422
    xxe = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "1">]><DTE>&x;</DTE>'
    bad = client.post(
        f"/api/v1/documents?organization_id={acct.org}&project_id={proj}",
        files={"file": ("attack.xml", xxe, "application/xml")},
        headers=acct.headers,
    )
    assert bad.status_code == 422

    # Valid DTE XML accepted, processed, classified, and cited by assistant
    ok = client.post(
        f"/api/v1/documents?organization_id={acct.org}&project_id={proj}",
        files={"file": ("dte_4821.xml", _sample_dte_xml(), "application/xml")},
        headers=acct.headers,
    )
    assert ok.status_code == 202, ok.text
    doc_id = ok.json()["document_id"]
    worker.process_document.run(ok.json()["job_id"])  # type: ignore[attr-defined]
    assert vector_index.index_document(acct.org, doc_id) == "indexed"

    doc_meta = client.get(f"/api/v1/documents/{doc_id}?organization_id={acct.org}", headers=acct.headers).json()
    assert doc_meta["category"] == "invoice"
    assert "sii-dte" in doc_meta["tags"]

    pages = client.get(f"/api/v1/documents/{doc_id}/preview?organization_id={acct.org}", headers=acct.headers).json()
    assert pages["pages"][0]["text"].startswith("Documento Tributario Electrónico SII Chile")

    chat = client.post(
        f"/api/v1/assistant/chat?organization_id={acct.org}",
        json={"question": "Cual es el folio y monto total de la factura?", "project_id": proj},
        headers=acct.headers,
    )
    assert chat.status_code == 200, chat.text
    body = chat.json()
    assert body["abstained"] is False
    assert any(c["document"] == "dte_4821.xml" for c in body["citations"])
