"""RAG quality gate and the sufficient-evidence rule behind /ask.

The gate floors are the measured baseline of ``python -m app.evaluation.rag`` (hashing embedder,
see docs/evaluation/rag-report.md) minus no slack on the safety metrics: zero cross-tenant leaks,
every unanswerable or foreign question abstains, every quoted excerpt is in the chunk it cites.
"""

import json
import uuid
from typing import Any

import pytest

from app.evaluation import rag
from app.ingestion.answering import ABSTENTION, answer, retrieve
from app.ingestion.docxgen import docx_bytes
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore

pytest.importorskip("qdrant_client")


@pytest.fixture(scope="module")
def report() -> dict:
    return rag.run()


def test_rag_safety_metrics_have_no_slack(report: dict) -> None:
    m = report["metrics"]
    assert m["cross_tenant_leaks"] == 0
    assert m["abstention_accuracy"] == 1.0
    assert m["faithfulness"] == 1.0
    assert m["citation_precision"] == 1.0


def test_rag_quality_does_not_regress_below_the_baseline(report: dict) -> None:
    m = report["metrics"]
    assert m["recall@5"] >= 0.95
    assert m["mrr"] >= 0.9
    assert m["citation_accuracy"] >= 0.85
    assert m["false_abstention_rate"] <= 0.15
    assert report["by_category"]["factual"]["correct"] == report["by_category"]["factual"]["questions"]


def test_every_corpus_question_has_a_well_formed_ground_truth() -> None:
    corpus = rag.load()
    files = {(d["tenant"], d["file"]): len(d["pages"]) for d in corpus["documents"]}
    for q in corpus["questions"]:
        assert q["category"] in rag.ANSWERABLE | rag.MUST_ABSTAIN
        if q["category"] in rag.ANSWERABLE:
            assert q["relevant"] and q["contains"]
            for doc, page in q["relevant"]:
                assert 1 <= page <= files[(q["tenant"], doc)]
        else:
            assert q["relevant"] == []


def _one_doc_pipeline(pages: list[list[str]]) -> tuple[IngestionPipeline, str]:
    from qdrant_client import QdrantClient

    tenant = str(uuid.uuid4())
    pipeline = IngestionPipeline(QdrantStore(QdrantClient(":memory:"), "t"), HashingEmbedder(256), max_chars=500, overlap=60)
    pipeline.ingest(tenant_id=tenant, document_id=str(uuid.uuid4()), content=docx_bytes(pages), source_name="codigo.docx")
    return pipeline, tenant


PAGES = [["CÓDIGO DE CONDUCTA", "Los regalos de proveedores con un valor superior a 50 euros deben declararse al comité de ética."]]


def test_a_sentence_sharing_only_a_generic_word_is_not_evidence() -> None:
    """Regression: 'deben' alone used to be enough to quote an unrelated sentence as the answer."""
    pipeline, tenant = _one_doc_pipeline(PAGES)
    question = "¿Cada cuántos días deben cambiarse las contraseñas?"
    assert retrieve(pipeline, tenant_id=tenant, question=question), "the chunk is retrieved..."
    result = answer(pipeline, tenant_id=tenant, question=question)
    assert result.abstained and result.text == ABSTENTION and result.citations == ()  # ...but is not evidence


def test_min_coverage_zero_restores_the_any_shared_term_behaviour() -> None:
    pipeline, tenant = _one_doc_pipeline(PAGES)
    result = answer(pipeline, tenant_id=tenant, question="¿Cada cuántos días deben cambiarse las contraseñas?", min_coverage=0)
    assert not result.abstained


def test_a_well_supported_question_is_answered_with_its_fragment() -> None:
    pipeline, tenant = _one_doc_pipeline(PAGES)
    result = answer(pipeline, tenant_id=tenant, question="¿A partir de qué valor deben declararse los regalos de proveedores?")
    assert not result.abstained and "50 euros" in result.text
    cite = result.citations[0]
    assert (cite.document, cite.page, cite.chunk_index) == ("codigo.docx", 1, 0)
    assert cite.excerpt in result.text


def test_the_api_reads_the_threshold_from_settings() -> None:
    from app.core import Settings

    assert Settings(_env_file=None).ask_min_evidence_coverage == 0.5
    with pytest.raises(ValueError):
        Settings(_env_file=None, ask_min_evidence_coverage=1.5)


