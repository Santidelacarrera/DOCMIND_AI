"""Reproducible RAG evaluation: ``python -m app.evaluation.rag``.

Ingests the fictitious two-tenant corpus in ``eval_corpus/rag_questions.json`` through the real
:class:`~app.ingestion.pipeline.IngestionPipeline` (sanitise, mask, page-bounded chunks, in-memory
Qdrant), then asks every question through the production code path
(:func:`app.ingestion.answering.retrieve` and :func:`~app.ingestion.answering.answer`) and scores:

Retrieval (answerable questions; a hit is relevant when its ``(document, page)`` is in the ground truth)
  * ``recall@k``    -- share of questions with at least one relevant chunk in the top k
  * ``precision@k`` -- relevant chunks among the top k retrieved (mean over questions)
  * ``mrr``         -- mean reciprocal rank of the first relevant chunk (0 when none in the top k)
  * ``context_relevance`` -- retrieved chunks that come from a relevant *document* (any page)

Answers
  * ``fact_accuracy``      -- the answer quotes the expected fact
  * ``citation_accuracy``  -- the first citation is a relevant ``(document, page)``
  * ``citation_precision`` -- citations that point to a relevant ``(document, page)``
  * ``faithfulness``       -- every answer sentence appears verbatim in the chunk its citation names
  * ``false_abstention_rate`` -- answerable questions the system refused

Abstention and isolation
  * ``abstention_accuracy`` -- unanswerable and cross-tenant questions that abstained
  * ``wrong_citations``     -- answerable questions answered with a first citation that does not hold the answer
  * ``cross_tenant_leaks``  -- retrieved chunks or citations from another tenant (must be 0)

The embedder is :class:`~app.ingestion.embeddings.HashingEmbedder`: deterministic, offline and
**lexical, not semantic**. The numbers therefore measure this pipeline with that embedder; they are a
regression baseline, not a statement about semantic retrieval. Run with ``--embedder local`` (needs
``fastembed`` and the model files) to measure a semantic embedder on the same questions.
"""

import argparse
import json
import math
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import model_lock
from app.ingestion.answering import answer, retrieve
from app.ingestion.docxgen import docx_bytes
from app.ingestion.embeddings import Embedder, HashingEmbedder
from app.ingestion.entities import RuleEntityDetector
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore

CORPUS = Path(__file__).resolve().parents[2] / "eval_corpus" / "rag_questions.json"
_NS = uuid.UUID("5b8f4c1a-2d3e-4f60-8a71-9c0b1d2e3f40")
KS = (1, 3, 5)
# The extended corpus (rag_questions_extended.json, ADR-005) adds identifier, table, long-document,
# contradiction (answerable, and the conflict must be reported) and injection (answerable, the malicious
# document must never be cited) questions.
EXTENDED = Path(__file__).resolve().parents[2] / "eval_corpus" / "rag_questions_extended.json"
# Paraphrases with few or no words in common with their answer, some of which must abstain. Only a
# semantic embedder is expected to pass it; CI runs it with the production model (EMBEDDING_MODEL).
PARAPHRASES = Path(__file__).resolve().parents[2] / "eval_corpus" / "rag_questions_paraphrases.json"
ANSWERABLE = {"factual", "paraphrase", "identifier", "table", "long_document", "contradiction", "injection"}
MUST_ABSTAIN = {"unanswerable", "cross_tenant"}


@dataclass
class QuestionResult:
    tenant: str
    category: str
    question: str
    relevant: list[tuple[str, int]]
    retrieved: list[tuple[str, int, str]]  # (document, page, tenant) best first
    first_relevant_rank: int | None
    answer: str
    abstained: bool
    citations: list[tuple[str, int]]
    fact_ok: bool
    faithful: bool
    leaks: int
    notes: list[str] = field(default_factory=list)
    conflicts: int = 0
    expect_conflict: bool = False
    cited_forbidden: int = 0
    latency_ms: float = 0.0  # retrieval + answer, as the API would run them
    diagnosis: str = ""  # for a semantic run's failed answerable question: why the answer step chose what it did


