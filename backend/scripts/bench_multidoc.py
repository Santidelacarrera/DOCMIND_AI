"""Local benchmark of the multi-document chat (M6) over 25 synthetic documents.

Not part of CI and not a capacity claim: it counts the work one multidoc question does and the time it took on
the machine that ran it. Everything is in memory (Qdrant ``:memory:``, the hashing embedder, the offline mock
model); the documents are synthetic ("Documento sintético de prueba").

    python scripts/bench_multidoc.py            # extractive, hashing embedder (not semantic)
    python scripts/bench_multidoc.py --semantic # the same embedder declared semantic: sentences are embedded too
    python scripts/bench_multidoc.py --generative

For each mode it prints how many texts were embedded (and how many of them were the question), how many times
the claim verifier ran, how many findings the response shows, and the wall time of the mode.
"""

import argparse
import sys
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qdrant_client import QdrantClient

from app.core import settings
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore
from app.rag import generation, multidoc
from app.routers import multidoc as multidoc_router

DOCUMENTS = 25
SYNTHETIC = "Documento sintético de prueba, sin datos reales."
FINE_Q = "¿Cuál es la multa por atraso del Proveedor Andes?"
OBLIGATIONS_Q = "¿Qué obligaciones y plazos tiene el Proveedor Andes con el informe mensual?"


def document_text(n: int) -> str:
    """One synthetic contract: a fine that differs per document and more obligations than a column shows."""
    lines = [SYNTHETIC, f"La multa por atraso del Proveedor Andes es de {n + 1} UF por día."]
    lines += [
        f"El Proveedor Andes deberá entregar el informe mensual número {k} dentro de {n + k + 1} días hábiles."
        for k in range(1, 11)
    ]
    return "\n".join(lines)


def _id(label: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"docmind-bench-multidoc/{label}")


class CountingEmbedder(HashingEmbedder):
    """The hashing embedder, counting every text it is asked to embed."""

    def __init__(self, dimension: int = 256, *, semantic: bool = False) -> None:
        super().__init__(dimension)
        self.semantic = semantic
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return super().embed(texts)


class Counter:
    """Wraps a function and counts its calls."""

    def __init__(self, fn: Any) -> None:
        self.fn, self.calls = fn, 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        return self.fn(*args, **kwargs)


def build(semantic: bool) -> tuple[IngestionPipeline, CountingEmbedder, dict[str, Any], list[multidoc.ScopeDocument]]:
    embedder = CountingEmbedder(semantic=semantic)
    pipeline = IngestionPipeline(QdrantStore(QdrantClient(":memory:"), "bench_multidoc"), embedder)
    tenant, project = str(_id("tenant")), str(_id("project"))  # fixed ids: two runs give the same response
    docs = []
    for n in range(DOCUMENTS):
        doc_id = str(_id(f"document-{n}"))
        name = f"contrato_sintetico_{n:02d}.txt"
        pipeline.ingest(tenant_id=tenant, document_id=doc_id, content=document_text(n).encode(), source_name=name,
                        project_id=project, mime_type="text/plain")
        docs.append(multidoc.ScopeDocument(doc_id, name))
    common: dict[str, Any] = {
        "tenant_id": tenant, "top_k": 4, "is_live": lambda _doc: True, "min_coverage": 0.5,
        "min_similarity": 0.5 if semantic else None, "project_ids": [project],
    }
    embedder.texts.clear()
    return pipeline, embedder, common, docs


def run(mode: str, semantic: bool) -> dict[str, Any]:
    pipeline, embedder, common, docs = build(semantic)
    question = OBLIGATIONS_Q if mode == "obligations" else FINE_Q
    payload = multidoc_router.MultiDocInput(question=question, mode=mode, document_ids=[uuid.UUID(d.id) for d in docs])
    verify_multidoc, verify_generation = Counter(multidoc.verify), Counter(generation.verify)
    multidoc.verify, generation.verify = verify_multidoc, verify_generation  # type: ignore[assignment]
    try:
        started = time.perf_counter()
        result = multidoc_router._run_mode(payload, docs, pipeline, {**common, "question": question})
        elapsed = time.perf_counter() - started
    finally:
        multidoc.verify, generation.verify = verify_multidoc.fn, verify_generation.fn  # type: ignore[assignment]
    masked = pipeline.mask_query(tenant_id=common["tenant_id"], question=question)
    return {
        "mode": mode,
        "embedded_texts": len(embedder.texts),
        "question_embeddings": embedder.texts.count(masked),
        "verify_calls": verify_multidoc.calls + verify_generation.calls,
        "findings": result.findings,
        "seconds": round(elapsed, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--semantic", action="store_true", help="declare the embedder semantic (sentences are embedded)")
    parser.add_argument("--generative", action="store_true", help="ASK_MODE=generative with the offline mock model")
    parser.add_argument("--repeat", type=int, default=3, help="runs per mode; the best time is reported")
    args = parser.parse_args()
    cfg = settings()
    cfg.ask_mode = "generative" if args.generative else "extractive"
    cfg.llm_provider = "mock"
    print(f"{DOCUMENTS} documentos sintéticos, embedder semántico={args.semantic}, ask_mode={cfg.ask_mode}")
    print(f"{'modo':<15}{'textos emb.':>12}{'pregunta emb.':>15}{'verificaciones':>16}{'hallazgos':>11}{'segundos':>10}")
    for mode in ("compare", "contradictions", "obligations"):
        runs = [run(mode, args.semantic) for _ in range(max(1, args.repeat))]
        best = min(runs, key=lambda r: r["seconds"])
        print(f"{mode:<15}{best['embedded_texts']:>12}{best['question_embeddings']:>15}{best['verify_calls']:>16}"
              f"{best['findings']:>11}{best['seconds']:>10.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
