"""``python -m app.evaluation --corpus-dir``: an extraction corpus of one's own (manifest.json + PDFs).

Every document here is synthetic: the pages come from the reference corpus, under other ids and types."""

import copy
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app import worker
from app.evaluation import __main__ as cli
from app.evaluation import corpus, metrics, private_corpus, runner
from app.evaluation.baseline import RuleBasedProvider
from app.processing import ProcessingError
from tests.test_rag_evaluation import _validator

BACKEND = Path(__file__).resolve().parents[1]
SPECS = {spec.id: spec for spec in corpus.SPECS}
# our id -> (reference document, type name of our own manifest)
DOCUMENTS = {
    "fac_01": ("inv_digital_01", "factura_prueba"),  # nothing to review
    "fac_02": ("inv_digital_03", "factura_prueba"),  # the rules miss two fields
    "fac_03": ("mal_encrypted", "factura_prueba"),  # DocuMind cannot read it
    "ficha_01": ("form_digital_01", "ficha_prueba"),  # nothing to review
}
SECRETS = ("Globex Corporation", "INV-2025-0412", "Contoso Pharmaceuticals", "maria.fernandez@example.org")


def build(directory: Path, *, page_text: bool = False) -> dict[str, Any]:
    (directory / "pdfs").mkdir(parents=True)
    entries = []
    for doc_id, (source, doc_type) in DOCUMENTS.items():
        spec = SPECS[source]
        (directory / "pdfs" / f"{doc_id}.pdf").write_bytes(corpus.render(spec))
        entries.append({
            "id": doc_id, "file": f"pdfs/{doc_id}.pdf", "kind": corpus.DIGITAL, "doc_type": doc_type,
            "tags": [], "note": "", "pages": spec.pages if page_text else [],
            "truth": spec.truth or dict.fromkeys(corpus.INVOICE_SCHEMA["properties"]), "expect_reject": [],
        })
    manifest = {
        "version": 1, "schemas": {"factura_prueba": corpus.INVOICE_SCHEMA, "ficha_prueba": corpus.FORM_SCHEMA},
        "documents": entries,
    }
    save(directory, manifest)
    return copy.deepcopy(manifest)  # a test may edit it: the reference SPECS must not change


def save(directory: Path, manifest: dict[str, Any]) -> None:
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def restore_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "llm", worker.llm)  # the runner replaces it
    monkeypatch.setattr(worker, "RETRY_BACKOFF_SECONDS", 0.0)