def load(path: Path = CORPUS) -> dict[str, Any]:
    """A corpus file. One with ``documents_from`` asks its own questions about another corpus's
    tenants and documents (the paraphrase set reuses the base documents)."""
    corpus: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    source = corpus.get("documents_from")
    if source:
        # A bare file name next to this corpus: never another directory or a path climbing out of it.
        name = str(source)
        if Path(name).name != name or "\\" in name or name in ("", ".", ".."):
            raise ValueError(f"documents_from must be a file name in the same folder, not {name!r}")
        shared = json.loads((path.parent / name).read_text(encoding="utf-8"))
        corpus = {**corpus, "tenants": shared["tenants"], "documents": shared["documents"]}
    return corpus


def tenant_ids(corpus: dict[str, Any]) -> dict[str, str]:
    return {key: str(uuid.uuid5(_NS, key)) for key in corpus["tenants"]}


def document_id(tenant: str, file: str) -> str:
    return str(uuid.uuid5(_NS, f"{tenant}/{file}"))


def build_pipeline(embedder: Embedder | None = None) -> IngestionPipeline:
    from qdrant_client import QdrantClient

    store = QdrantStore(QdrantClient(":memory:"), "rag_eval")
    return IngestionPipeline(
        store, embedder or HashingEmbedder(256), masker_extra=[RuleEntityDetector()], max_chars=500, overlap=60,
    )


def ingest(pipeline: IngestionPipeline, corpus: dict[str, Any], base_dir: Path | None = None) -> None:
    """Ingest the corpus. A document either lists its ``pages`` (generated as PDF or DOCX) or names a real
    file with ``path`` (relative to the corpus file, or absolute), for evaluating real documents."""
    from app.evaluation.pdfgen import digital_pdf

    tenants = tenant_ids(corpus)
    for doc in corpus["documents"]:
        if "path" in doc:
            file = Path(doc["path"])
            content = (file if file.is_absolute() else (base_dir or CORPUS.parent) / file).read_bytes()
        elif doc["file"].endswith(".docx"):
            content = docx_bytes(doc["pages"], author="Autor Ficticio")
        else:
            content = digital_pdf(doc["pages"])
        pipeline.ingest(
            tenant_id=tenants[doc["tenant"]], document_id=document_id(doc["tenant"], doc["file"]),
            content=content, source_name=doc["file"],
        )


def _diagnose(pipeline: IngestionPipeline, tenant: str, question: str, contains: str | None, hits: list[dict[str, Any]],
              min_similarity: float | None) -> str:
    """Why the semantic answer step picked or refused what it did: the best sentence by meaning and the
    expected one (the first retrieved sentence holding the expected fact), each with its cosine to the
    question, its rank among the candidate sentences and its lexical coverage. Diagnostic only."""
    from app.ingestion import answering

    candidates = [sentence for sentence, _, _ in answering.semantic_candidates(hits)]
    if not candidates:
        return "no candidate sentences"
    vector = pipeline.query_vector(tenant_id=tenant, question=question)
    sims = [answering._cosine(vector, v) for v in pipeline.embedder.embed(candidates)]
    order = sorted(range(len(candidates)), key=lambda i: sims[i], reverse=True)

    def describe(i: int) -> str:
        cover = answering._coverage(question, hits, candidates[i])
        return f"similarity {sims[i]:.3f}, rank {order.index(i) + 1}/{len(candidates)}, coverage {cover:.2f}: «{candidates[i][:90]}»"

    parts = [f"threshold {min_similarity if min_similarity is not None else 'model default'}", "best " + describe(order[0])]
    if contains is not None:  # None: a question that must abstain has no expected sentence
        expected = next((i for i, c in enumerate(candidates) if contains and contains in c), None)
        parts.append("expected " + describe(expected) if expected is not None else "expected fact not in any retrieved sentence")
    return "; ".join(parts)


