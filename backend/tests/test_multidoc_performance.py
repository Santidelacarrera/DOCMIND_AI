"""Multi-document chat (M6) over 25 documents: the work one question does.

Each distinct text is embedded at most once per request (the question is not embedded again for each
document) and the claim verifier only runs on what the response can show. The answers stay those of the
straightforward path: everything verified, then cut to what is shown. All documents are SYNTHETIC
("Documento sintético de prueba"); the embedder is the offline hashing one and the model a stub.
"""

import uuid
from collections.abc import Sequence
from typing import Any

import pytest
from qdrant_client import QdrantClient

from app.core import settings
from app.ingestion.answering import retrieve
from app.ingestion.embeddings import HashingEmbedder, RequestEmbeddingCache
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore
from app.rag import generation, multidoc
from app.routers import multidoc as multidoc_router

DOCUMENTS = 25
SYNTHETIC = "Documento sintético de prueba, sin datos reales."
FINE_Q = "¿Cuál es la multa por atraso del Proveedor Andes?"
OBLIGATIONS_Q = "¿Qué obligaciones y plazos tiene el Proveedor Andes con el informe mensual?"


def _id(label: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"docmind-test-multidoc-performance/{label}"))


def _text(n: int) -> str:
    """A fine that differs in every document (300 pairs disagree) and ten obligations (a column shows 8)."""
    lines = [SYNTHETIC, f"La multa por atraso del Proveedor Andes es de {n + 1} UF por día."]
    lines += [
        f"El Proveedor Andes deberá entregar el informe mensual número {k} dentro de {n + k + 1} días hábiles."
        for k in range(1, 11)
    ]
    return "\n".join(lines)


class CountingEmbedder(HashingEmbedder):
    def __init__(self, *, semantic: bool) -> None:
        super().__init__(256)
        self.semantic = semantic
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return super().embed(texts)


def _run_mode(payload: Any, docs: Any, pipeline: Any, common: dict[str, Any]) -> Any:
    """As the endpoint calls it for a plan that includes generated answers."""
    return multidoc_router._run_mode(payload, docs, pipeline, common, settings().ask_mode == "generative")


class Corpus:
    def __init__(self, semantic: bool) -> None:
        self.embedder = CountingEmbedder(semantic=semantic)
        self.pipeline = IngestionPipeline(QdrantStore(QdrantClient(":memory:"), "multidoc_perf"), self.embedder)
        self.tenant, self.project = _id("tenant"), _id("project")
        self.docs: list[multidoc.ScopeDocument] = []
        for n in range(DOCUMENTS):
            doc = multidoc.ScopeDocument(_id(f"document-{n}"), f"contrato_sintetico_{n:02d}.txt")
            self.pipeline.ingest(tenant_id=self.tenant, document_id=doc.id, content=_text(n).encode(),
                                 source_name=doc.name, project_id=self.project, mime_type="text/plain")
            self.docs.append(doc)
        self.common: dict[str, Any] = {
            "tenant_id": self.tenant, "top_k": 4, "is_live": lambda _doc: True, "min_coverage": 0.5,
            "min_similarity": 0.5 if semantic else None, "project_ids": [self.project],
        }
        self.embedder.texts.clear()

    def run(self, mode: str, question: str) -> multidoc.ModeResult:
        payload = multidoc_router.MultiDocInput(
            question=question, mode=mode, document_ids=[uuid.UUID(d.id) for d in self.docs],
        )
        return _run_mode(payload, self.docs, self.pipeline, {**self.common, "question": question})

    def question_embeddings(self, question: str) -> int:
        return self.embedder.texts.count(self.pipeline.mask_query(tenant_id=self.tenant, question=question))


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return Corpus(semantic=False)


@pytest.fixture(scope="module")
def semantic_corpus() -> Corpus:
    return Corpus(semantic=True)