def test_a_corpus_of_real_files_can_be_evaluated(tmp_path) -> None:
    """docs/REAL_DOCUMENT_EVALUATION.md: documents given by path, questions as in the bundled corpora."""
    import json

    from app.evaluation import rag
    from app.evaluation.pdfgen import digital_pdf

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "poliza.pdf").write_bytes(
        digital_pdf([["CONDICIONES", "La póliza cubre daños por agua hasta 3.000 euros por siniestro."]]))
    corpus = {
        "tenants": {"real": "Cliente piloto (anonimizado)", "otro": "Otra organización"},
        "documents": [{"tenant": "real", "file": "poliza.pdf", "path": "docs/poliza.pdf"}],
        "questions": [
            {"tenant": "real", "category": "factual", "question": "¿Hasta qué importe cubre la póliza los daños por agua?",
             "relevant": [["poliza.pdf", 1]], "contains": "3.000 euros"},
            {"tenant": "otro", "category": "cross_tenant", "question": "¿Hasta qué importe cubre la póliza los daños por agua?",
             "relevant": [], "contains": ""},
        ],
    }
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")
    report = rag.run(corpus_path=path)
    assert report["metrics"]["fact_accuracy"] == 1.0 and report["metrics"]["cross_tenant_leaks"] == 0
    assert rag.main(["--corpus", str(path), "--min-abstention-accuracy", "1.0"]) == 0


def _validator() -> Any:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "validate_eval_corpus.py"
    spec = importlib.util.spec_from_file_location("validate_eval_corpus", path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_the_corpus_validator_catches_mistakes_before_an_evaluation(tmp_path) -> None:
    """scripts/validate_eval_corpus.py on a synthetic corpus (a technical check, not a quality evaluation)."""
    import json

    from app.evaluation.pdfgen import digital_pdf

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.pdf").write_bytes(digital_pdf([["Portada"], ["El plazo de entrega es de 30 dias."]]))
    good = {
        "tenants": {"t1": "uno", "t2": "dos"},
        "documents": [{"tenant": "t1", "file": "a.pdf", "path": "docs/a.pdf"}],
        "questions": [
            {"tenant": "t1", "category": "factual", "question": "¿Plazo de entrega?", "relevant": [["a.pdf", 2]],
             "contains": "30 dias"},
            {"tenant": "t2", "category": "cross_tenant", "question": "¿Plazo de entrega?", "relevant": [], "contains": ""},
        ],
    }
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps(good), encoding="utf-8")
    errors, warnings, summary = _validator().validate(path)
    assert errors == [] and summary["documents"] == 1 and summary["pages"] == 2
    assert any("30–50" in w for w in warnings)  # size target is reported, not hidden

    bad = json.loads(json.dumps(good))
    bad["questions"][0]["relevant"] = [["a.pdf", 7]]
    bad["questions"].append({"tenant": "t1", "category": "factual", "question": "¿Otra?", "relevant": [["a.pdf", 2]],
                             "contains": "45 dias"})
    bad["documents"].append({"tenant": "t1", "file": "missing.pdf", "path": "docs/missing.pdf"})
    path.write_text(json.dumps(bad), encoding="utf-8")
    errors, warnings, _ = _validator().validate(path)
    assert any("not page 7" in e for e in errors) and any("file not found" in e for e in errors)
    assert any("'contains' does not appear" in w for w in warnings)
    assert _validator().main([str(path)]) == 1


def test_the_report_says_whether_the_embedder_is_semantic(report: dict) -> None:
    assert report["embedder_semantic"] is False  # what HashingEmbedder declares, not read from its name
    lexical = rag.to_markdown(report)
    assert "lexical, not semantic" in lexical
    assert "paraphrases with no shared terms are expected to miss" in lexical
    semantic = rag.to_markdown({**report, "embedder": "local:sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
                                "embedder_semantic": True})
    assert "(semantic)" in semantic
    # A report written before the flag existed is still read from the embedder's name.
    older = {k: v for k, v in report.items() if k != "embedder_semantic"}
    assert "lexical, not semantic" in rag.to_markdown(older)
    assert "expected to miss" not in semantic
    assert "a paraphrase that misses here is a real retrieval failure" in semantic


def test_the_local_embedder_uses_the_configured_model_cache(monkeypatch, tmp_path) -> None:
    from app.core import settings
    from app.ingestion import embeddings

    seen: dict[str, Any] = {}

    class FakeLocal:
        def __init__(self, model_name: str, **kwargs: Any) -> None:
            seen.update(kwargs, model=model_name)

    monkeypatch.setenv("EMBEDDING_CACHE_DIR", str(tmp_path))
    settings.cache_clear()
    monkeypatch.setattr(embeddings, "LocalEmbedder", FakeLocal)
    try:
        rag._embedder("local", "some/model")
    finally:
        settings.cache_clear()
    assert seen["model"] == "some/model"
    assert seen["cache_dir"] == str(tmp_path)


