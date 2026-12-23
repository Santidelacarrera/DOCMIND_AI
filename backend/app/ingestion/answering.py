"""Answers that always say where they came from.

``answer()`` is **extractive and local**: it retrieves the tenant's most relevant chunks,
picks the sentences that share the most terms with the question and returns them verbatim
(masked text), each tied to a :class:`Citation` -- document name, document id and page.
It uses no language model and makes no network call, so it costs nothing and cannot invent a
fact: the worst case is "not found".

Invariant (enforced in ``Answer.__post_init__`` and tested): an answer either has at least one
citation with a document and a page >= 1, or it is an explicit abstention with none. There is no
third state in which text is returned without a source.
"""

import logging
import math
import re
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.ingestion.chunking import parse_tenant
from app.ingestion.pipeline import IngestionPipeline
from app.metrics import RETRIEVAL_DURATION_SECONDS
from app.rag import conflicts as conflict_detection
from app.rag import lexical
from app.rag import rerank as reranking
from app.rag.fusion import reciprocal_rank_fusion
from app.rag.safety import detect_prompt_injection, has_active_content

logger = logging.getLogger("docmind.rag")

ABSTENTION = "No encontré información sobre eso en los documentos disponibles."
_STOP = frozenset(
    ["a", "al", "algo", "algunos", "ante", "como", "con", "contra", "cual", "cuando", "de", "del", "desde", "donde", "el", "ella", "ellos", "en", "entre", "era", "es", "esa", "ese", "eso", "esta", "este", "esto", "fue", "ha", "hay", "la", "las", "le", "les", "lo", "los", "me", "mi", "mis", "muy", "no", "nos", "o", "para", "pero", "por", "que", "quien", "se", "ser", "si", "sin", "sobre", "su", "sus", "te", "todo", "un", "una", "uno", "unos", "y", "ya", "the", "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "has", "have", "how", "in", "is", "it", "its", "of", "on", "or", "that", "the", "their", "there", "this", "to", "was", "were", "what", "when", "where", "which", "who", "will", "with", "cuál", "cuáles", "cuánto", "cuántos", "cuántas", "qué", "quién"]
)
_WORD = re.compile(r"[\wáéíóúñü]+", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
EXCERPT_CHARS = 300  # bound on the quoted supporting sentence returned with each citation
# Semantic evidence thresholds, measured per model with app.evaluation.rag (ADR-003). Similarity
# scales differ between models: bge-small-en scores unrelated Spanish sentences above 0.5, so a
# threshold is only trusted for the model it was measured on. Others use the lexical rule.
CALIBRATED_SIMILARITY = {
    "local:sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 0.5,
}


@dataclass(frozen=True)
class Citation:
    document_id: str
    document: str  # display name of the source file
    page: int
    page_basis: str  # "explicit" or "estimated" (Word documents without page breaks)
    score: float
    # Locates the supporting fragment: the chunk's position in the document and the verbatim
    # (masked) sentence quoted from it. Optional so callers built before they existed still work.
    chunk_index: int | None = None
    excerpt: str = ""

    def __post_init__(self) -> None:
        if not self.document_id or not self.document or self.page < 1:
            raise ValueError("CITATION_INCOMPLETE")

    def label(self) -> str:
        approx = "~" if self.page_basis == "estimated" else ""
        return f"{self.document}, p.{approx}{self.page}"


@dataclass(frozen=True)
class Answer:
    question: str
    text: str
    citations: tuple[Citation, ...] = field(default_factory=tuple)
    abstained: bool = False
    # Possible disagreements (dates, figures, negation) between a cited source and another retrieved
    # one (app.rag.conflicts). Not semantic; for a person to review. Empty when none were found.
    conflicts: tuple[conflict_detection.Conflict, ...] = field(default_factory=tuple)
    # "extractive" (quoted sentences) or "generative" (model wording, every sentence verified against
    # the passage it cites; app.rag.generation). ``dropped_claims``: generated sentences removed
    # because no cited passage supported them.
    mode: str = "extractive"
    dropped_claims: int = 0

    def __post_init__(self) -> None:
        if self.abstained == bool(self.citations):
            raise ValueError("ANSWER_WITHOUT_SOURCE" if not self.abstained else "ABSTENTION_WITH_CITATIONS")


def _stem(word: str) -> str:
    """Crude prefix stem (es/en): ``solicitudes``/``solicitan``/``solicitar`` meet at ``solici``."""
    word = unicodedata.normalize("NFKD", word.lower())
    word = "".join(c for c in word if not unicodedata.combining(c))
    return word[:6]


def tokens(text: str) -> list[str]:
    """Content-term stems in order, repeats kept: what BM25 counts (``terms`` is the set of them)."""
    return [_stem(w) for w in _WORD.findall(text) if len(w) > 2 and w.lower() not in _STOP]


def terms(text: str) -> set[str]:
    return set(tokens(text))


# A reference code (QK-2290, INV-2026-0042) counts as one whole term. The word tokenizer splits it and
# drops a short letter part ("QK"), so on its own it cannot tell QK-2290 from any other code ending in
# 2290. Codes are compared in compact form, so QK-2290, QK2290, QK 2290 and QK.2290 are the same code
# (app.rag.text.reference_codes).
def identifiers(text: str) -> set[str]:
    from app.rag.text import reference_codes

    return reference_codes(text)


def _answer_terms(text: str) -> set[str]:
    """Terms that decide whether a sentence answers: content-word stems plus whole reference codes.

    The words a code is written with ("2290" in "QK-2290", "qk2290" in "QK2290") are left out, so a
    code is one term however it is spelled, and its number alone does not match another code that
    ends the same (ZX-2290). Only the code's own parts are left out, not every word they contain."""
    from app.rag.text import reference_code_parts

    codes = identifiers(text)
    pieces = {_stem(part) for part in reference_code_parts(text)} | {_stem(code) for code in codes}
    return {t for t in terms(text) if t not in pieces} | codes


# A code the question names counts double: it says which record is meant, which a rare word alone
# cannot (QK-2290 against every other expediente in the same registry).
_CODE_WEIGHT = 2.0


def _weights(question: str, wanted: set[str], hits: Sequence[dict[str, Any]]) -> dict[str, float]:
    """Rarity weight of each question term among the retrieved chunks (see _best_sentences)."""
    per_chunk = [_answer_terms(str(h.get("text", ""))) for h in hits]
    codes = identifiers(question)
    return {
        t: math.log(1 + len(hits) / max(1, sum(t in c for c in per_chunk))) * (_CODE_WEIGHT if t in codes else 1.0)
        for t in wanted
    }


def _best_sentences(
    question: str, hits: Sequence[dict[str, Any]], limit: int = 2, min_coverage: float = 0.0,
) -> list[tuple[str, dict[str, Any]]]:
    """The sentence(s) that best match the question.

    Terms are weighted by rarity among the retrieved chunks (a word present in every chunk,
    like "vacaciones" in a vacation policy, says little about which sentence answers); a second
    sentence is added only if it is nearly as good as the first.

    **Sufficient evidence.** The best sentence must cover at least ``min_coverage`` of the
    question's total term weight, or nothing is returned and the caller abstains. A term found
    in no retrieved chunk keeps the highest weight, so a question about something the documents
    never mention cannot be "answered" by a sentence that only shares a generic word.
    """
    wanted = _answer_terms(question)
    weight = _weights(question, wanted, hits)
    total = sum(weight.values())

    def coverage(sentence: str) -> float:
        return sum(weight[t] for t in wanted & _answer_terms(sentence)) / total if total else 0.0

    scored: list[tuple[float, int, str, dict[str, Any]]] = []
    for rank, hit in enumerate(hits):
        for sentence in (s.strip() for s in _SENTENCE.split(str(hit.get("text", "")))):
            if len(sentence) <= 15 or has_active_content(sentence):
                continue
            overlap = sum(weight[t] for t in wanted & _answer_terms(sentence))
            if overlap:
                scored.append((overlap + 0.1 * float(hit.get("score", 0.0)), -rank, sentence, hit))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    if not scored or total <= 0 or coverage(scored[0][2]) < min_coverage:
        return []
    return _pick(scored, limit, 0.75)


def _pick(
    scored: list[tuple[float, int, str, dict[str, Any]]], limit: int, keep: float,
) -> list[tuple[str, dict[str, Any]]]:
    """Best-first sentences; a further one only if it scores at least ``keep`` x the best."""
    picked: list[tuple[str, dict[str, Any]]] = []
    for score, _, sentence, hit in scored:
        if picked and score < keep * scored[0][0]:
            break
        if all(sentence != p[0] for p in picked):
            picked.append((sentence, hit))
        if len(picked) == limit:
            break
    return picked


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


def semantic_candidates(hits: Sequence[dict[str, Any]]) -> list[tuple[str, int, dict[str, Any]]]:
    """The sentences the semantic answer step may quote, with the rank of their hit: long enough to say
    something and free of active content. Shared with the evaluation's diagnosis so both see the same list."""
    return [
        (sentence, rank, hit)
        for rank, hit in enumerate(hits)
        for sentence in (s.strip() for s in _SENTENCE.split(str(hit.get("text", ""))))
        if len(sentence) > 15 and not has_active_content(sentence)
    ]


def _best_sentences_semantic(
    question: str, hits: Sequence[dict[str, Any]], question_vector: Sequence[float],
    embed: Callable[[list[str]], list[list[float]]], *, limit: int = 2,
    min_coverage: float = 0.5, min_similarity: float = 0.5,
) -> list[tuple[str, dict[str, Any]]]:
    """Like :func:`_best_sentences`, ranked by meaning (cosine with the question vector).

    Used only with a semantic embedder. Sufficient evidence: the best sentence covers at least
    ``min_coverage`` of the question's terms (the lexical rule) **or** is at least
    ``min_similarity`` similar in meaning, so a paraphrase with no shared words can be answered,
    while a sentence about something else still abstains (docs/decisions/ADR-003).
    """
    candidates = semantic_candidates(hits)
    if not candidates:
        return []
    vectors = embed([sentence for sentence, _, _ in candidates])
    scored = sorted(
        ((_cosine(question_vector, v), -rank, sentence, hit) for (sentence, rank, hit), v in zip(candidates, vectors, strict=True)),
        key=lambda t: (t[0], t[1]), reverse=True,
    )
    best = scored[0]
    if best[0] < min_similarity and _coverage(question, hits, best[2]) < min_coverage:
        return []
    return _pick(scored, limit, 0.95)


def _coverage(question: str, hits: Sequence[dict[str, Any]], sentence: str) -> float:
    """Share of the question's rarity-weighted terms that ``sentence`` contains (see _best_sentences)."""
    wanted = _answer_terms(question)
    weight = _weights(question, wanted, hits)
    total = sum(weight.values())
    return sum(weight[t] for t in wanted & _answer_terms(sentence)) / total if total else 0.0


def answer(
    pipeline: IngestionPipeline,
    *,
    tenant_id: str,
    question: str,
    top_k: int = 4,
    min_score: float = 0.05,
    is_live: Callable[[str], bool] | None = None,
    project_id: str | None = None,
    project_ids: Sequence[str] | None = None,
    document_ids: Sequence[str] | None = None,
    min_coverage: float = 0.5,
    min_similarity: float | None = None,
    mode: str | None = None,
    detect_conflicts: bool = True,
    answer_mode: str = "extractive",
    generator: Any = None,
    generation_threshold: float = 0.95,
    context_chars: int = 6000,
    memory: str | None = None,
    require_named_terms: bool = True,
    reranker: Any = "configured",
    few_shot_examples: Sequence[tuple[str, str]] | None = None,
) -> Answer:
    """Answer ``question`` from this tenant's documents only.

    Scope, at most one of the two (neither = the whole tenant, which internal callers and the tests use;
    every endpoint passes one):

    * ``project_id``: one case. The vector query carries that condition.
    * ``project_ids``: the cases the caller may read. An empty list abstains without querying.

    Each hit is checked against the scope again, so a chunk without a project, or with another one,
    is never used. ``is_live(document_id)`` drops hits whose document was deleted but whose vectors are
    still waiting in the deletion outbox: a deleted document is never cited.

    ``min_coverage`` is the sufficient-evidence threshold (see :func:`_best_sentences`); the API
    passes ``ASK_MIN_EVIDENCE_COVERAGE``. 0 restores the old "any shared term" behaviour.
    With a semantic embedder (``embedder.semantic``) that has a threshold -- ``min_similarity``
    (``ASK_MIN_SEMANTIC_SIMILARITY``) or, when that is ``None``, its entry in
    :data:`CALIBRATED_SIMILARITY` -- sentences are ranked by meaning and that similarity is a second
    way to be sufficient evidence. Without a threshold the lexical rule alone applies.

    ``mode`` is the retrieval mode (``"dense"`` or ``"hybrid"``, see :func:`retrieve`); ``None`` uses
    ``RETRIEVAL_MODE``. With ``detect_conflicts`` the answer lists possible disagreements between a
    cited page and another retrieved one (:mod:`app.rag.conflicts`); the quoted text is unchanged.

    ``answer_mode="generative"`` (``ASK_MODE``) asks ``generator`` to word the answer from the
    retrieved passages and keeps only the sentences verified against the passage they cite
    (:mod:`app.rag.generation`). Before generating, a question naming something (a capitalised name or
    an identifier) that appears in no retrieved passage abstains (:mod:`app.rag.entities`).
    """
    question = question.strip()
    from concurrent.futures import ThreadPoolExecutor

    from app.rag.reasoning import is_reasoning_llm, merge_multi_query_hits, plan_retrieval

    if answer_mode == "generative" and is_reasoning_llm(generator):
        from app.core import settings
        from app.rag.reasoning import order_hits_by_document

        plan = plan_retrieval(question, generator, memory=memory)
        broad_k = max(top_k, 16)
        search_jobs: list[tuple[str, str | None]] = [(q, mode) for q in plan.queries]
        if plan.hyde_passage:
            # HyDE excels at semantic/dense recall without polluting lexical BM25
            search_jobs.append((plan.hyde_passage, "dense"))

        def _run_branch(job: tuple[str, str | None]) -> list[dict[str, Any]]:
            q_text, branch_mode = job
            # Keep SQLAlchemy Session calls (is_live) on the caller thread; filter liveness right after join.
            return _retrieve(
                pipeline, tenant_id=tenant_id, question=q_text, top_k=broad_k, min_score=0.0,
                is_live=None, project_id=project_id, project_ids=project_ids, document_ids=document_ids,
                mode=branch_mode, reranker=None,
            )[0]

        if len(search_jobs) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(search_jobs)), thread_name_prefix="rag-ret") as pool:
                raw_batches = list(pool.map(_run_branch, search_jobs))
        else:
            raw_batches = [_run_branch(j) for j in search_jobs]

        # Enforce liveness check on the main request thread (safe for both PostgreSQL and SQLite sessions)
        if is_live is not None:
            live_cache: dict[str, bool] = {}

            def _cached_live(doc_id: str) -> bool:
                if doc_id not in live_cache:
                    live_cache[doc_id] = is_live(doc_id)
                return live_cache[doc_id]

            per_query_hits = [
                [h for h in batch if _cached_live(str(h.get("document_id")))]
                for batch in raw_batches
            ]
        else:
            per_query_hits = raw_batches

        active = reranking.configured() if reranker == "configured" else reranker
        cfg = settings()
        hits = merge_multi_query_hits(
            per_query_hits,
            limit=broad_k,
            rrf_k=cfg.retrieval_rrf_k,
            reranker=active,
            question=pipeline.mask_query(tenant_id=tenant_id, question=plan.standalone or question),
            rerank_fn=reranking.rerank,
            rerank_candidates=cfg.rerank_candidates,
        )
        if hits and hasattr(pipeline.store, "fetch_neighbors"):
            neighbors = pipeline.store.fetch_neighbors(
                tenant_id,
                hits[:8],
                radius=1,
                project_id=project_id,
                project_ids=project_ids,
                document_ids=document_ids,
            )
            seen_keys = {(str(h.get("document_id")), h.get("chunk_index")) for h in hits}
            for nb in neighbors:
                k = (str(nb.get("document_id")), nb.get("chunk_index"))
                if k in seen_keys:
                    continue
                if is_live is not None and not is_live(str(nb.get("document_id"))):
                    continue
                seen_keys.add(k)
                hits.append(nb)
        hits = order_hits_by_document(hits)
        return _generative(
            question, hits, generator, threshold=generation_threshold, context_chars=context_chars,
            detect_conflicts=detect_conflicts, memory=memory, few_shot_examples=few_shot_examples,
        )
    hits, vector = _retrieve(
        pipeline, tenant_id=tenant_id, question=question, top_k=top_k, min_score=min_score,
        is_live=is_live, project_id=project_id, project_ids=project_ids, document_ids=document_ids,
        mode=mode, reranker=reranker,
    )
    if answer_mode == "generative":
        return _generative(
            question, hits, generator, threshold=generation_threshold, context_chars=context_chars,
            detect_conflicts=detect_conflicts, memory=memory, few_shot_examples=few_shot_examples,
        )
    if answer_mode != "extractive":
        raise ValueError("UNKNOWN_ANSWER_MODE")
    if require_named_terms and hits:
        from app.rag.entities import missing_terms

        if missing_terms(question, [str(h.get("text", "")) for h in hits]):
            # The question names something (a capitalised name, an identifier such as "ZX-4471") that no
            # retrieved passage contains: any sentence quoted would be about something else.
            return Answer(question, ABSTENTION, (), True)
    threshold = min_similarity if min_similarity is not None else CALIBRATED_SIMILARITY.get(
        str(getattr(pipeline.embedder, "name", ""))
    )
    if vector is not None and threshold is not None and getattr(pipeline.embedder, "semantic", False):
        picked = _best_sentences_semantic(
            question, hits, vector, pipeline.embedder.embed,
            min_coverage=min_coverage, min_similarity=threshold,
        )
    else:
        picked = _best_sentences(question, hits, min_coverage=min_coverage)
    if not picked:
        return Answer(question, ABSTENTION, (), True)
    citations: list[Citation] = []
    for sentence, hit in picked:
        citation = Citation(
            document_id=str(hit["document_id"]), document=str(hit.get("source_name") or hit["document_id"]),
            page=int(hit.get("page") or hit.get("page_start") or 0), page_basis=str(hit.get("page_basis", "explicit")),
            score=round(float(hit.get("score", 0.0)), 4),
            chunk_index=_chunk_index(hit), excerpt=sentence[:EXCERPT_CHARS],
        )
        if all((citation.document_id, citation.page) != (c.document_id, c.page) for c in citations):
            citations.append(citation)
    text = " ".join(sentence for sentence, _ in picked)
    found = _conflicts(question, hits, citations) if detect_conflicts else ()
    return Answer(question, text, tuple(citations), False, found)


