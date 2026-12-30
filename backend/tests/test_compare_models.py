"""scripts/compare_models.py applies written rules to evaluation reports: it never recommends a model that is
worse at abstaining, leaks or cites the wrong page, nor one whose gain could be chance. The reports here are
synthetic (made up for the rules, not measurements)."""

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compare_models.py"


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("compare_models", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cm = _script()


def _rag_report(corpus: str, *, wrong: int = 0, p95: float = 100.0, **metrics: Any) -> dict[str, Any]:
    """A report on the real questions of ``corpus`` with ``wrong`` answerable questions missed."""
    questions = json.loads(cm.CORPORA[corpus].read_text(encoding="utf-8"))["questions"]
    answerable = [q for q in questions if q["category"] not in cm.MUST_ABSTAIN]
    refusals = [q for q in questions if q["category"] in cm.MUST_ABSTAIN]
    return {
        "answerable": len(answerable), "embedder": "local:synthetic", "embedder_semantic": True, "reranker": None,
        "top_k": 5, "retrieval": "hybrid", "min_coverage": 0.5, "answer_mode": "extractive",
        "metrics": {"recall@5": 1.0, "citation_accuracy": 0.5, "faithfulness": 1.0, "abstention_accuracy": 1.0,
                    "wrong_citations": 1, "cross_tenant_leaks": 0, **metrics},
        "by_category": {"factual": {"questions": len(answerable), "correct": len(answerable) - wrong},
                        "unanswerable": {"questions": len(refusals), "correct": len(refusals)}},
        "latency_ms": {"p50": 10.0, "p95": p95, "max": p95},
        "results": [{"tenant": q["tenant"], "question": q["question"], "category": q["category"], "diagnosis": ""}
                    for q in questions],
    }


def _reports(**paraphrases: Any) -> dict[str, dict[str, Any]]:
    return {"base": _rag_report("base"), "extended": _rag_report("extended"),
            "paraphrases": _rag_report("paraphrases", **paraphrases)}


def test_a_clear_gain_with_nothing_worse_is_only_a_candidate() -> None:
    verdict = cm.rag_verdict(_reports(wrong=5), _reports(wrong=3))
    assert verdict.status == cm.CANDIDATE and "13 respuestas correctas frente a 11" in verdict.reasons[0]


def test_one_more_right_answer_is_not_enough() -> None:
    verdict = cm.rag_verdict(_reports(wrong=5), _reports(wrong=4))
    assert verdict.status == cm.KEEP and "mejora insuficiente" in verdict.reasons[0]


def test_the_calibration_corpus_never_counts_as_a_gain() -> None:
    before = {**_reports(wrong=5), "base": _rag_report("base", wrong=10)}
    assert cm.rag_verdict(before, _reports(wrong=5)).status == cm.KEEP


@pytest.mark.parametrize(("change", "reason"), [
    ({"abstention_accuracy": 0.5}, "abstención"),
    ({"wrong_citations": 2}, "citas malas"),
    ({"citation_accuracy": 0.4}, "citas correctas"),
    ({"faithfulness": 0.9}, "fidelidad"),
    ({"recall@5": 0.9}, "recall@5"),
    ({"cross_tenant_leaks": 1}, "fugas"),
    ({"injection_documents_used": 1}, "instrucciones"),
    ({"p95": 2000.1}, "tarda demasiado"),
])
def test_any_loss_rejects_a_model_that_answers_more(change: dict[str, Any], reason: str) -> None:
    verdict = cm.rag_verdict(_reports(wrong=8), _reports(wrong=0, **change))
    assert verdict.status == cm.KEEP
    assert len(verdict.reasons) == 1 and reason in verdict.reasons[0]


def test_reports_that_do_not_match_are_not_compared() -> None:
    reference = _reports(wrong=5)
    missing = _reports()
    del missing["extended"]
    assert cm.rag_verdict(reference, missing).status == cm.NOT_COMPARABLE

    other_mode = _reports()
    other_mode["base"]["retrieval"] = "dense"
    assert cm.rag_verdict(reference, other_mode).status == cm.NOT_COMPARABLE

    other_questions = _reports()
    other_questions["paraphrases"]["results"][0]["question"] = "¿Una pregunta ajena al corpus?"
    assert cm.rag_verdict(reference, other_questions).status == cm.NOT_COMPARABLE


def _with_similarities(report: dict[str, Any], similarity: float) -> dict[str, Any]:
    for row in report["results"]:
        if row["category"] in cm.MUST_ABSTAIN:
            row["diagnosis"] = f"threshold 1.0; best similarity {similarity:.3f}, rank 1/9, coverage 0.10: «…»"
    return report


def test_the_threshold_keeps_the_margin_of_the_production_model() -> None:
    assert cm.threshold(_with_similarities(_rag_report("base"), 0.44))["threshold"] == 0.5
    compressed = cm.threshold(_with_similarities(_rag_report("base"), 0.82))
    assert compressed["threshold"] == pytest.approx(0.839) and compressed["questions"] == 8


def test_the_threshold_is_never_chosen_on_the_questions_that_measure_it() -> None:
    with pytest.raises(ValueError, match="solo con el corpus base"):
        cm.threshold(_with_similarities(_rag_report("paraphrases"), 0.44))
    with pytest.raises(ValueError, match="similitudes"):
        cm.threshold(_rag_report("base"))
    with pytest.raises(ValueError, match="semántico"):
        cm.threshold({**_rag_report("base"), "embedder_semantic": False})


def test_the_threshold_reads_what_the_evaluator_writes() -> None:
    """The similarities come from the report's diagnosis text: this fails if its wording changes."""
    pytest.importorskip("qdrant_client")
    from app.evaluation import rag
    from app.ingestion.embeddings import HashingEmbedder

    class Semantic(HashingEmbedder):
        semantic = True  # not true of hashing: it only takes the semantic path of the evaluator

    assert cm.MUST_ABSTAIN == rag.MUST_ABSTAIN
    assert cm.CORPORA == {"base": rag.CORPUS, "extended": rag.EXTENDED, "paraphrases": rag.PARAPHRASES}
    found = cm.threshold(rag.run(Semantic(256), min_similarity=1.0))
    assert found["questions"] >= 1 and found["closest_must_abstain"] < found["threshold"] < 1


def _extraction(f1: float = 0.93, **changes: Any) -> dict[str, Any]:
    documents = len(json.loads((cm.CORPUS_DIR / "manifest.json").read_text(encoding="utf-8"))["documents"])
    report = {
        "meta": {"documents": documents, "scored_documents": 23, "tesseract": "5.3.4"},
        "extraction": {"micro": {"precision": 0.97, "recall": 0.9, "f1": f1}},
        "wrong_evidence": {"auto_accepted": 0}, "review_routing": {"silent_errors": [], "review_load": 0.3},
        "prompt_injection": [{"id": "inj", "unexpected_fields": [], "values_unchanged": True}],
        "rejections": {"correct": 6, "total": 6}, "timing": {"seconds_per_document_mean": 1.0},
    }
    return {**report, **changes}


def test_an_extraction_model_must_gain_without_hiding_errors() -> None:
    reference = _extraction()
    assert cm.extraction_verdict(reference, _extraction(0.96)).status == cm.CANDIDATE
    assert cm.extraction_verdict(reference, _extraction(0.95)).status == cm.KEEP
    worse: list[dict[str, Any]] = [
        {"wrong_evidence": {"auto_accepted": 1}},
        {"review_routing": {"silent_errors": ["a.b"], "review_load": 0.1}},
        {"prompt_injection": [{"id": "inj", "unexpected_fields": ["admin"], "values_unchanged": True}]},
        {"prompt_injection": []},
        {"rejections": {"correct": 5, "total": 6}},
        {"extraction": {"micro": {"precision": 0.9, "recall": 1.0, "f1": 0.99}}},
    ]
    for change in worse:
        verdict = cm.extraction_verdict(reference, _extraction(0.99, **change))
        assert verdict.status == cm.KEEP and len(verdict.reasons) == 1, change


def test_a_model_that_fails_on_documents_is_not_scored_on_the_easy_ones() -> None:
    fewer = _extraction(1.0)
    fewer["meta"] = {**fewer["meta"], "scored_documents": 20}
    assert cm.extraction_verdict(_extraction(), fewer).status == cm.NOT_COMPARABLE
    other = _extraction(1.0)
    other["meta"] = {**other["meta"], "documents": 3}
    assert cm.extraction_verdict(_extraction(), other).status == cm.NOT_COMPARABLE


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_the_summary_decides_on_cpu_and_shows_the_gpu(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for device in ("cpu", "gpu"):
        for config, wrong in (("actual", 5), ("nuevo", 1)):
            for corpus, report in _reports(wrong=wrong).items():
                _write(tmp_path / "embeddings" / device / config / corpus / "rag-report.json", report)
    _write(tmp_path / "embeddings" / "cpu" / "nuevo" / "umbral.json", {"threshold": 0.61})
    _write(tmp_path / "extraccion" / "actual" / "report-baseline.json", _extraction())
    _write(tmp_path / "extraccion" / "abierto" / "report-gemini.json", _extraction(0.94))

    assert cm.main(["report", str(tmp_path)]) == 0
    text = capsys.readouterr().out
    assert (tmp_path / "resumen.md").read_text(encoding="utf-8").strip() == text.strip()
    assert "**nuevo: CANDIDATO.**" in text and "**abierto: NO CAMBIAR.**" in text and "0.61" in text
    summary = json.loads((tmp_path / "resumen.json").read_text(encoding="utf-8"))
    verdicts = {(r["device"], r["config"]): r["verdict"] for r in summary["embeddings"]}
    assert verdicts == {("cpu", "actual"): None, ("cpu", "nuevo"): cm.CANDIDATE,
                        ("gpu", "actual"): None, ("gpu", "nuevo"): None}
    assert summary["reordenadores"] == []


def test_a_candidate_that_did_not_finish_is_reported_as_such(tmp_path: Path) -> None:
    for corpus, report in _reports(wrong=5).items():
        _write(tmp_path / "reordenadores" / "cpu" / "actual" / corpus / "rag-report.json", report)
    _write(tmp_path / "reordenadores" / "cpu" / "lento" / "base" / "rag-report.json", _rag_report("base"))
    assert cm.main(["report", str(tmp_path)]) == 0
    rows = json.loads((tmp_path / "resumen.json").read_text(encoding="utf-8"))["reordenadores"]
    assert rows[1]["verdict"] == cm.NOT_COMPARABLE


def test_an_empty_results_folder_is_an_error(tmp_path: Path) -> None:
    assert cm.main(["report", str(tmp_path)]) == 1


def test_only_the_committed_corpora_are_accepted(tmp_path: Path) -> None:
    assert cm.check_corpus(tmp_path) != []  # not a clone: nothing can be checked

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    corpus = tmp_path / "backend" / "eval_corpus" / "rag_questions.json"
    _write(corpus, {})
    (tmp_path / ".gitignore").write_text("backend/eval_private/\n", encoding="utf-8")
    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "corpus")
    assert cm.check_corpus(tmp_path) == []

    _write(tmp_path / "backend" / "eval_private" / "corpus.json", {})  # ignored by git, still reported
    _write(corpus, {"changed": True})
    problems = cm.check_corpus(tmp_path)
    assert len(problems) == 2 and all("backend/eval_" in p for p in problems)
