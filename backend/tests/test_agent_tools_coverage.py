"""Deep coverage tests for DocMind Assistant backend tools and audited conversation export."""

import uuid
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select

from app import vector_index, worker
from app.agent import tools
from app.core import settings
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore
from app.models import Document, User


def test_parse_amount_and_base_doc_stmt_edge_cases(register: Any) -> None:
    assert tools._parse_amount(1500) == 1500.0
    assert tools._parse_amount("$ 1.250.000") == 1250000.0
    assert tools._parse_amount("CLP 1.250,75") == 1250.75
    assert tools._parse_amount("42,5") == 42.5
    assert tools._parse_amount("USD 9,900.25") == 9900.25
    assert tools._parse_amount("no-number") is None
    assert tools._parse_amount(None) is None

    acct = register("toolbase")
    org_id = uuid.UUID(acct.org)
    proj = uuid.UUID(acct.project("Scope"))
    with SessionLocal() as db:
        assert db.scalars(tools._base_doc_stmt(org_id, [])).all() == []
        assert db.scalars(tools._base_doc_stmt(org_id, [proj], project_id=uuid.uuid4())).all() == []
        assert db.scalars(tools._base_doc_stmt(org_id, [proj], document_ids=[])).all() == []


def test_all_agent_tools_end_to_end(register: Any, client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    qdrant_client = pytest.importorskip("qdrant_client")
    qclient = qdrant_client.QdrantClient(":memory:")
    store = QdrantStore(qclient, "agent-tools-cov")
    pipeline = IngestionPipeline(store, HashingEmbedder(64), max_chars=400, overlap=40)
    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(vector_index, "get_store", lambda: store)
    monkeypatch.setattr(vector_index, "get_pipeline", lambda: pipeline)

    acct = register("agentcov")
    proj_id = acct.project("Expediente Cobranza")
    schema_id = client.post(
        f"/api/v1/schemas?organization_id={acct.org}&name=factura_tool",
        json={
            "type": "object",
            "properties": {
                "monto_total": {"type": ["number", "null"]},
                "iva": {"type": ["number", "null"]},
            },
        },
        headers=acct.headers,
    ).json()["id"]

    pdf1 = digital_pdf([["Factura 1001. RUT 76543210-3. Fecha 2026-10-15. Monto Total: $119000. IVA: $19000."]])
    pdf2 = digital_pdf([["Contrato anual. Vigencia hasta 2027-03-01. Total $200000. IVA $38000."]])
    up1 = client.post(
        f"/api/v1/documents?organization_id={acct.org}&project_id={proj_id}&schema_id={schema_id}",
        files={"file": ("factura_1001.pdf", pdf1, "application/pdf")},
        headers=acct.headers,
    ).json()
    up2 = client.post(
        f"/api/v1/documents?organization_id={acct.org}&project_id={proj_id}",
        files={"file": ("contrato_2027.pdf", pdf2, "application/pdf")},
        headers=acct.headers,
    ).json()
    worker.process_document.run(up1["job_id"])  # type: ignore[attr-defined]
    worker.process_document.run(up2["job_id"])  # type: ignore[attr-defined]
    doc1 = uuid.UUID(up1["document_id"])
    doc2 = uuid.UUID(up2["document_id"])
    vector_index.index_document(acct.org, str(doc1))
    vector_index.index_document(acct.org, str(doc2))

    org_id = uuid.UUID(acct.org)
    proj_uuid = uuid.UUID(proj_id)
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == acct.email))
        assert user is not None

        # 1. search_documents
        found = tools.search_documents(db, org_id, [proj_uuid], query="factura")
        assert found["count"] == 1 and found["documents"][0]["filename"] == "factura_1001.pdf"

        # 2. search_fragments (empty, forbidden project, real query)
        assert tools.search_fragments(db, org_id, [proj_uuid], query="   ") == {"fragments": []}
        assert tools.search_fragments(db, org_id, [proj_uuid], query="factura", project_id=uuid.uuid4()) == {"fragments": []}
        frags = tools.search_fragments(db, org_id, [proj_uuid], query="Factura Monto Total 119000", document_ids=[doc1])
        assert len(frags["fragments"]) >= 1

        # 3. get_extracted_fields
        fields = tools.get_extracted_fields(db, org_id, [proj_uuid], limit=5)
        assert isinstance(fields["fields"], list)

        # 4. compare_documents_tool (single vs pair)
        single = tools.compare_documents_tool(db, org_id, user, [proj_uuid], document_ids=[doc1])
        assert single["compared"] == 0
        compared = tools.compare_documents_tool(db, org_id, user, [proj_uuid], document_ids=[doc1, doc2], topic="monto")
        assert compared["compared"] == 2

        # 5. aggregate_amounts
        agg = tools.aggregate_amounts(db, org_id, [proj_uuid], project_id=proj_uuid)
        assert agg["documents_evaluated"] == 2
        assert agg["sum_amounts"] > 0

        # 6. extract_dates_and_deadlines
        dates = tools.extract_dates_and_deadlines(db, org_id, [proj_uuid], project_id=proj_uuid)
        assert len(dates["dates"]) >= 1

        # 7. identify_entities_tool
        ents = tools.identify_entities_tool(db, org_id, [proj_uuid], document_ids=[doc1, doc2])
        assert isinstance(ents["tax_ids"], list)

        # 8. summarize_documents_tool
        summ = tools.summarize_documents_tool(db, org_id, [proj_uuid], document_ids=[doc1, doc2])
        assert summ["summary"] and summ["citations"]
        empty_summ = tools.summarize_documents_tool(db, org_id, [], document_ids=[doc1])
        assert empty_summ == {"summary": "", "citations": []}

        # 9. get_processing_status
        st = tools.get_processing_status(db, org_id, [proj_uuid], project_id=proj_uuid)
        assert st["total_documents"] == 2 and st["completed"] == 2
        assert tools.get_processing_status(db, org_id, [])["total_documents"] == 0

        # 10. request_sensitive_action guards
        with pytest.raises(HTTPException) as bad_tool:
            tools.request_sensitive_action(db, org_id, user, conversation_id=None, tool_name="unknown", arguments={}, summary="x")
        assert bad_tool.value.status_code == 422
        with pytest.raises(HTTPException) as bad_doc:
            tools.request_sensitive_action(
                db, org_id, user, conversation_id=None, tool_name="delete_document", arguments={"document_id": "bad"}, summary="x"
            )
        assert bad_doc.value.status_code == 422

        doc_row = db.get(Document, doc1)
        assert doc_row is not None
        pending = tools.request_sensitive_action(
            db,
            org_id,
            user,
            conversation_id=None,
            tool_name="delete_document",
            arguments={"document_id": str(doc1)},
            summary="Eliminar factura 1001",
        )
        assert pending.status == "pending"


