"""Semantic evidence in /ask (ADR-003) and the guard against mixing embedding models.

A tiny deterministic "semantic" embedder maps synonyms to the same axis, so a paraphrase with no
words in common with the document is close in meaning, and an unrelated question is orthogonal.
No model is downloaded.
"""

import math
import uuid
from collections.abc import Sequence

import pytest
from pydantic import SecretStr

from app.ingestion import answering
from app.ingestion.answering import ABSTENTION, CALIBRATED_SIMILARITY, answer
from app.ingestion.docxgen import docx_bytes
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import EmbeddingModelMismatch, QdrantStore

qdrant_client = pytest.importorskip("qdrant_client")

CONCEPTS = [
    {"precio", "cuesta", "coste", "importe"},
    {"contrato", "contratado", "servicio", "servicios", "acuerdo"},
    {"total", "entero"},
    {"euros", "48.000"},
    {"color", "favorito", "gerente"},
    {"vacaciones", "días", "empleados"},
]


class ConceptEmbedder:
    """Bag of concepts: synonyms share one axis. Semantic in the sense /ask cares about."""

    external = False
    semantic = True

    def __init__(self, name: str = "stub-semantic") -> None:
        self.name = name
        self.dimension = len(CONCEPTS) + 1

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for text in texts:
            words = {w.strip("¿?.,:;").lower() for w in text.split()}
            vec = [float(len(words & c)) for c in CONCEPTS] + [0.01]
            norm = math.sqrt(sum(v * v for v in vec))
            out.append([v / norm for v in vec])
        return out


PAGES = [["CONTRATO DE SERVICIOS", "El precio total del contrato es de 48.000 euros, pagaderos trimestralmente."]]
PARAPHRASE = "¿Qué importe tiene el acuerdo?"  # no word in common with the document sentence


def _pipeline(embedder: object, name: str = "c") -> tuple[IngestionPipeline, str]:
    tenant = str(uuid.uuid4())
    p = IngestionPipeline(QdrantStore(qdrant_client.QdrantClient(":memory:"), name), embedder, max_chars=500, overlap=60)  # type: ignore[arg-type]
    p.ingest(tenant_id=tenant, document_id=str(uuid.uuid4()), content=docx_bytes(PAGES), source_name="contrato.docx")
    return p, tenant


def test_a_paraphrase_without_shared_words_is_answered_with_a_semantic_embedder() -> None:
    pipeline, tenant = _pipeline(ConceptEmbedder())
    assert answer(pipeline, tenant_id=tenant, question=PARAPHRASE, min_similarity=1.01).abstained  # unreachable threshold: abstains
    result = answer(pipeline, tenant_id=tenant, question=PARAPHRASE, min_similarity=0.5)
    assert not result.abstained and "48.000 euros" in result.text
    assert result.citations[0].document == "contrato.docx" and result.citations[0].excerpt in result.text


def test_an_unrelated_question_still_abstains_with_a_semantic_embedder() -> None:
    pipeline, tenant = _pipeline(ConceptEmbedder())
    result = answer(pipeline, tenant_id=tenant, question="¿Cuál es el color favorito del gerente?", min_similarity=0.5)
    assert result.abstained and result.text == ABSTENTION


def test_without_a_calibrated_threshold_the_lexical_rule_alone_applies() -> None:
    """An uncalibrated model (bge-small-en scored unrelated Spanish sentences above 0.5) must not
    be trusted with a similarity threshold measured on another model."""
    pipeline, tenant = _pipeline(ConceptEmbedder("uncalibrated-model"))
    assert "uncalibrated-model" not in CALIBRATED_SIMILARITY
    assert answer(pipeline, tenant_id=tenant, question=PARAPHRASE).abstained


def test_the_calibrated_threshold_is_used_for_its_own_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(answering.CALIBRATED_SIMILARITY, "calibrated-model", 0.5)
    pipeline, tenant = _pipeline(ConceptEmbedder("calibrated-model"))
    assert not answer(pipeline, tenant_id=tenant, question=PARAPHRASE).abstained


def test_a_lexical_embedder_never_takes_the_semantic_path() -> None:
    pipeline, tenant = _pipeline(HashingEmbedder(256))
    assert answer(pipeline, tenant_id=tenant, question=PARAPHRASE, min_similarity=0.0).abstained


def test_indexing_with_another_model_of_the_same_dimension_is_refused() -> None:
    client = qdrant_client.QdrantClient(":memory:")
    first = IngestionPipeline(QdrantStore(client, "shared"), ConceptEmbedder("model-a"), max_chars=500, overlap=60)  # type: ignore[arg-type]
    tenant = str(uuid.uuid4())
    first.ingest(tenant_id=tenant, document_id=str(uuid.uuid4()), content=docx_bytes(PAGES), source_name="a.docx")
    second = IngestionPipeline(QdrantStore(client, "shared"), ConceptEmbedder("model-b"), max_chars=500, overlap=60)  # type: ignore[arg-type]
    with pytest.raises(EmbeddingModelMismatch):
        second.ingest(tenant_id=tenant, document_id=str(uuid.uuid4()), content=docx_bytes(PAGES), source_name="b.docx")
    with pytest.raises(EmbeddingModelMismatch):  # and querying one space against another is refused too
        second.query_vector(tenant_id=tenant, question=PARAPHRASE)