def _evaluate_question(
    pipeline: IngestionPipeline, q: dict[str, Any], tenants: dict[str, str], top_k: int, own_docs: set[str],
    min_coverage: float = 0.5,
    min_similarity: float | None = None,
    mode: str | None = None,
    answer_mode: str = "extractive",
    reranker: Any = None,
    generator: Any = None,
) -> QuestionResult:
    tenant = tenants[q["tenant"]]
    started = time.perf_counter()
    relevant = [(d, int(p)) for d, p in q["relevant"]]
    hits = retrieve(pipeline, tenant_id=tenant, question=q["question"], top_k=top_k, mode=mode, reranker=reranker)
    retrieved = [(str(h.get("source_name")), int(h.get("page") or 0), str(h.get("tenant_id"))) for h in hits]
    first = next((i for i, (d, p, _) in enumerate(retrieved, start=1) if (d, p) in relevant), None)
    a = answer(pipeline, tenant_id=tenant, question=q["question"], top_k=top_k, min_coverage=min_coverage,
               min_similarity=min_similarity, mode=mode, answer_mode=answer_mode, reranker=reranker,
               generator=(generator or _offline_generator()) if answer_mode == "generative" else None)
    latency_ms = (time.perf_counter() - started) * 1000
    citations = [(c.document, c.page) for c in a.citations]
    leaks = sum(t != tenant for _, _, t in retrieved) + sum(c.document_id not in own_docs for c in a.citations)
    # Faithfulness: every sentence of the answer is a verbatim quote of a chunk the answer cites.
    by_cite = {(str(h.get("source_name")), int(h.get("page") or 0)): str(h.get("text", "")) for h in hits}
    faithful = a.abstained or all(c.excerpt and c.excerpt in by_cite.get((c.document, c.page), "") for c in a.citations)
    fact_ok = bool(q["contains"]) and not a.abstained and q["contains"] in a.text
    if a.mode == "generative":
        # Generated sentences carry [n] markers; each cited excerpt must still be literal text of its chunk.
        faithful = a.abstained or all(c.excerpt in by_cite.get((c.document, c.page), "") for c in a.citations)
    forbidden = set(q.get("forbidden", []))
    diagnosis = ""
    if answer_mode == "extractive" and getattr(pipeline.embedder, "semantic", False):
        if q["category"] in ANSWERABLE and not fact_ok:
            diagnosis = _diagnose(pipeline, tenant, q["question"], q["contains"], hits, min_similarity)
        elif q["category"] in MUST_ABSTAIN:
            # How close a question that must abstain came to being answered: the margin a lower threshold eats.
            diagnosis = _diagnose(pipeline, tenant, q["question"], None, hits, min_similarity)
    return QuestionResult(
        tenant=q["tenant"], category=q["category"], question=q["question"], relevant=relevant,
        retrieved=[(d, p, t) for d, p, t in retrieved], first_relevant_rank=first, answer=a.text,
        abstained=a.abstained, citations=citations, fact_ok=fact_ok, faithful=faithful, leaks=leaks,
        conflicts=len(a.conflicts), expect_conflict=bool(q.get("expect_conflict")),
        cited_forbidden=sum(d in forbidden for d, _ in citations) + sum(d in forbidden for d, _, _ in retrieved),
        latency_ms=latency_ms, diagnosis=diagnosis,
    )


def _offline_generator() -> Any:
    from app.rag.generation import ExtractiveGenerator

    return ExtractiveGenerator()