def test_conversation_export_md_json_and_withdrawn_redaction(
    register: Any, client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    qdrant_client = pytest.importorskip("qdrant_client")
    qclient = qdrant_client.QdrantClient(":memory:")
    store = QdrantStore(qclient, "conv-export-cov")
    pipeline = IngestionPipeline(store, HashingEmbedder(64), max_chars=400, overlap=40)
    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(settings(), "conversation_encryption_key", SecretStr("export-secret-0123456789abcdef01"))
    monkeypatch.setattr(vector_index, "get_store", lambda: store)
    monkeypatch.setattr(vector_index, "get_pipeline", lambda: pipeline)

    owner = register("convexp")
    outsider = register("outsider")
    proj = owner.project("Auditoria")
    up = owner.upload(proj, digital_pdf([["Contrato vigente valor mensual 4500 UF."]]), "contrato.pdf").json()
    doc_id = up["document_id"]
    worker.process_document.run(up["job_id"])  # type: ignore[attr-defined]
    vector_index.index_document(owner.org, doc_id)

    conv_id = client.post(
        f"/api/v1/conversations?organization_id={owner.org}",
        json={"project_id": proj},
        headers=owner.headers,
    ).json()["id"]
    ask_res = client.post(
        f"/api/v1/conversations/{conv_id}/ask?organization_id={owner.org}",
        json={"question": "Cual es el valor mensual del contrato?"},
        headers=owner.headers,
    )
    assert ask_res.status_code == 200 and "4500" in ask_res.json()["answer"]

    md_res = client.get(
        f"/api/v1/conversations/{conv_id}/export?organization_id={owner.org}&format=md",
        headers=owner.headers,
    )
    assert md_res.status_code == 200
    assert md_res.headers["content-type"].startswith("text/markdown")
    assert "DocMind Assistant" in md_res.text and "contrato.pdf" in md_res.text

    json_res = client.get(
        f"/api/v1/conversations/{conv_id}/export?organization_id={owner.org}&format=json",
        headers=owner.headers,
    )
    assert json_res.status_code == 200
    assert len(json_res.json()["turns"]) == 2

    # Outsider rejected
    assert (
        client.get(
            f"/api/v1/conversations/{conv_id}/export?organization_id={owner.org}&format=md",
            headers=outsider.headers,
        ).status_code
        == 403
    )

    # Delete source doc -> export MUST redact the deleted answer
    assert client.delete(f"/api/v1/documents/{doc_id}?organization_id={owner.org}", headers=owner.headers).status_code == 204
    redacted_md = client.get(
        f"/api/v1/conversations/{conv_id}/export?organization_id={owner.org}&format=md",
        headers=owner.headers,
    )
    assert redacted_md.status_code == 200
    assert "4500 UF" not in redacted_md.text  # with the unit: the export prints microseconds
    assert "Contenido retirado" in redacted_md.text