def _conflicts(
    question: str, hits: Sequence[dict[str, Any]], citations: Sequence[Citation],
) -> tuple[conflict_detection.Conflict, ...]:
    cited = {(c.document_id, c.page) for c in citations}
    return tuple(
        c for c in conflict_detection.detect(question, hits)
        if (c.a.document_id, c.a.page) in cited or (c.b.document_id, c.b.page) in cited
    )


def _citation(hit: dict[str, Any], excerpt: str) -> Citation:
    return Citation(
        document_id=str(hit["document_id"]), document=str(hit.get("source_name") or hit["document_id"]),
        page=int(hit.get("page") or hit.get("page_start") or 0), page_basis=str(hit.get("page_basis", "explicit")),
        score=round(float(hit.get("score", 0.0)), 4), chunk_index=_chunk_index(hit), excerpt=excerpt[:EXCERPT_CHARS],
    )


def _generative(
    question: str, hits: list[dict[str, Any]], generator: Any, *, threshold: float, context_chars: int,
    detect_conflicts: bool, memory: str | None = None,
    few_shot_examples: Sequence[tuple[str, str]] | None = None,
) -> Answer:
    """Generated wording, verified sentence by sentence. Markers ``[n]`` are renumbered to the
    position of the citation in ``Answer.citations``."""
    from app.rag.entities import missing_terms
    from app.rag.generation import generate_verified
    from app.rag.reasoning import is_reasoning_llm

    if generator is None:
        raise ValueError("GENERATOR_REQUIRED")
    if not hits or missing_terms(question, [str(h.get("text", "")) for h in hits]):
        return Answer(question, ABSTENTION, (), True, mode="generative")
    injection_hits = sum(1 for h in hits if detect_prompt_injection(str(h.get("text", ""))))
    if injection_hits:
        # Counts only: never log document text.
        logger.warning("prompt injection pattern detected in retrieved passages", extra={"passages": injection_hits})
    pre_conflicts = (
        conflict_detection.detect(question, hits)
        if detect_conflicts and is_reasoning_llm(generator)
        else []
    )
    result = generate_verified(
        question, hits, generator, max_chars=context_chars, threshold=threshold,
        memory=memory, conflicts=pre_conflicts, examples=few_shot_examples,
    )
    if not result.text:
        return Answer(question, ABSTENTION, (), True, mode="generative", dropped_claims=result.dropped)
    citations: list[Citation] = []
    position: dict[tuple[str, int], int] = {}
    sentences: list[str] = []
    for verdict in result.supported:
        cited_keys = []
        for index in verdict.citations:
            cited_hit = result.passages[index - 1].hit
            excerpt = verdict.evidence if index == verdict.passage else str(cited_hit.get("text", ""))
            citation = _citation(cited_hit, excerpt)
            key = (citation.document_id, citation.page)
            if key not in position:
                citations.append(citation)
                position[key] = len(citations)
            cited_keys.append(position[key])
        if not cited_keys:
            hit = result.passages[(verdict.passage or 1) - 1].hit
            citation = _citation(hit, verdict.evidence)
            key = (citation.document_id, citation.page)
            if key not in position:
                citations.append(citation)
                position[key] = len(citations)
            cited_keys.append(position[key])
        markers = "".join(f"[{n}]" for n in dict.fromkeys(cited_keys))
        sentences.append(f"{verdict.claim} {markers}")
    found = _conflicts(question, hits, citations) if detect_conflicts else ()
    return Answer(question, " ".join(sentences), tuple(citations), False, found, "generative", result.dropped)