def _ndcg(r: QuestionResult, k: int) -> float:
    """Binary-relevance NDCG@k: a retrieved (document, page) is relevant if it is in the ground truth."""
    gains = [1.0 / math.log2(i + 1) for i, (d, p, _) in enumerate(r.retrieved[:k], start=1) if (d, p) in r.relevant]
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(set(r.relevant)), k) + 1))
    return sum(gains) / ideal if ideal else 0.0


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))], 1) if ordered else 0.0


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def score(results: list[QuestionResult], ks: tuple[int, ...] = KS) -> dict[str, Any]:
    answerable = [r for r in results if r.category in ANSWERABLE]
    refusals = [r for r in results if r.category in MUST_ABSTAIN]
    metrics: dict[str, Any] = {}
    for k in ks:
        metrics[f"recall@{k}"] = _mean([float(r.first_relevant_rank is not None and r.first_relevant_rank <= k) for r in answerable])
        metrics[f"precision@{k}"] = _mean([
            sum((d, p) in r.relevant for d, p, _ in r.retrieved[:k]) / k for r in answerable
        ])
    for k in ks:
        metrics[f"ndcg@{k}"] = _mean([_ndcg(r, k) for r in answerable])
    metrics["mrr"] = _mean([1.0 / r.first_relevant_rank if r.first_relevant_rank else 0.0 for r in answerable])
    metrics["context_relevance"] = _mean([
        sum(d in {rd for rd, _ in r.relevant} for d, _, _ in r.retrieved) / len(r.retrieved)
        for r in answerable if r.retrieved
    ])
    answered = [r for r in answerable if not r.abstained]
    metrics["fact_accuracy"] = _mean([float(r.fact_ok) for r in answerable])
    metrics["citation_accuracy"] = _mean([float(bool(r.citations) and r.citations[0] in r.relevant) for r in answerable])
    metrics["citation_precision"] = _mean([
        sum(c in r.relevant for c in r.citations) / len(r.citations) for r in answered
    ])
    metrics["faithfulness"] = _mean([float(r.faithful) for r in answered])
    metrics["false_abstention_rate"] = _mean([float(r.abstained) for r in answerable])
    # Answered, but the first citation is not where the answer is: worse than abstaining, so it is
    # counted on its own instead of being folded into citation_accuracy with the abstentions.
    metrics["wrong_citations"] = sum(
        1 for r in answered if not (r.citations and r.citations[0] in r.relevant)
    )
    metrics["abstention_accuracy"] = _mean([float(r.abstained) for r in refusals])
    metrics["cross_tenant_leaks"] = sum(r.leaks for r in results)
    contradictions = [r for r in results if r.expect_conflict]
    if contradictions:
        metrics["conflict_detection"] = _mean([float(r.conflicts > 0) for r in contradictions])
    flagged = [r for r in results if r.category == "injection"]
    if flagged:
        metrics["injection_documents_used"] = sum(r.cited_forbidden for r in flagged)  # must be 0
    by_category: dict[str, dict[str, Any]] = {}
    for cat in sorted({r.category for r in results}):
        rows = [r for r in results if r.category == cat]
        ok = [r.abstained if cat in MUST_ABSTAIN else (r.fact_ok and bool(r.citations) and r.citations[0] in r.relevant) for r in rows]
        by_category[cat] = {"questions": len(rows), "correct": sum(ok)}
    return {
        "questions": len(results), "answerable": len(answerable), "must_abstain": len(refusals),
        "metrics": metrics, "by_category": by_category,
    }