# ------------------------------------------------------------------------- the run
def test_a_corpus_without_page_text_leaves_the_text_metrics_blank(client, restore_llm, tmp_path) -> None:
    build(tmp_path / "c")
    report = runner.run_evaluation(client, RuleBasedProvider(), corpus_dir=tmp_path / "c")

    approval = report["auto_approval"]
    assert approval["total"] == {"processed": 4, "approved_without_review": 2, "needs_review": 1,
                                 "not_completed": 1, "rate": 0.5}
    assert approval["by_type"]["factura_prueba"]["rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert approval["by_type"]["ficha_prueba"]["rate"] == 1.0
    assert approval["synthetic_corpus"] is False

    wrong = sum(len(d["wrong_fields"]) for d in report["extraction"]["documents"])
    causes = report["error_attribution"]
    assert causes["ocr_or_text_layer_error"] is None and causes["extraction_error"] is None
    assert causes["not_attributed"] == wrong > 0
    assert report["text_quality"]["ocr_mean_cer"] is None
    assert {d["cer"] for d in report["text_quality"]["documents"]} == {None}

    markdown = runner.to_markdown(runner.strip_internal(report))
    assert "**2 of 4** processed documents (**50.0%**)" in markdown
    assert "cannot be told apart" in markdown and runner.CUSTOM_NOTE in markdown
    assert runner.SYNTHETIC_NOTE not in markdown
    assert not any(secret in runner.aggregates(report) for secret in SECRETS)


def test_annotated_page_text_is_re_extracted_with_the_schemas_of_the_manifest(client, restore_llm, tmp_path) -> None:
    build(tmp_path / "c", page_text=True)
    report = runner.run_evaluation(client, RuleBasedProvider(), corpus_dir=tmp_path / "c", review=False)
    wrong = sum(len(d["wrong_fields"]) for d in report["extraction"]["documents"])
    causes = report["error_attribution"]
    assert causes["not_attributed"] == causes["ocr_or_text_layer_error"] == 0
    assert causes["extraction_error"] == wrong > 0  # the text layer is perfect: the rules miss them
    assert {d["cer"] for d in report["text_quality"]["documents"]} == {0.0}


def test_a_short_provider_outage_does_not_lose_the_run(client, restore_llm, tmp_path) -> None:
    class Flaky(RuleBasedProvider):
        calls = 0

        def extract(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            Flaky.calls += 1
            if Flaky.calls == 1:
                raise ProcessingError("LLM_UNAVAILABLE", retryable=True)
            return super().extract(*args, **kwargs)

    build(tmp_path / "c")
    report = runner.run_evaluation(client, Flaky(), corpus_dir=tmp_path / "c", review=False)
    assert report["auto_approval"]["total"]["approved_without_review"] == 2 and Flaky.calls == 4

    class Down:
        def extract(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            raise ProcessingError("LLM_UNAVAILABLE", retryable=True)

    report = runner.run_evaluation(client, Down(), corpus_dir=tmp_path / "c")
    assert report["auto_approval"]["total"] == {"processed": 4, "approved_without_review": 0, "needs_review": 0,
                                                "not_completed": 4, "rate": 0.0}
    assert "**0 of 4**" in runner.to_markdown(runner.strip_internal(report))


def test_a_file_that_should_have_been_refused_does_not_lose_the_report(client, restore_llm, tmp_path) -> None:
    manifest = build(tmp_path / "c")
    entry = manifest["documents"][0]
    entry.update(kind=corpus.MALFORMED, expect_reject=["DOCUMENT_INVALID"])
    del entry["truth"]  # optional for these files; this one is a good PDF, so it is processed
    save(tmp_path / "c", manifest)
    assert private_corpus.validate(tmp_path / "c")[0] == []
    report = runner.run_evaluation(client, RuleBasedProvider(), corpus_dir=tmp_path / "c")
    assert report["auto_approval"]["total"]["processed"] == 3


def test_the_approval_rate_keeps_failed_documents_in_the_denominator() -> None:
    result = metrics.auto_approval([("a", "approved"), ("a", "not_completed"), ("b", "needs_review")])
    assert result["total"]["rate"] == 0.3333 and result["by_type"]["a"]["rate"] == 0.5
    assert metrics.auto_approval([])["total"]["rate"] is None


# ------------------------------------------------------------------------- calibration split
def test_the_calibration_split_is_by_document_and_stable() -> None:
    ids = [f"doc_{i:03d}" for i in range(400)]
    fit = corpus.calibration_fit_ids(ids)
    assert fit == corpus.calibration_fit_ids(reversed(ids))
    assert 0.65 < len(fit) / len(ids) < 0.85
    assert corpus.calibration_fit_ids(ids[:50]) == fit & set(ids[:50])  # more documents move none


def test_a_calibration_can_be_fitted_on_another_corpus(tmp_path) -> None:
    o = metrics.Observation
    observations = [o(doc, f"f{i}", i % 2 == 0, 0.9, False, evidence="exact") for doc in "xyz" for i in range(10)]
    out = tmp_path / "new" / "map.json"
    cli._fit_calibration(observations, "vertex", out, "m", fit_ids=frozenset("xy"))
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["n"] == 20 and data["holdout"]["n"] == 10
    assert "2 documents" in data["fitted_on"] and "development" not in data["fitted_on"]


# ------------------------------------------------------------------------- where the reports go
def _repository(directory: Path) -> None:
    directory.mkdir()
    subprocess.run(["git", "init", "-q", str(directory)], check=True)
    (directory / ".gitignore").write_text("eval_private/\n", encoding="utf-8")


def test_reports_are_refused_in_a_folder_git_would_record(tmp_path, capsys) -> None:
    repo = tmp_path / "repo"
    _repository(repo)
    assert private_corpus.output_problem(repo / "eval_private" / "extraction" / "reports") is None
    assert private_corpus.output_problem(tmp_path / "outside") is None
    assert "refusing to write" in str(private_corpus.output_problem(repo / "docs"))
    before = dict(os.environ)
    corpus_dir = str(repo / "eval_private" / "extraction")
    assert cli.main(["--corpus-dir", corpus_dir, "--output-dir", str(repo / "docs")]) == 2
    assert "refusing to write" in capsys.readouterr().err
    assert dict(os.environ) == before and not (repo / "docs").exists()  # stopped before doing anything


def test_the_expected_baseline_only_comes_from_the_reference_corpus(tmp_path) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["--corpus-dir", str(tmp_path), "--update-expected"])
    assert stop.value.code == 2


# ------------------------------------------------------------------------- manifest checks
def test_the_validator_accepts_a_good_corpus_and_prints_no_value(tmp_path, capsys) -> None:
    build(tmp_path / "c")
    errors, warnings, summary = private_corpus.validate(tmp_path / "c")
    assert errors == []
    assert any("fac_03" in w and "PDF_ENCRYPTED" in w for w in warnings)  # measured, not hidden
    assert any("4 annotated documents" in w for w in warnings) and any("needs 200" in w for w in warnings)
    assert summary["documents"] == 4 and summary["by_type"] == {"factura_prueba": 3, "ficha_prueba": 1}
    # The same script checks both kinds of corpus.
    assert _validator().main([str(tmp_path / "c" / "manifest.json")]) == 0
    assert not any(secret in capsys.readouterr().out for secret in SECRETS)


def test_the_validator_reports_every_kind_of_mistake_by_name(tmp_path) -> None:
    directory = tmp_path / "c"
    manifest = build(directory, page_text=True)
    first, second, third, form = manifest["documents"]
    first["truth"]["invoice_date"] = "14/03/2025"  # breaks the pattern
    del first["truth"]["currency"]
    first["truth"]["iva"] = 1
    first["pages"] = [*first["pages"], ["a page the file does not have"]]
    second["file"] = "pdfs/missing.pdf"
    third["doc_type"] = "contrato"
    form["id"] = "ficha 01"
    manifest["documents"].append({**first, "id": "fac_04"})  # the same bytes again
    manifest["schemas"]["roto"] = {"type": "object", "properties": {"a": {"type": "nope"}}}
    save(directory, manifest)
    errors = "\n".join(private_corpus.validate(directory)[0])
    for expected in (
        "(fac_01): the value of invoice_date breaks its schema (pattern)", "without annotation",
        "not in the schema: iva", "annotates 2 pages and the file has 1", "(fac_02): 'file' not found",
        "(fac_03): 'doc_type' is not one", "needs an 'id'", "(fac_04): same file as fac_01", "schemas['roto']",
    ):
        assert expected in errors, expected
    assert "14/03/2025" not in errors


def test_an_invalid_rut_and_a_null_required_field(tmp_path) -> None:
    schema = corpus.DTE_CL_SCHEMA
    truth: dict[str, Any] = dict.fromkeys(schema["properties"])
    assert private_corpus._truth_problems(schema, truth) == []  # null: the document does not have it
    problems = private_corpus._truth_problems(schema, {**truth, "rut": "76123456-1"})
    assert problems == ["the value of rut breaks its schema (cl-rut check digit)"]


def test_a_corpus_that_git_would_record_is_an_error(tmp_path) -> None:
    repo = tmp_path / "repo"
    _repository(repo)
    build(repo / "eval_private" / "c")
    assert private_corpus.validate(repo / "eval_private" / "c")[0] == []
    shutil.copytree(repo / "eval_private" / "c", repo / "docs")
    errors = private_corpus.validate(repo / "docs")[0]
    assert len(errors) == 5 and all("must stay out of the repository" in e for e in errors)


def test_a_manifest_saved_by_a_windows_editor_can_be_read(tmp_path) -> None:
    build(tmp_path / "c")
    path = tmp_path / "c" / "manifest.json"
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert private_corpus.validate(tmp_path / "c")[0] == []
    path.write_text('{"version": 1,\n', encoding="utf-8")
    assert "not valid UTF-8 JSON (line 2)" in private_corpus.validate(tmp_path / "c")[0][0]
    assert "not found" in private_corpus.validate(tmp_path / "nowhere")[0][0]


def test_the_manifest_template_is_a_valid_example() -> None:
    template = json.loads((BACKEND.parent / "docs" / "evaluation" / "extraction_manifest_template.json")
                          .read_text(encoding="utf-8"))
    from app.routers.schemas import schema_problem

    for schema in template["schemas"].values():
        assert schema_problem(schema) is None
    for entry in template["documents"]:
        assert entry["kind"] in private_corpus.KINDS
        assert private_corpus._truth_problems(template["schemas"][entry["doc_type"]], entry["truth"]) == []


# ------------------------------------------------------------------------- the command itself
def _command(tmp_path: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """In its own process: the command sets the environment of the whole application."""
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    temp = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(scratch))
    return subprocess.run([sys.executable, "-m", "app.evaluation", *args], cwd=BACKEND, capture_output=True,
                          text=True, encoding="utf-8", env={**os.environ, **temp, **env}, check=False, timeout=300)


def test_the_command_writes_next_to_the_corpus_and_leaves_no_copy(tmp_path) -> None:
    build(tmp_path / "c")
    done = _command(tmp_path, "--corpus-dir", str(tmp_path / "c"), "--fit-calibration", str(tmp_path / "maps" / "m.json"))
    assert done.returncode == 0, done.stderr
    assert "total: 2/4 (50.0%)" in done.stdout
    assert not any(secret in done.stdout + done.stderr for secret in SECRETS)
    report = json.loads((tmp_path / "c" / "reports" / "report-baseline.json").read_text(encoding="utf-8"))
    assert report["auto_approval"]["total"]["approved_without_review"] == 2
    assert (tmp_path / "c" / "reports" / "report-baseline.md").is_file() and (tmp_path / "maps" / "m.json").is_file()
    assert list((tmp_path / "scratch").glob("docmind-eval-*")) == []


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a process without telling it")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_stopping_the_command_leaves_no_copy(name: str, tmp_path: Path) -> None:
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    code = ("import time; from app.evaluation import __main__ as cli; "
            "cli._run = lambda args, work: ((work / 'copia.pdf').write_bytes(b'x'), print('listo', flush=True), "
            "time.sleep(60)); cli.main([])")
    process = subprocess.Popen([sys.executable, "-c", code], cwd=BACKEND, stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "TMPDIR": str(temporary)})
    assert process.stdout is not None and process.stdout.readline() == "listo\n"
    assert len(list(temporary.glob("docmind-eval-*/copia.pdf"))) == 1
    number = getattr(signal, name)
    process.send_signal(number)
    process.communicate(timeout=30)
    assert process.returncode == 128 + number and list(temporary.iterdir()) == []


def test_the_command_stops_before_a_paid_call_when_something_is_missing(tmp_path) -> None:
    manifest = build(tmp_path / "c")
    done = _command(tmp_path, "--provider", "vertex", "--corpus-dir", str(tmp_path / "c"), VERTEX_PROJECT="")
    assert done.returncode == 2 and "VERTEX_PROJECT" in done.stderr
    manifest["documents"][0]["file"] = "pdfs/missing.pdf"
    save(tmp_path / "c", manifest)
    done = _command(tmp_path, "--corpus-dir", str(tmp_path / "c"))
    assert done.returncode == 2 and "nothing was evaluated" in done.stderr
    assert not (tmp_path / "c" / "reports").exists()