def test_the_api_reports_a_model_mismatch_as_503(client, register, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import vector_index
    from app.core import settings

    acct = register()
    acct.project()  # with no readable project /ask abstains before it ever queries the index

    class Broken:
        embedder = ConceptEmbedder()

        def query_vector(self, **_: object) -> list[float]:
            raise EmbeddingModelMismatch()

    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(vector_index, "get_pipeline", lambda: Broken())
    r = client.post(f"/api/v1/ask?organization_id={acct.org}", json={"question": PARAPHRASE}, headers=acct.headers)
    assert (r.status_code, r.json()["detail"]) == (503, "EMBEDDING_MODEL_MISMATCH")


@pytest.mark.parametrize("route", ["ask", "project_ask", "assistant", "assistant_stream"])
def test_an_embedder_that_cannot_be_built_is_a_503_without_the_reason(
    client, register, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    """MODEL_LOCK_POLICY=enforce refuses model files that differ from the lock, and its message names the
    folder to remove. That folder is the server's business: the client gets a stable code, the log the rest."""
    from app import vector_index
    from app.core import settings
    from app.ingestion.embeddings import EmbedderUnavailable

    acct = register()
    project = acct.project()

    def refuse() -> object:
        raise EmbedderUnavailable("MODEL_LOCK_MISMATCH: model.onnx differs; remove /srv/models/models--Org--name")

    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(vector_index, "get_pipeline", refuse)
    monkeypatch.setattr(settings(), "ask_mode", "extractive")
    monkeypatch.setattr(settings(), "conversation_encryption_key", SecretStr("test-conversation-secret-0123456789"))
    url = {  # the assistant reaches the index through app.agent, not app.routers.ask (mejora 54)
        "ask": f"/api/v1/ask?organization_id={acct.org}",
        "project_ask": f"/api/v1/projects/{project}/ask?organization_id={acct.org}",
        "assistant": f"/api/v1/assistant/chat?organization_id={acct.org}",
        # The stream builds the whole turn before its first byte, so the handler still answers 503.
        "assistant_stream": f"/api/v1/assistant/chat/stream?organization_id={acct.org}",
    }[route]
    r = client.post(url, json={"question": PARAPHRASE}, headers=acct.headers)
    assert (r.status_code, r.json()["detail"], r.headers.get("retry-after")) == (503, "EMBEDDER_UNAVAILABLE", "30")
    assert "/srv/models" not in r.text and "MODEL_LOCK_MISMATCH" not in r.text


def test_the_realtime_voice_socket_reports_an_embedder_that_cannot_be_built(
    client, register, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A WebSocket never reaches the HTTP exception handler: the socket answers with the same code and stays
    open, instead of dropping the session with the reason in a traceback."""
    from app import vector_index
    from app.core import settings
    from app.ingestion.embeddings import EmbedderUnavailable

    acct = register()
    acct.project()

    def refuse() -> object:
        raise EmbedderUnavailable("MODEL_LOCK_MISMATCH: model.onnx differs; remove /srv/models/models--Org--name")

    monkeypatch.setattr(settings(), "feature_realtime_voice_enabled", True)
    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(settings(), "ask_mode", "extractive")
    monkeypatch.setattr(settings(), "conversation_encryption_key", SecretStr("test-conversation-secret-0123456789"))
    monkeypatch.setattr(vector_index, "get_pipeline", refuse)
    with client.websocket_connect(
        f"/api/v1/assistant/voice/realtime?organization_id={acct.org}", headers=acct.headers,
    ) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "text_turn", "question": PARAPHRASE})
        assert ws.receive_json() == {"type": "error", "detail": "EMBEDDER_UNAVAILABLE"}
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"  # the session survives


@pytest.mark.parametrize("route", ["assistant", "assistant_stream"])
def test_the_assistant_reports_an_index_built_with_another_model_as_503(
    client, register, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    """Mejora 58: the ask routes mapped EmbeddingModelMismatch to 503; the assistant answered a bare 500."""
    from app import vector_index
    from app.core import settings

    acct = register()
    acct.project()

    def mismatched() -> object:
        raise EmbeddingModelMismatch()

    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(settings(), "ask_mode", "extractive")
    monkeypatch.setattr(settings(), "conversation_encryption_key", SecretStr("test-conversation-secret-0123456789"))
    monkeypatch.setattr(vector_index, "get_pipeline", mismatched)
    path = "chat" if route == "assistant" else "chat/stream"
    r = client.post(f"/api/v1/assistant/{path}?organization_id={acct.org}", json={"question": PARAPHRASE},
                    headers=acct.headers)
    assert (r.status_code, r.json()["detail"]) == (503, "EMBEDDING_MODEL_MISMATCH")


def test_the_realtime_voice_socket_reports_an_index_built_with_another_model(
    client, register, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import vector_index
    from app.core import settings

    acct = register()
    acct.project()

    def mismatched() -> object:
        raise EmbeddingModelMismatch()

    monkeypatch.setattr(settings(), "feature_realtime_voice_enabled", True)
    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(settings(), "ask_mode", "extractive")
    monkeypatch.setattr(settings(), "conversation_encryption_key", SecretStr("test-conversation-secret-0123456789"))
    monkeypatch.setattr(vector_index, "get_pipeline", mismatched)
    with client.websocket_connect(
        f"/api/v1/assistant/voice/realtime?organization_id={acct.org}", headers=acct.headers,
    ) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "text_turn", "question": PARAPHRASE})
        assert ws.receive_json() == {"type": "error", "detail": "EMBEDDING_MODEL_MISMATCH"}
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