def _chunk_index(hit: dict[str, Any]) -> int | None:
    value = hit.get("chunk_index")
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else None


def retrieve(
    pipeline: IngestionPipeline,
    *,
    tenant_id: str,
    question: str,
    top_k: int = 4,
    min_score: float = 0.05,
    is_live: Callable[[str], bool] | None = None,
    project_id: str | None = None,
    project_ids: Sequence[str] | None = None,
    document_ids: Sequence[str] | None = None,
    mode: str | None = None,
    reranker: Any = "configured",
) -> list[dict[str, Any]]:
    """The chunks ``answer()`` reads, best first, after every scope and liveness check.

    Exposed so the RAG evaluation (``app.evaluation.rag``) measures the exact production retrieval
    path instead of a copy of it. Same scope rules as :func:`answer`.

    ``mode="dense"``: the ``top_k`` nearest chunks. ``mode="hybrid"`` (ADR-005): up to
    ``RETRIEVAL_CANDIDATES`` chunks from vector search and as many from BM25 over the tenant's chunks
    (:mod:`app.rag.lexical`), fused with reciprocal rank fusion; a chunk found only lexically gets
    its stored vector's cosine as ``score`` so ``min_score`` applies to every hit alike.
    """
    return _retrieve(
        pipeline, tenant_id=tenant_id, question=question, top_k=top_k, min_score=min_score,
        is_live=is_live, project_id=project_id, project_ids=project_ids, document_ids=document_ids,
        mode=mode, reranker=reranker,
    )[0]