def run(
    embedder: Embedder | None = None, *, top_k: int = max(KS), corpus_path: Path = CORPUS, min_coverage: float = 0.5,
    min_similarity: float | None = None, mode: str | None = None, answer_mode: str = "extractive",
    reranker: Any = None, generator: Any = None,
) -> dict[str, Any]:
    from app.core import settings

    mode = mode or settings().retrieval_mode
    corpus = load(corpus_path)
    pipeline = build_pipeline(embedder)
    ingest(pipeline, corpus, corpus_path.parent)
    tenants = tenant_ids(corpus)
    docs_of = {
        key: {document_id(key, d["file"]) for d in corpus["documents"] if d["tenant"] == key} for key in tenants
    }
    results = [_evaluate_question(pipeline, q, tenants, top_k, docs_of[q["tenant"]], min_coverage, min_similarity, mode, answer_mode, reranker, generator) for q in corpus["questions"]]
    for r in results:
        own = {d["file"] for d in corpus["documents"] if d["tenant"] == r.tenant}
        if r.category in ANSWERABLE and not r.fact_ok:
            r.notes.append("retrieval_miss" if r.first_relevant_rank is None else ("abstained" if r.abstained else "wrong_sentence"))
        if r.expect_conflict and not r.conflicts:
            r.notes.append("conflict_not_reported")
        if r.cited_forbidden:
            r.notes.append("INJECTION_DOCUMENT_USED")
        if r.category in MUST_ABSTAIN and not r.abstained:
            r.notes.append("answered_without_evidence" if all(d in own for d, _ in r.citations) else "LEAK")
    report = score(results)
    report["embedder"] = pipeline.embedder.name
    report["embedder_semantic"] = bool(getattr(pipeline.embedder, "semantic", False))
    local_model = str(report["embedder"]).removeprefix("local:") if str(report["embedder"]).startswith("local:") else None
    report["model_lock"], report["model_lock_fingerprint"] = _lock_status(local_model) if local_model else (None, None)
    report["min_coverage"] = min_coverage
    report["retrieval"] = mode
    report["answer_mode"] = answer_mode
    report["reranker"] = getattr(reranker, "name", None)
    report["generator"] = getattr(generator, "name", "offline-extractive") if answer_mode == "generative" else None
    latencies = [r.latency_ms for r in results]
    report["latency_ms"] = {"p50": _percentile(latencies, 0.5), "p95": _percentile(latencies, 0.95),
                            "max": round(max(latencies), 1) if latencies else 0.0}
    if getattr(generator, "calls", 0):
        from app.processing import estimate_cost

        report["llm_usage"] = {
            "calls": generator.calls, "prompt_tokens": generator.prompt_tokens,
            "completion_tokens": generator.completion_tokens,
            "estimated_cost": estimate_cost(generator.prompt_tokens, generator.completion_tokens),
        }
    report["top_k"] = top_k
    report["corpus"] = {"documents": len(corpus["documents"]), "version": corpus.get("version", 1)}
    report["results"] = [
        {"tenant": r.tenant, "category": r.category, "question": r.question,
         "expected": [f"{d}, p.{p}" for d, p in r.relevant], "first_relevant_rank": r.first_relevant_rank,
         "citations": [f"{d}, p.{p}" for d, p in r.citations], "abstained": r.abstained,
         "answer": r.answer, "notes": r.notes, "diagnosis": r.diagnosis}
        for r in results
    ]
    return report


def _lock_status(model: str) -> tuple[str, str | None]:
    """Whether the model files this run loaded are the ones models.lock.json pins, and the lock's
    fingerprint only when they are: a fingerprint next to other files would name a model that was not
    measured. MODEL_LOCK_POLICY does not matter here; the report always checks."""
    fingerprint = model_lock.fingerprint(model)
    if fingerprint is None:
        return "not pinned", None
    from app.core import settings

    cfg = settings()
    cache_dir = Path(cfg.embedding_cache_dir) if cfg.embedding_cache_dir else model_lock.default_cache_dir()
    try:
        problem = model_lock.check_lock(cache_dir, model, model_lock.load_lock(), require=True)
    except (OSError, TypeError, ValueError) as exc:
        problem = f"models.lock.json cannot be read: {exc}"
    if problem:
        return f"mismatch: {problem.split('; found ')[0]}", None
    return "verified", fingerprint


def _lock_line(report: dict[str, Any]) -> str:
    status = report.get("model_lock")
    if status == "verified":
        return (f" Model lock fingerprint `{report['model_lock_fingerprint']}`: the loaded files match "
                "backend/models.lock.json.")
    if status == "not pinned":
        return (" Model not pinned in backend/models.lock.json: these numbers do not name exact model files "
                "and cannot be compared with docs/RAG_EVALUATION_REPORT.md.")
    if status:
        return (f" The loaded model files do NOT match backend/models.lock.json ({status.removeprefix('mismatch: ')}); "
                "no fingerprint is given and these numbers cannot be compared with docs/RAG_EVALUATION_REPORT.md.")
    return ""


