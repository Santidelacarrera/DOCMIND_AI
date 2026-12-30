"""``python -m app.evaluation`` -- run the reference corpus, or one of your own, and write a report."""

import argparse
import dataclasses
import os
import shutil
import signal
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation", description=__doc__)
    parser.add_argument("--provider", choices=["baseline", "openai", "gemini", "vertex"], default="baseline",
                        help="baseline = offline rule-based extractor (reproducible, no key); "
                             "openai = real model (needs OPENAI_API_KEY, costs money); vertex = Gemini on Vertex AI, "
                             "the one meant for real documents (needs VERTEX_PROJECT and Google credentials, costs money)")
    parser.add_argument("--corpus-dir", type=Path, default=None,
                        help="a corpus of your own: a folder with manifest.json and its documents, in a place git "
                             "ignores (docs/evaluation/REAL_DOCUMENT_EVALUATION.md). Default: eval_corpus/")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="default: eval_reports, or <corpus-dir>/reports with --corpus-dir (its reports contain "
                             "text from the documents, so a folder that git would record is refused)")
    parser.add_argument("--no-review", action="store_true", help="skip the simulated review/correction pass")
    parser.add_argument("--update-expected", action="store_true",
                        help="rewrite eval_corpus/baseline_expected.json from this run (baseline only)")
    parser.add_argument("--min-f1", type=float, default=None, help="exit 1 if micro F1 is below this")
    parser.add_argument("--fit-calibration", type=Path, default=None,
                        help="fit a confidence calibration on the development documents, report its ECE on "
                             "the documents added later, and write the map here (see app.calibration). With "
                             "--corpus-dir: fit on 3 of 4 documents, by a hash of their id, measure on the rest")
    parser.add_argument("--max-wrong-evidenced-auto", type=int, default=None,
                        help="exit 1 if more wrong values than this are exact/normalized and not flagged for review")
    args = parser.parse_args(argv)
    if args.corpus_dir is not None:
        from app.evaluation import private_corpus

        if args.update_expected:
            parser.error("--update-expected only applies to the reference corpus, not to --corpus-dir")
        if args.output_dir is None:
            args.output_dir = args.corpus_dir / "reports"
        problem = private_corpus.output_problem(args.output_dir)
        if problem:
            print(problem, file=sys.stderr)
            return 2
    elif args.output_dir is None:
        args.output_dir = Path("eval_reports")

    _exit_on_signals()
    work = Path(tempfile.mkdtemp(prefix="docmind-eval-"))
    try:
        return _run(args, work)
    finally:
        _remove_work(work)


def _exit_on_signals() -> None:
    """Turn a request to stop (closing the terminal, ``kill``, ``docker stop``) into a normal exit, so the
    temporary copies of the documents are deleted. SIGKILL cannot be caught: it leaves the folder behind."""

    def stop(number: int, frame: object) -> None:
        sys.exit(128 + number)

    if threading.current_thread() is threading.main_thread():  # the only one that may set handlers
        for name in ("SIGTERM", "SIGHUP"):  # Windows has no SIGHUP
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), stop)


def _remove_work(work: Path) -> None:
    """Delete the temporary database and uploads: with a corpus of your own they hold real documents."""
    db = sys.modules.get("app.db")
    if db is not None:
        db.engine.dispose()  # Windows cannot delete an open SQLite file
    shutil.rmtree(work, ignore_errors=True)
    if work.exists():
        print(f"could not delete {work}: delete it by hand, it holds copies of the documents", file=sys.stderr)