def _retrieve(
    pipeline: IngestionPipeline,
    *,
    tenant_id: str,
    question: str,
    top_k: int,
    min_score: float,
    is_live: Callable[[str], bool] | None,
    project_id: str | None,
    project_ids: Sequence[str] | None,
    document_ids: Sequence[str] | None = None,
    mode: str | None = None,
    reranker: Any = "configured",
) -> tuple[list[dict[str, Any]], list[float] | None]:
    """Hits plus the (masked) question vector, so ``answer()`` does not embed the question twice."""
    from app.core import settings

    if project_id is not None and project_ids is not None:
        raise ValueError("ONE_SCOPE_ONLY")
    cfg = settings()
    mode = mode or cfg.retrieval_mode
    if mode not in ("dense", "hybrid"):
        raise ValueError("UNKNOWN_RETRIEVAL_MODE")
    tenant = parse_tenant(tenant_id)
    project = parse_tenant(project_id) if project_id is not None else None
    allowed = {parse_tenant(p) for p in project_ids} if project_ids is not None else None
    scope = sorted(allowed) if allowed is not None else None
    allowed_docs = {parse_tenant(d) for d in document_ids} if document_ids is not None else None
    doc_scope = sorted(allowed_docs) if allowed_docs is not None else None
    question = question.strip()
    if not terms(question) or (allowed is not None and not allowed) or (allowed_docs is not None and not allowed_docs):
        return [], None
    started = time.perf_counter()
    vector = pipeline.query_vector(tenant_id=tenant, question=question)
    active = reranking.configured() if reranker == "configured" else reranker
    limit = top_k if mode == "dense" else max(top_k, cfg.retrieval_candidates)
    if active is not None:
        limit = max(limit, cfg.rerank_candidates)  # the cross-encoder needs candidates to reorder
    candidates = pipeline.store.search(
        tenant, vector, limit=limit, project_id=project, project_ids=scope, document_ids=doc_scope,
    )
    if mode == "hybrid":
        lexical_hits = lexical.search(
            pipeline.store, tenant, tokens(pipeline.mask_query(tenant_id=tenant, question=question)), tokens,
            limit=cfg.retrieval_candidates, ttl=cfg.retrieval_lexical_cache_seconds,
            max_chunks=cfg.retrieval_lexical_max_chunks, project_id=project, project_ids=scope,
            document_ids=doc_scope,
        )
        candidates = _fuse(pipeline, tenant, vector, candidates, lexical_hits, cfg.retrieval_rrf_k)
    hits = [
        h for h in candidates
        if h.get("score", 0.0) >= min_score and h.get("tenant_id") == tenant
        and (project is None or h.get("project_id") == project)
        and (allowed is None or h.get("project_id") in allowed)
        and (allowed_docs is None or str(h.get("document_id")) in allowed_docs)
        and (is_live is None or is_live(str(h.get("document_id"))))
    ]
    # Reranking only reorders hits that already passed every check above; it cannot add one.
    if active is not None:  # the question masked like the chunks it is compared with (no PII to the model)
        hits = reranking.rerank(active, pipeline.mask_query(tenant_id=tenant, question=question), hits,
                                candidates=cfg.rerank_candidates)
    hits = hits[:top_k]
    RETRIEVAL_DURATION_SECONDS.labels(mode).observe(time.perf_counter() - started)
    return hits, vector