@pytest.fixture
def verify_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every call of the claim verifier, wherever the multidoc modes reach it."""
    calls: list[str] = []
    for module in (multidoc, generation):
        real = module.verify

        def counted(*args: Any, _real: Any = real, **kwargs: Any) -> Any:
            calls.append(str(args[0]))
            return _real(*args, **kwargs)

        monkeypatch.setattr(module, "verify", counted)
    return calls


QUESTIONS = {"compare": FINE_Q, "contradictions": FINE_Q, "obligations": OBLIGATIONS_Q}


# --------------------------------------------------------------------------------------------- embeddings
@pytest.mark.parametrize("mode", list(QUESTIONS))
def test_the_question_is_embedded_once_for_25_documents(corpus: Corpus, mode: str) -> None:
    corpus.embedder.texts.clear()
    result = corpus.run(mode, QUESTIONS[mode])
    assert result.abstained is False
    assert corpus.question_embeddings(QUESTIONS[mode]) == 1  # it was 25: once per document


def test_no_text_is_embedded_twice_in_one_request(semantic_corpus: Corpus) -> None:
    # With a semantic embedder the compare columns also embed their candidate sentences; the synthetic
    # header every document repeats is embedded once, not once per column.
    semantic_corpus.embedder.texts.clear()
    result = semantic_corpus.run("compare", FINE_Q)
    texts = semantic_corpus.embedder.texts
    assert result.findings == DOCUMENTS
    assert len(texts) == len(set(texts))
    assert texts.count(SYNTHETIC) == 1
    assert semantic_corpus.question_embeddings(FINE_Q) == 1


def test_the_cache_lives_only_as_long_as_the_request(corpus: Corpus) -> None:
    corpus.embedder.texts.clear()
    corpus.run("obligations", OBLIGATIONS_Q)
    corpus.run("obligations", OBLIGATIONS_Q)
    assert corpus.question_embeddings(OBLIGATIONS_Q) == 2  # one per request: nothing is kept between them
    assert not isinstance(corpus.pipeline.embedder, RequestEmbeddingCache)


def test_request_embedding_cache_returns_the_inner_vectors_once_per_text() -> None:
    inner = CountingEmbedder(semantic=True)
    cache = RequestEmbeddingCache(inner)
    first = cache.embed(["uno dos", "tres", "uno dos"])
    assert inner.texts == ["uno dos", "tres"]
    second = cache.embed(["tres", "cuatro"])
    assert inner.texts == ["uno dos", "tres", "cuatro"]
    assert first == HashingEmbedder(256).embed(["uno dos", "tres", "uno dos"])
    assert second == HashingEmbedder(256).embed(["tres", "cuatro"])
    first[0][0] = 99.0  # a caller changing its copy does not change what the next caller gets
    assert cache.embed(["uno dos"])[0][0] != 99.0
    assert (cache.name, cache.dimension, cache.semantic, cache.external) == (inner.name, 256, True, False)
    assert cache.embed([]) == []
    assert RequestEmbeddingCache(cache).inner is inner  # wrapping twice keeps one cache level


def _run_in_request(corpus: Corpus, request: IngestionPipeline, mode: str, question: str) -> multidoc.ModeResult:
    payload = multidoc_router.MultiDocInput(
        question=question, mode=mode, document_ids=[uuid.UUID(d.id) for d in corpus.docs],
    )
    return _run_mode(payload, corpus.docs, request, {**corpus.common, "question": question})


@pytest.mark.parametrize("mode", list(QUESTIONS))
def test_run_mode_reuses_the_cache_the_request_already_has(corpus: Corpus, mode: str) -> None:
    """Security note 145: ``_run_mode`` wrapped the request's pipeline again and started from an empty cache, so
    what the request had already embedded was embedded a second time."""
    question = QUESTIONS[mode]
    request = corpus.pipeline.with_embedding_cache()  # what ask_multidoc does once per request
    corpus.embedder.texts.clear()
    request.query_vector(tenant_id=corpus.tenant, question=question)  # the request already embedded it
    assert corpus.question_embeddings(question) == 1
    result = _run_in_request(corpus, request, mode, question)
    assert result.abstained is False
    assert corpus.question_embeddings(question) == 1  # it was 2: the mode's own, empty cache missed it
    assert request.ensure_embedding_cache() is request


def test_two_requests_never_share_a_cache(corpus: Corpus) -> None:
    first, second = corpus.pipeline.with_embedding_cache(), corpus.pipeline.with_embedding_cache()
    assert first.embedder is not second.embedder
    corpus.embedder.texts.clear()
    _run_in_request(corpus, first, "obligations", OBLIGATIONS_Q)
    _run_in_request(corpus, second, "obligations", OBLIGATIONS_Q)
    assert corpus.question_embeddings(OBLIGATIONS_Q) == 2  # once per request, nothing carried over
    # A pipeline without a request cache gets a new, empty one each time; the shared one never holds a cache.
    fresh = [corpus.pipeline.ensure_embedding_cache() for _ in range(2)]
    assert fresh[0].embedder is not fresh[1].embedder
    assert not isinstance(corpus.pipeline.embedder, RequestEmbeddingCache)


# ------------------------------------------------------------------------------------------- verification
def test_obligations_verify_only_the_items_a_column_shows(corpus: Corpus, verify_calls: list[str]) -> None:
    result = corpus.run("obligations", OBLIGATIONS_Q)
    assert all(len(d.items) == multidoc.PER_DOCUMENT_OBLIGATIONS for d in result.obligations)
    assert result.findings == DOCUMENTS * multidoc.PER_DOCUMENT_OBLIGATIONS
    assert len(verify_calls) == result.findings  # it was 250: ten candidates per document


def test_contradictions_verify_only_the_pairs_that_are_shown(corpus: Corpus, verify_calls: list[str]) -> None:
    result = corpus.run("contradictions", FINE_Q)
    assert result.findings == multidoc.MAX_CONTRADICTIONS
    shown = {s.claim for c in result.contradictions for s in (c.a, c.b)}
    assert len(verify_calls) == len(shown) <= 2 * result.findings  # it was 1200: both sides of 600 pairs
    assert {call.removesuffix(" [1]") for call in verify_calls} == shown


class CountingGenerator:
    name = "counting-stub"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, system: str, prompt: str) -> str:
        self.calls += 1
        return generation.NO_ANSWER


@pytest.mark.parametrize("mode", ["obligations", "contradictions"])
def test_the_model_is_not_asked_when_every_slot_is_already_filled(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    stub = CountingGenerator()
    monkeypatch.setattr(settings(), "ask_mode", "generative")
    monkeypatch.setattr(generation, "build_generator", lambda provider: stub)
    result = corpus.run(mode, QUESTIONS[mode])
    assert result.abstained is False
    assert stub.calls == 0  # its findings would come after the quoted ones, past what is shown


def test_the_model_is_still_asked_when_a_slot_is_free(corpus: Corpus, monkeypatch: pytest.MonkeyPatch) -> None:
    stub = CountingGenerator()
    monkeypatch.setattr(settings(), "ask_mode", "generative")
    monkeypatch.setattr(generation, "build_generator", lambda provider: stub)
    two = corpus.docs[:2]
    payload = multidoc_router.MultiDocInput(question=FINE_Q, mode="contradictions",
                                            document_ids=[uuid.UUID(d.id) for d in two])
    result = _run_mode(payload, two, corpus.pipeline, {**corpus.common, "question": FINE_Q})
    assert 0 < result.findings < multidoc.MAX_CONTRADICTIONS and stub.calls == 1


# ------------------------------------------------------------------------------------------------ answers
def _hits(corpus: Corpus, question: str) -> dict[str, list[dict[str, Any]]]:
    keys = ("tenant_id", "top_k", "is_live", "project_ids")
    return {
        d.id: retrieve(corpus.pipeline, document_ids=[d.id], question=question, **{k: corpus.common[k] for k in keys})
        for d in corpus.docs
    }


def test_answers_are_those_of_verifying_everything_then_cutting(corpus: Corpus) -> None:
    """The reference verifies every candidate (no per-document or total limit, no cache) and then keeps what the
    response shows, which is what the endpoint did before. The answers must be the same."""
    obligations = corpus.run("obligations", OBLIGATIONS_Q)
    everything = multidoc.obligations(
        OBLIGATIONS_Q, _hits(corpus, OBLIGATIONS_Q), corpus.docs, per_document=10**6,
        min_coverage=settings().ask_min_evidence_coverage, threshold=settings().ask_generation_threshold,
    )
    assert [d.items for d in obligations.obligations] == [
        d.items[: multidoc.PER_DOCUMENT_OBLIGATIONS] for d in everything.obligations
    ]
    assert obligations.dropped_claims == everything.dropped_claims == 0

    contradictions = corpus.run("contradictions", FINE_Q)
    everything = multidoc.contradictions(
        FINE_Q, _hits(corpus, FINE_Q), corpus.docs, limit=10**6, threshold=settings().ask_generation_threshold,
    )
    assert len(everything.contradictions) > multidoc.MAX_CONTRADICTIONS
    assert contradictions.contradictions == everything.contradictions[: multidoc.MAX_CONTRADICTIONS]
    assert contradictions.dropped_claims == everything.dropped_claims == 0