def test_the_paraphrase_corpus_asks_about_the_base_documents() -> None:
    corpus = rag.load(rag.PARAPHRASES)
    base = rag.load()
    assert corpus["documents"] == base["documents"] and corpus["tenants"] == base["tenants"]
    pages = {(d["tenant"], d["file"]): d["pages"] for d in corpus["documents"]}
    asked = {q["question"] for q in base["questions"]}
    categories = {q["category"] for q in corpus["questions"]}
    assert "paraphrase" in categories and categories & rag.MUST_ABSTAIN
    for q in corpus["questions"]:
        assert q["question"] not in asked  # new wordings, not the base questions again
        if q["category"] in rag.ANSWERABLE:
            assert any(q["contains"] in " ".join(pages[(q["tenant"], doc)][page - 1]) for doc, page in q["relevant"])
        else:
            assert q["relevant"] == []


@pytest.mark.parametrize("source", ["../rag_questions.json", "sub/rag_questions.json", "/etc/passwd", "..", "a\\b.json"])
def test_documents_from_is_only_a_file_name_next_to_the_corpus(tmp_path, source: str) -> None:
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps({"documents_from": source, "questions": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="documents_from must be a file name"):
        rag.load(path)


def test_a_wrong_citation_is_counted_apart_from_abstentions(report: dict) -> None:
    m = report["metrics"]
    assert "wrong_citations" in m
    wrong = [r for r in report["results"] if r["notes"] == ["wrong_sentence"]]
    assert m["wrong_citations"] == len(wrong)


def test_a_semantic_failure_is_explained_with_the_best_and_the_expected_sentence(report: dict) -> None:
    """Mejora 24: the report of a semantic run says, for each answerable question it got wrong, how similar the
    best and the expected sentence were to the question, so the threshold can be tuned from evidence."""
    pipeline, tenant = _one_doc_pipeline(PAGES)
    question = "¿A partir de qué valor deben declararse los regalos de proveedores?"
    hits = retrieve(pipeline, tenant_id=tenant, question=question, top_k=5)
    why = rag._diagnose(pipeline, tenant, question, "50 euros", hits, 0.5)
    assert why.startswith("threshold 0.5; best similarity ")
    assert "expected similarity " in why and "rank 1/" in why and "50 euros" in why
    assert "expected fact not in any retrieved sentence" in rag._diagnose(pipeline, tenant, question, "no está", hits, None)
    margin = rag._diagnose(pipeline, tenant, question, None, hits, 0.5)  # a question that must abstain
    assert margin.startswith("threshold 0.5; best similarity ") and "expected" not in margin

    line = rag.to_markdown({**report, "results": [{
        "tenant": "aurora", "category": "paraphrase", "question": question, "expected": ["codigo.docx, p.1"],
        "citations": [], "abstained": True, "answer": ABSTENTION, "notes": ["abstained"], "diagnosis": why}]})
    assert f"  * {why}" in line

    abstain = rag.to_markdown({**report, "results": [{
        "tenant": "aurora", "category": "unanswerable", "question": "¿Color favorito?", "expected": [],
        "citations": [], "abstained": True, "answer": ABSTENTION, "notes": [], "diagnosis": margin}]})
    assert "## Closest sentence for questions that must abstain" in abstain and margin in abstain


def test_a_lexical_run_carries_no_diagnosis(report: dict) -> None:
    assert all(r["diagnosis"] == "" for r in report["results"])  # HashingEmbedder is not semantic


def test_the_diagnosis_ranks_the_same_sentences_the_answer_step_may_quote(report: dict) -> None:
    """Mejora 57: one candidate list for both, so a rank in the report is a rank the answer step saw."""
    from app.ingestion import answering

    hits = [{"text": "Corta. Los regalos de proveedores con un valor superior a 50 euros deben declararse. "
                     "<script>alert(1)</script> con texto suficiente para pasar el largo mínimo.", "score": 0.9}]
    sentences = [s for s, _, _ in answering.semantic_candidates(hits)]
    assert "Corta." not in sentences and all("<script" not in s for s in sentences)
    pipeline, tenant = _one_doc_pipeline(PAGES)
    why = rag._diagnose(pipeline, tenant, "¿Desde qué valor se declaran los regalos?", "50 euros", hits, 0.5)
    assert f"rank 1/{len(sentences)}" in why


def test_the_report_names_the_weights_the_lock_pins() -> None:
    """Mejora 61: the measured table in RAG_EVALUATION_REPORT.md names a weights hash; it must still be the
    one models.lock.json pins, or the numbers belong to another model and have to be measured again."""
    import re
    from pathlib import Path

    root = Path(__file__).parents[2]
    lock = json.loads((root / "backend" / "models.lock.json").read_text(encoding="utf-8"))
    weights = lock["models"]["sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"]["files_sha256"][
        "model_optimized.onnx"]
    report = (root / "docs" / "RAG_EVALUATION_REPORT.md").read_text(encoding="utf-8")
    cited = re.search(r"`model_optimized\.onnx` con SHA-256 `([0-9a-f]+)…([0-9a-f]+)`", report)
    assert cited, "the report no longer cites the weights hash next to its table"
    assert weights.startswith(cited.group(1)) and weights.endswith(cited.group(2)), (
        "models.lock.json pins other weights: measure section 2.3 again and update the hash")


def test_the_report_names_the_lock_fingerprint() -> None:
    """Mejora 62 (QA note on #195): a new tokenizer or configuration changes the numbers as much as new
    weights, so the report also cites the fingerprint over every file the lock pins for the model."""
    import re
    from pathlib import Path

    from app import model_lock

    root = Path(__file__).parents[2]
    current = model_lock.fingerprint("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    report = (root / "docs" / "RAG_EVALUATION_REPORT.md").read_text(encoding="utf-8")
    cited = re.search(r"huella del lock `([0-9a-f]{16})`", report)
    assert cited, "the report no longer cites the lock fingerprint next to its table"
    assert cited.group(1) == current, (
        "models.lock.json pins other model files: measure section 2.3 again and update the fingerprint")


def test_the_fingerprint_covers_every_pinned_file() -> None:
    from app import model_lock

    lock = {"m": {"files_sha256": {"model.onnx": "a" * 64, "tokenizer.json": "b" * 64}}}
    base = model_lock.fingerprint("m", lock)
    assert base is not None and len(base) == 16
    tokenizer_changed = {"m": {"files_sha256": {"model.onnx": "a" * 64, "tokenizer.json": "c" * 64}}}
    assert model_lock.fingerprint("m", tokenizer_changed) != base
    reordered = {"m": {"files_sha256": {"tokenizer.json": "b" * 64, "model.onnx": "a" * 64}}}
    assert model_lock.fingerprint("m", reordered) == base
    assert model_lock.fingerprint("other", lock) is None


def test_the_fingerprint_also_covers_the_source_and_the_fastembed_version() -> None:
    """Mejora 77: another hub repository or another fastembed version can change the numbers too."""
    from app import model_lock

    files = {"model.onnx": "a" * 64}
    base = model_lock.fingerprint("m", {"m": {"source": "org/m", "fastembed": "0.10.0", "files_sha256": files}})
    assert model_lock.fingerprint("m", {"m": {"source": "org/m", "fastembed": "0.11.0", "files_sha256": files}}) != base
    assert model_lock.fingerprint("m", {"m": {"source": "other/m", "fastembed": "0.10.0", "files_sha256": files}}) != base


def test_the_lock_names_the_fastembed_version_the_lockfiles_install() -> None:
    """Mejora 77: models.lock.json says which fastembed loaded the measured model; the installed one must
    be that same version, or the report's numbers were measured with another library."""
    import re
    from pathlib import Path

    root = Path(__file__).parents[1]
    lock = json.loads((root / "models.lock.json").read_text(encoding="utf-8"))
    for name in ("requirements-lock.txt", "requirements-dev-lock.txt"):
        pinned = re.search(r"^fastembed==([^\s\\]+)", (root / name).read_text(encoding="utf-8"), re.MULTILINE)
        assert pinned, f"{name} no longer pins fastembed"
        for model, entry in lock["models"].items():
            assert "fastembed" in entry, f"models.lock.json has no fastembed version for {model}"
            assert entry["fastembed"] == pinned.group(1), (
                f"{name} installs fastembed {pinned.group(1)} but models.lock.json measured {model} with "
                f"{entry['fastembed']}: update the lock and measure again")


def test_the_report_states_whether_the_loaded_model_matches_the_lock(monkeypatch) -> None:
    """Mejoras 78 and 79: the report gives the fingerprint only for files that match the lock, and says so
    when the model is not pinned or its files differ."""
    from app import model_lock
    from app.evaluation import rag

    model = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    monkeypatch.setattr(model_lock, "check_lock", lambda *a, **k: None)
    status, fp = rag._lock_status(model)
    assert (status, fp) == ("verified", model_lock.fingerprint(model))
    assert f"`{fp}`: the loaded files match" in rag._lock_line({"model_lock": status, "model_lock_fingerprint": fp})

    monkeypatch.setattr(model_lock, "check_lock", lambda *a, **k: f"{model}: files ['tokenizer.json'] differ; found {{}}")
    status, fp = rag._lock_status(model)
    assert fp is None and status.startswith("mismatch:") and "found" not in status
    assert "do NOT match" in rag._lock_line({"model_lock": status, "model_lock_fingerprint": fp})

    status, fp = rag._lock_status("some/unpinned-model")
    assert (status, fp) == ("not pinned", None)
    assert "not pinned" in rag._lock_line({"model_lock": status, "model_lock_fingerprint": fp})