def _run(args: argparse.Namespace, work: Path) -> int:
    # Everything else comes from the environment or backend/.env as usual: the provider's credentials,
    # model and prices (OPENAI_*, GEMINI_*, VERTEX_*), OCR_LANGUAGES, the review thresholds, the cost cap.
    os.environ.update(
        ENVIRONMENT="development", DATABASE_URL=f"sqlite:///{(work / 'eval.db').as_posix()}",
        LOCAL_STORAGE_PATH=str(work / "uploads"), STORAGE_PROVIDER="local", ANTIVIRUS_PROVIDER="disabled",
        JWT_SECRET="evaluation-secret-evaluation-secret-123", COOKIE_SECURE="false",
        LLM_PROVIDER=args.provider if args.provider != "baseline" else "mock",
        FREE_PAGES_PER_MONTH="100000",
        # Off even if backend/.env configures them: the run stays in its own temporary database.
        DATABASE_SYSTEM_URL="", RLS_ENFORCED="false", QDRANT_URL="", OTEL_EXPORTER_OTLP_ENDPOINT="",
        **{k: "100000" for k in ("RATE_LIMIT_LOGIN", "RATE_LIMIT_REGISTER", "RATE_LIMIT_UPLOAD", "RATE_LIMIT_API")},
    )
    from fastapi.testclient import TestClient

    from app import main as api
    from app import rate_limit
    from app.core import settings
    from app.db import Base, engine
    from app.evaluation import corpus, private_corpus, runner
    from app.evaluation.baseline import RuleBasedProvider
    from app.processing import GeminiProvider, OpenAIProvider, VertexProvider, price_configured

    if args.corpus_dir is not None:  # before any paid call
        errors, warnings, _ = private_corpus.validate(args.corpus_dir)
        for line in (*(f"[warning] {w}" for w in warnings), *(f"[ERROR] {e}" for e in errors)):
            print(line, file=sys.stderr)
        if errors:
            print(f"{len(errors)} errors in the corpus: nothing was evaluated", file=sys.stderr)
            return 2
    if args.provider == "vertex":
        if not settings().vertex_project:
            print("--provider vertex needs VERTEX_PROJECT (docs/LLM_PRODUCTION_SETUP.md)", file=sys.stderr)
            return 2
        if not price_configured():
            print("[warning] GEMINI_INPUT_PRICE_PER_1M and GEMINI_OUTPUT_PRICE_PER_1M are 0: the report will show no "
                  "cost, and MAX_COST_PER_DOCUMENT_USD does not apply", file=sys.stderr)

    class _NoRedis:  # the limiter is irrelevant here; avoid needing a Redis server
        @classmethod
        def from_url(cls, *_: object, **__: object) -> "_NoRedis":
            return cls()

        def pipeline(self, transaction: bool = True) -> "_NoRedis":
            return self

        def incr(self, key: str) -> None: ...
        def expire(self, *a: object, **k: object) -> None: ...
        def execute(self) -> list[int]:
            return [1]

    rate_limit.Redis = _NoRedis  # type: ignore[misc,assignment]
    api.process_document.delay = lambda job_id: None  # type: ignore[method-assign,assignment]
    from app import worker

    worker.dispatch_webhooks.delay = lambda *a, **k: None  # type: ignore[method-assign,assignment]
    Base.metadata.create_all(engine)
    providers: dict[str, Any] = {"openai": OpenAIProvider, "gemini": GeminiProvider, "vertex": VertexProvider,
                                 "baseline": RuleBasedProvider}
    provider = providers[args.provider]()
    name = "baseline-rules" if args.provider == "baseline" else args.provider
    with TestClient(api.app) as client:
        report = runner.run_evaluation(client, provider, corpus_dir=args.corpus_dir or corpus.CORPUS_DIR,
                                       review=not args.no_review, provider_name=name)
    runner.write_reports(report, args.output_dir, f"report-{args.provider}")
    micro = report["extraction"]["micro"]
    if args.fit_calibration is not None:
        from app.processing import llm_model

        observations = report["_observations"]
        fit_ids = None if args.corpus_dir is None else corpus.calibration_fit_ids({o.doc_id for o in observations})
        _fit_calibration(observations, args.provider, args.fit_calibration, llm_model() or "", fit_ids=fit_ids)
    if args.update_expected:
        import json

        (corpus.CORPUS_DIR / "baseline_expected.json").write_text(
            json.dumps(runner.expected_from(report), indent=2) + "\n", encoding="utf-8"
        )
        print("updated eval_corpus/baseline_expected.json")
    if args.corpus_dir is None:
        print(runner.to_markdown(runner.strip_internal(report)))
    else:
        print(runner.aggregates(report))  # the full report quotes the documents: it stays in its files
    print(f"\nreports written to {args.output_dir}/report-{args.provider}.(json|md)")
    if args.min_f1 is not None and (micro["f1"] or 0.0) < args.min_f1:
        print(f"micro F1 {micro['f1']} is below the required {args.min_f1}", file=sys.stderr)
        return 1
    auto = report["wrong_evidence"]["auto_accepted"]
    if args.max_wrong_evidenced_auto is not None and auto > args.max_wrong_evidenced_auto:
        print(f"{auto} wrong values with textual evidence would be accepted without review "
              f"(allowed: {args.max_wrong_evidenced_auto})", file=sys.stderr)
        return 1
    return 0


def _fit_calibration(observations: list[Any], provider: str, path: Path, model: str = "", *,
                     fit_ids: frozenset[str] | None = None) -> None:
    """Fit on the development documents, measure on the ones added later (never seen by the fit).
    ``fit_ids`` replaces the development documents for another corpus (corpus.calibration_fit_ids)."""
    import json

    from app import calibration
    from app.evaluation import corpus, metrics

    asserted = [o for o in observations if o.confidence is not None and o.evidence != "not_applicable"]
    fit_docs = corpus.DEVELOPMENT_IDS if fit_ids is None else fit_ids
    train = [o for o in asserted if o.doc_id in fit_docs]
    test = [o for o in asserted if o.doc_id not in fit_docs]
    fitted = calibration.fit([(o.confidence, o.correct) for o in train], provider, model)
    calibrated = [dataclasses.replace(o, confidence=fitted.apply(o.confidence)) for o in test]
    summary = {
        **fitted.to_json(),
        "fitted_on": f"{len(train)} values of " + (
            "the development documents" if fit_ids is None
            else f"{len({o.doc_id for o in train})} documents (about 3 in 4 of the corpus, by a hash of their id)"),
        "usable": fitted.n >= calibration.MIN_VALUES,
        "holdout": {
            "n": len(test),
            "ece_before": metrics.calibration(test)["ece"],
            "ece_after": metrics.calibration(calibrated)["ece"],
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"calibration for {provider!r} written to {path}: holdout ECE "
          f"{summary['holdout']['ece_before']} -> {summary['holdout']['ece_after']} (n={len(test)})")
    if not summary["usable"]:
        print(f"this map was fitted on {fitted.n} values, under the {calibration.MIN_VALUES} the worker requires: "
              "it will not be applied", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