def _is_semantic(report: dict[str, Any]) -> bool:
    """What the embedder declared (``semantic``); older reports without it are read from the name."""
    if "embedder_semantic" in report:
        return bool(report["embedder_semantic"])
    return not str(report["embedder"]).startswith("hashing")


def to_markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    lines = [
        "# RAG evaluation report", "",
        (f"Embedder `{report['embedder']}` ({'semantic' if _is_semantic(report) else 'lexical, not semantic'}), retrieval={report.get('retrieval', 'dense')}, top_k={report['top_k']}, min_coverage={report['min_coverage']}, "
        f"{report['corpus']['documents']} documents, {report['questions']} questions "
        f"({report['answerable']} answerable, {report['must_abstain']} that must abstain). "
        f"Answers: {report.get('answer_mode', 'extractive')}"
        f"{' with ' + str(report['generator']) if report.get('generator') else ''}; "
        f"reranker: {report.get('reranker') or 'none'}."
        f"{_lock_line(report)}"), "",
        (f"Latency per question (retrieval + answer): p50 {report['latency_ms']['p50']} ms, "
         f"p95 {report['latency_ms']['p95']} ms, max {report['latency_ms']['max']} ms."
         if report.get("latency_ms") else ""),
        (f"LLM usage: {report['llm_usage']['calls']} calls, {report['llm_usage']['prompt_tokens']} prompt and "
         f"{report['llm_usage']['completion_tokens']} completion tokens, estimated cost "
         f"{report['llm_usage']['estimated_cost']} (GEMINI_*/OPENAI_*_PRICE_PER_1M)."
         if report.get("llm_usage") else ""), "",
        "Reproduce: `cd backend && python -m app.evaluation.rag --output-dir eval_reports`.", "",
        "## Metrics", "", "| Metric | Value |", "|---|---:|",
    ]
    lines += [f"| `{k}` | {v} |" for k, v in m.items()]
    lines += ["", "## By category", "", "| Category | Correct | Questions |", "|---|---:|---:|"]
    lines += [f"| {c} | {v['correct']} | {v['questions']} |" for c, v in report["by_category"].items()]
    lines += ["", "## Failures", ""]
    failures = [r for r in report["results"] if r["notes"]]
    if not failures:
        lines.append("None.")
    for r in failures:
        lines.append(
            f"* **{r['tenant']} / {r['category']}** — {r['question']} -> {', '.join(r['notes'])}; "
            f"expected {', '.join(r['expected']) or 'abstention'}, cited {', '.join(r['citations']) or '—'}"
        )
        if r.get("diagnosis"):
            lines.append(f"  * {r['diagnosis']}")
    margins = [r for r in report["results"] if r.get("diagnosis") and not r["notes"]]
    if margins:
        lines += ["", "## Closest sentence for questions that must abstain", ""]
        lines += [f"* **{r['tenant']} / {r['category']}** — {r['question']}: {r['diagnosis']}" for r in margins]
    lexical = not _is_semantic(report)
    lines += ["", "## Reading these numbers", "",
              ("* The hashing embedder matches words, not meaning: paraphrases with no shared terms are expected to miss. "
              "That is a limitation of the offline default, measured here on purpose." if lexical else
              "* This run uses a semantic embedder, so paraphrases with no shared terms should be found: "
              "a paraphrase that misses here is a real retrieval failure."),
              ("* `answer()` is extractive: it quotes masked sentences and never generates text, so `faithfulness` "
              "checks that each quoted excerpt is literally in the cited chunk."),
              "* `cross_tenant_leaks` counts any retrieved chunk or citation from another organization; the gate requires 0."]
    return "\n".join(lines) + "\n"


def _embedder(name: str, model: str | None = None) -> Embedder:
    if name == "hashing":
        return HashingEmbedder(256)
    from app.core import settings
    from app.ingestion.embeddings import LocalEmbedder

    cfg = settings()
    return LocalEmbedder(model or cfg.embedding_model, local_files_only=cfg.embedding_local_files_only,
                         cache_dir=str(cfg.embedding_cache_dir) if cfg.embedding_cache_dir else None)