def _fuse(
    pipeline: IngestionPipeline, tenant: str, vector: Sequence[float],
    dense: list[dict[str, Any]], sparse: list[dict[str, Any]], rrf_k: int,
) -> list[dict[str, Any]]:
    """Dense and lexical hits as one ranking (RRF). A chunk is identified by document and chunk index."""

    def key(hit: dict[str, Any]) -> tuple[str, object]:
        return str(hit.get("document_id")), hit.get("chunk_index")

    by_key: dict[tuple[str, object], dict[str, Any]] = {key(h): dict(h) for h in dense}
    lexical_only = [h for h in sparse if key(h) not in by_key]
    stored = pipeline.store.vectors(tenant, [str(h["_point_id"]) for h in lexical_only if h.get("_point_id")])
    for hit in lexical_only:
        point_vector = stored.get(str(hit.get("_point_id")))
        if point_vector is not None:  # a point removed since the corpus was cached is skipped
            by_key[key(hit)] = {**hit, "score": _cosine(vector, point_vector)}
    for hit in sparse:
        if key(hit) in by_key:
            by_key[key(hit)].setdefault("bm25", hit.get("bm25"))
    fused = reciprocal_rank_fusion(
        [[key(h) for h in dense], [key(h) for h in sparse if key(h) in by_key]], k=rrf_k,
    )
    out = []
    for chunk_key, rrf in fused:
        hit = {name: value for name, value in by_key[chunk_key].items() if name != "_point_id"}
        hit["rrf"] = round(rrf, 6)
        out.append(hit)
    return out