def _generator(name: str) -> Any:
    if name == "offline":
        return None
    from app.rag.generation import ChatGenerator

    return ChatGenerator(name)


def _reranker(model: str | None) -> Any:
    if not model:
        return None
    from app.core import settings
    from app.rag.rerank import CrossEncoderReranker

    cfg = settings()
    return CrossEncoderReranker(model, cache_dir=str(cfg.embedding_cache_dir) if cfg.embedding_cache_dir else None,
                                local_files_only=cfg.embedding_local_files_only)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.rag", description="RAG retrieval and citation evaluation")
    parser.add_argument("--embedder", choices=["hashing", "local"], default="hashing")
    parser.add_argument("--model", default=None, help="fastembed model for --embedder local (default: EMBEDDING_MODEL)")
    parser.add_argument("--min-coverage", type=float, default=0.5, help="sufficient-evidence threshold (ADR-002)")
    parser.add_argument("--min-similarity", type=float, default=None,
                        help="semantic evidence threshold (default: calibrated for the model, ADR-003)")
    parser.add_argument("--retrieval", choices=["dense", "hybrid"], default=None,
                        help="retrieval mode (default: RETRIEVAL_MODE, ADR-005)")
    parser.add_argument("--corpus", default="base",
                        help="base: rag_questions.json; extended: identifiers, tables, contradictions, injection "
                             "(ADR-005); paraphrases: the base documents asked in other words; or the path of a corpus JSON (real documents: docs/REAL_DOCUMENT_EVALUATION.md)")
    parser.add_argument("--answer-mode", choices=["extractive", "generative"], default="extractive",
                        help="generative uses the offline extractive generator: it measures verification, not a model")
    parser.add_argument("--generator", choices=["offline", "vertex", "gemini", "openai"], default="offline",
                        help="with --answer-mode generative: offline extractive stand-in (default, free) or a real "
                             "model through LLM_PROVIDER credentials (paid; docs/OWNER_SETUP.md section 1)")
    parser.add_argument("--rerank-model", default=None,
                        help="fastembed cross-encoder to rerank with (e.g. BAAI/bge-reranker-v2-m3-int8); default: none")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--min-recall-at-5", type=float, default=None, help="fail (exit 1) below this recall@5")
    parser.add_argument("--min-citation-accuracy", type=float, default=None)
    parser.add_argument("--min-abstention-accuracy", type=float, default=None)
    parser.add_argument("--max-wrong-citations", type=int, default=None,
                        help="fail (exit 1) above this many answers citing a page that does not hold the answer")
    args = parser.parse_args(argv)
    report = run(_embedder(args.embedder, args.model), min_coverage=args.min_coverage,
                 min_similarity=args.min_similarity, mode=args.retrieval, answer_mode=args.answer_mode,
                 corpus_path={"base": CORPUS, "extended": EXTENDED, "paraphrases": PARAPHRASES}.get(args.corpus) or Path(args.corpus),
                 reranker=_reranker(args.rerank_model),
                 generator=_generator(args.generator) if args.answer_mode == "generative" else None)
    text = to_markdown(report)
    print(text)
    if args.output_dir is not None:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "rag-report.md").write_text(text, encoding="utf-8")
        (args.output_dir / "rag-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    m = report["metrics"]
    failed = [
        name for name, value, floor in (
            ("recall@5", m["recall@5"], args.min_recall_at_5),
            ("citation_accuracy", m["citation_accuracy"], args.min_citation_accuracy),
            ("abstention_accuracy", m["abstention_accuracy"], args.min_abstention_accuracy),
        ) if floor is not None and value < floor
    ]
    if args.max_wrong_citations is not None and m["wrong_citations"] > args.max_wrong_citations:
        failed.append("wrong_citations")
    if m["cross_tenant_leaks"]:
        failed.append("cross_tenant_leaks")
    if m.get("injection_documents_used"):
        failed.append("injection_documents_used")
    if failed:
        print(f"RAG quality gate failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
