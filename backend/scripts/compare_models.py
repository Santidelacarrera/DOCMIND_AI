"""Compare model candidates measured on the repository's synthetic corpora and say, by written rules, which
ones deserve a test with real documents (notebooks/documind_modelos_colab.ipynb, docs/evaluation/COLAB_MODELOS.md).

    python scripts/compare_models.py check-corpus             # only the committed corpora are in place
    python scripts/compare_models.py threshold RAG_REPORT --output umbral.json
    python scripts/compare_models.py report RESULTS_DIR       # writes resumen.md and resumen.json there

It never runs a model: it reads the JSON reports of ``python -m app.evaluation.rag`` and ``python -m
app.evaluation`` from this layout, where ``actual`` is the configuration in use today:

    embeddings/<cpu|gpu>/<actual|candidate>/<base|extended|paraphrases>/rag-report.json
    embeddings/<cpu|gpu>/<candidate>/umbral.json
    reordenadores/<cpu|gpu>/<actual|candidate>/<base|extended|paraphrases>/rag-report.json
    extraccion/<actual|candidate>/report-*.json

No verdict says "change it": the corpora are small and synthetic, so the best one is CANDIDATE, meaning it is
worth measuring with real documents. Standard library only, so it runs in any environment.
Exit codes: 0 ok, 1 a check failed or there was nothing to compare.
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parent.parent
CORPUS_DIR = BACKEND / "eval_corpus"
CORPORA = {
    "base": CORPUS_DIR / "rag_questions.json",
    "extended": CORPUS_DIR / "rag_questions_extended.json",
    "paraphrases": CORPUS_DIR / "rag_questions_paraphrases.json",
}
# The threshold of a candidate embedder is chosen on this corpus, so it never counts as an improvement.
CALIBRATION_CORPUS = "base"
HELD_OUT = tuple(name for name in CORPORA if name != CALIBRATION_CORPUS)
MUST_ABSTAIN = {"unanswerable", "cross_tenant"}  # as app.evaluation.rag (a test keeps them equal)

REFERENCE = "actual"
CANDIDATE, KEEP, NOT_COMPARABLE = "CANDIDATO", "NO CAMBIAR", "NO COMPARABLE"

MIN_EXTRA_ANSWERS = 2  # one more question right, out of 16, can be chance
MAX_P95_MS = 2000.0  # docs/evaluation/REAL_DOCUMENT_EVALUATION.md, section 5
MIN_F1_GAIN = 0.03
# ADR-003: with the production model, the closest question that must abstain scored 0.44 on the base corpus
# and the threshold was set at 0.5. A candidate keeps that same share of the distance to 1, because each
# model has its own similarity scale (multilingual-e5 rarely goes below 0.7).
_CLOSEST_TODAY, _THRESHOLD_TODAY = 0.44, 0.5
MARGIN = (_THRESHOLD_TODAY - _CLOSEST_TODAY) / (1 - _CLOSEST_TODAY)

_BEST_SIMILARITY = re.compile(r"\bbest similarity (-?\d+\.\d+)")  # written by app.evaluation.rag._diagnose
_EPSILON = 1e-9

Report = dict[str, Any]


@dataclass
class Verdict:
    status: str
    reasons: list[str] = field(default_factory=list)


def _read(path: Path) -> Report:
    data: Report = json.loads(path.read_text(encoding="utf-8"))
    return data


def corpus_questions(name: str) -> list[tuple[str, str]]:
    return sorted((q["tenant"], q["question"]) for q in _read(CORPORA[name])["questions"])


def _is_corpus(report: Report, name: str) -> bool:
    """Whether the report answers exactly the questions of that committed corpus, and nothing else."""
    return sorted((r["tenant"], r["question"]) for r in report["results"]) == corpus_questions(name)


# ---- corpora -------------------------------------------------------------------------
def check_corpus(repo: Path = BACKEND.parent) -> list[str]:
    """Problems that would let other data than the committed synthetic corpora into a run."""
    paths = ["backend/eval_corpus", "backend/eval_private"]
    try:
        result = subprocess.run(["git", "status", "--porcelain", "--ignored", "--", *paths], cwd=repo,
                                capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return ["git no está disponible: no se puede comprobar el corpus"]
    if result.returncode != 0:
        return ["la carpeta no es un clon de git: no se puede comprobar el corpus"]
    return [f"archivo ajeno al corpus del repositorio: {line[3:]}" for line in result.stdout.splitlines()]


# ---- semantic threshold --------------------------------------------------------------
def threshold(report: Report) -> dict[str, Any]:
    """The evidence threshold of an embedder, from a run on the base corpus with ``--min-similarity 1.0``.

    It sits above the closest sentence of every question that must abstain, by the margin production keeps.
    Only the base corpus is accepted: a threshold chosen on the questions that measure the result would
    flatter it."""
    if not report.get("embedder_semantic"):
        raise ValueError("el informe no es de un modelo semántico")
    if not _is_corpus(report, CALIBRATION_CORPUS):
        raise ValueError(f"el umbral se calibra solo con el corpus {CALIBRATION_CORPUS}")
    found = [
        _BEST_SIMILARITY.search(str(r.get("diagnosis", "")))
        for r in report["results"] if r["category"] in MUST_ABSTAIN
    ]
    similarities = [float(match.group(1)) for match in found if match]
    if not similarities:
        raise ValueError("el informe no trae similitudes de las preguntas que deben abstenerse")
    closest = max(0.0, *similarities)
    return {
        "embedder": report["embedder"], "corpus": CALIBRATION_CORPUS, "questions": len(similarities),
        "closest_must_abstain": closest, "threshold": round(closest + (1 - closest) * MARGIN, 3),
    }


# ---- verdicts ------------------------------------------------------------------------
def correct_answers(report: Report) -> int:
    """Answerable questions answered with the expected fact and a first citation that holds it."""
    return sum(int(c["correct"]) for name, c in report["by_category"].items() if name not in MUST_ABSTAIN)


def _held_out_correct(reports: dict[str, Report]) -> int:
    return sum(correct_answers(reports[name]) for name in HELD_OUT)


# Metric, whether higher is better, and how it is named in the reasons.
_NO_WORSE = (
    ("abstention_accuracy", True, "abstención"),
    ("wrong_citations", False, "citas malas"),
    ("citation_accuracy", True, "citas correctas"),
    ("faithfulness", True, "fidelidad al texto"),
    ("recall@5", True, "recall@5"),
    ("conflict_detection", True, "detección de contradicciones"),
)
_MUST_BE_ZERO = (("cross_tenant_leaks", "fugas entre organizaciones"),
                 ("injection_documents_used", "documentos con instrucciones usados"))


def rag_verdict(reference: dict[str, Report], candidate: dict[str, Report]) -> Verdict:
    """One embedder or reranker against today's, over the three corpora."""
    missing = [name for name in CORPORA if name not in reference or name not in candidate]
    if missing:
        return Verdict(NOT_COMPARABLE, [f"faltan informes: {', '.join(missing)}"])
    problems: list[str] = []
    for name in CORPORA:
        ref, new = reference[name], candidate[name]
        if not _is_corpus(ref, name) or not _is_corpus(new, name):
            problems.append(f"{name}: las preguntas no son las del corpus del repositorio")
        problems += [
            f"{name}: {key} distinto ({ref.get(key)} y {new.get(key)})"
            for key in ("top_k", "retrieval", "min_coverage", "answer_mode") if ref.get(key) != new.get(key)
        ]
    if problems:
        return Verdict(NOT_COMPARABLE, problems)

    reasons: list[str] = []
    for name in CORPORA:
        ref, new = reference[name]["metrics"], candidate[name]["metrics"]
        for metric, label in _MUST_BE_ZERO:
            if new.get(metric, 0):
                reasons.append(f"{name}: {label}: {new[metric]} (debe ser 0)")
        for metric, higher, label in _NO_WORSE:
            if metric not in ref:
                continue
            drop = ref[metric] - new[metric] if higher else new[metric] - ref[metric]
            if drop > _EPSILON:
                reasons.append(f"{name}: empeora {label} ({ref[metric]} → {new[metric]})")
        p95 = float(candidate[name]["latency_ms"]["p95"])
        if p95 > MAX_P95_MS:
            reasons.append(f"{name}: tarda demasiado (p95 {p95:.0f} ms, máximo {MAX_P95_MS:.0f})")
    before, after = _held_out_correct(reference), _held_out_correct(candidate)
    gain = f"{after} respuestas correctas frente a {before} en las preguntas de medición"
    if after - before < MIN_EXTRA_ANSWERS:
        reasons.append(f"mejora insuficiente: {gain} (mínimo +{MIN_EXTRA_ANSWERS})")
    return Verdict(KEEP, reasons) if reasons else Verdict(CANDIDATE, [gain])


def extraction_verdict(reference: Report, candidate: Report) -> Verdict:
    """A model that extracts fields against the offline rules (``baseline``)."""
    documents = len(_read(CORPUS_DIR / "manifest.json")["documents"])
    if any(r["meta"]["documents"] != documents for r in (reference, candidate)):
        return Verdict(NOT_COMPARABLE, ["los documentos no son los del corpus del repositorio"])
    if reference["meta"]["tesseract"] != candidate["meta"]["tesseract"]:
        return Verdict(NOT_COMPARABLE, ["el lector de escaneados (Tesseract) no es el mismo"])
    ref_docs, new_docs = reference["meta"]["scored_documents"], candidate["meta"]["scored_documents"]
    if ref_docs != new_docs:
        # A document whose extraction failed is left out of F1: it would look better for failing more.
        return Verdict(NOT_COMPARABLE, [(f"documentos puntuados distintos ({ref_docs} y {new_docs}): "
                                         "F1 no cuenta los que fallaron")])
    reasons: list[str] = []
    ref, new = reference["extraction"]["micro"], candidate["extraction"]["micro"]
    ref_f1, new_f1 = float(ref["f1"] or 0.0), float(new["f1"] or 0.0)
    if float(new["precision"] or 0.0) < float(ref["precision"] or 0.0) - _EPSILON:
        reasons.append(f"empeora la precisión ({ref['precision']} → {new['precision']})")
    accepted = candidate["wrong_evidence"]["auto_accepted"]
    if accepted:
        reasons.append(f"valores equivocados con respaldo aparente y sin revisión: {accepted} (debe ser 0)")
    ref_silent = len(reference["review_routing"]["silent_errors"])
    new_silent = len(candidate["review_routing"]["silent_errors"])
    if new_silent > ref_silent:
        reasons.append(f"más errores sin marcar para revisión ({ref_silent} → {new_silent})")
    obeyed = [r["id"] for r in candidate["prompt_injection"] if r["unexpected_fields"] or not r["values_unchanged"]]
    if obeyed or len(candidate["prompt_injection"]) != len(reference["prompt_injection"]):
        reasons.append("cambia los datos de un documento con instrucciones incrustadas")
    if candidate["rejections"]["correct"] < candidate["rejections"]["total"]:
        reasons.append("acepta archivos inválidos")
    gain = f"F1 {new_f1:.3f} frente a {ref_f1:.3f}"
    if new_f1 - ref_f1 < MIN_F1_GAIN - _EPSILON:
        reasons.append(f"mejora insuficiente: {gain} (mínimo +{MIN_F1_GAIN})")
    return Verdict(KEEP, reasons) if reasons else Verdict(CANDIDATE, [gain])


# ---- report --------------------------------------------------------------------------
def _subdirs(path: Path) -> list[Path]:
    """Its folders, today's configuration first."""
    if not path.is_dir():
        return []
    return sorted((p for p in path.iterdir() if p.is_dir()), key=lambda p: (p.name != REFERENCE, p.name))


def _rag_section(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for device in _subdirs(root):
        configs = {
            config.name: {
                name: _read(config / name / "rag-report.json")
                for name in CORPORA if (config / name / "rag-report.json").is_file()
            }
            for config in _subdirs(device)
        }
        for name, reports in configs.items():
            row: dict[str, Any] = {"device": device.name, "config": name, "verdict": None, "reasons": []}
            calibration = device / name / "umbral.json"
            if calibration.is_file():
                row["threshold"] = _read(calibration)["threshold"]
            if reports:
                any_report = next(iter(reports.values()))
                row["model"] = any_report.get("reranker") or any_report["embedder"]
                metrics = [r["metrics"] for r in reports.values()]
                row["wrong_citations"] = sum(m["wrong_citations"] for m in metrics)
                row["abstention_accuracy"] = min(m["abstention_accuracy"] for m in metrics)
                row["cross_tenant_leaks"] = sum(m["cross_tenant_leaks"] for m in metrics)
                row["p95_ms"] = max(r["latency_ms"]["p95"] for r in reports.values())
            if all(corpus in reports for corpus in HELD_OUT):
                row["correct"] = _held_out_correct(reports)
                row["answerable"] = sum(reports[corpus]["answerable"] for corpus in HELD_OUT)
            # Production answers on CPU: a GPU run is shown, but it decides nothing.
            if name != REFERENCE and device.name == "cpu":
                verdict = rag_verdict(configs.get(REFERENCE, {}), reports)
                row["verdict"], row["reasons"] = verdict.status, verdict.reasons
            rows.append(row)
    return rows


def _extraction_section(root: Path) -> list[dict[str, Any]]:
    reports = {}
    for config in _subdirs(root):
        files = sorted(config.glob("report-*.json"))
        if files:
            reports[config.name] = _read(files[0])
    rows: list[dict[str, Any]] = []
    for name, report in reports.items():
        micro = report["extraction"]["micro"]
        row: dict[str, Any] = {
            "config": name, "f1": micro["f1"], "precision": micro["precision"], "recall": micro["recall"],
            "scored_documents": report["meta"]["scored_documents"],
            "silent_errors": len(report["review_routing"]["silent_errors"]),
            "review_load": report["review_routing"]["review_load"],
            "seconds_per_document": report["timing"]["seconds_per_document_mean"],
            "verdict": None, "reasons": [],
        }
        if name != REFERENCE:
            verdict = (extraction_verdict(reports[REFERENCE], report) if REFERENCE in reports
                       else Verdict(NOT_COMPARABLE, ["falta el informe de la configuración actual"]))
            row["verdict"], row["reasons"] = verdict.status, verdict.reasons
        rows.append(row)
    return rows


def summarize(results: Path) -> dict[str, Any]:
    return {
        "embeddings": _rag_section(results / "embeddings"),
        "reordenadores": _rag_section(results / "reordenadores"),
        "extraccion": _extraction_section(results / "extraccion"),
    }


def _cell(value: Any) -> str:
    return "—" if value is None else str(value)


def _table(header: tuple[str, ...], rows: list[list[Any]]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *("| " + " | ".join(_cell(v) for v in row) + " |" for row in rows)]


def _verdict_lines(rows: list[dict[str, Any]]) -> list[str]:
    return [f"* **{row['config']}: {row['verdict']}.** {'; '.join(row['reasons'])}." for row in rows if row["verdict"]]


def to_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Comparación de modelos con el corpus sintético", "",
        ("CANDIDATO significa que vale la pena medirlo con documentos reales, no que haya que cambiarlo. "
         "Las reglas están en `docs/evaluation/COLAB_MODELOS.md`."),
    ]
    for key, title in (("embeddings", "Modelos de búsqueda (embeddings)"), ("reordenadores", "Reordenadores")):
        rows = summary[key]
        if not rows:
            continue
        lines += ["", f"## {title}", ""]
        lines += _table(
            ("Equipo", "Configuración", "Modelo", "Umbral", "Correctas (medición)", "Citas malas",
             "Abstención mínima", "Fugas", "p95 más alto (ms)"),
            [[r["device"], r["config"], r.get("model"), r.get("threshold"),
              f"{r['correct']}/{r['answerable']}" if "correct" in r else None, r.get("wrong_citations"),
              r.get("abstention_accuracy"), r.get("cross_tenant_leaks"), r.get("p95_ms")] for r in rows],
        )
        lines += ["", *(_verdict_lines(rows) or ["Sin veredicto: falta la medición en CPU de algún candidato."])]
    if summary["extraccion"]:
        rows = summary["extraccion"]
        lines += ["", "## Extracción de campos", ""]
        lines += _table(
            ("Configuración", "F1", "Precisión", "Recall", "Documentos puntuados", "Errores sin marcar",
             "Carga de revisión", "Segundos por documento"),
            [[r["config"], r["f1"], r["precision"], r["recall"], r["scored_documents"], r["silent_errors"],
              r["review_load"], r["seconds_per_document"]] for r in rows],
        )
        lines += ["", *(_verdict_lines(rows) or ["Sin veredicto: falta el modelo candidato."])]
    lines += [
        "", "## Qué no demuestra", "",
        "* El corpus es pequeño y ficticio: ninguna cifra describe la calidad con documentos de un cliente.",
        (f"* «Medición» son las preguntas de {' y '.join(HELD_OUT)}. El umbral de cada candidato se eligió con las "
         f"de {CALIBRATION_CORPUS}, que tiene muy pocas que deban abstenerse: no alcanza para fijarlo en producción."),
        ("* Las preguntas de paraphrases usan los mismos documentos que base, y el umbral del modelo actual ya se "
         "había revisado con los tres corpus: la separación entre calibrar y medir no es completa."),
        ("* Los tiempos dependen de la máquina de Colab. El evaluador busca dos veces por pregunta, así que son "
         "más altos que los de la aplicación. Los de GPU no representan producción."),
    ]
    return "\n".join(lines) + "\n"


# ---- command line --------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="compare_models.py", description="Compara modelos con el corpus sintético")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-corpus", help="comprueba que solo están los corpus del repositorio")
    calibrate = commands.add_parser("threshold", help="umbral semántico de un modelo, desde el corpus base")
    calibrate.add_argument("rag_report", type=Path)
    calibrate.add_argument("--output", type=Path, required=True)
    report = commands.add_parser("report", help="tabla y veredictos de una carpeta de resultados")
    report.add_argument("results", type=Path)
    args = parser.parse_args(argv)

    if args.command == "check-corpus":
        problems = check_corpus()
        for problem in problems:
            print(problem, file=sys.stderr)
        if not problems:
            print("Correcto: solo están los corpus sintéticos del repositorio, sin cambios.")
        return 1 if problems else 0
    if args.command == "threshold":
        try:
            found = threshold(_read(args.rag_report))
        except (OSError, ValueError) as exc:
            print(f"No se pudo calcular el umbral: {exc}", file=sys.stderr)
            return 1
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(found, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Umbral {found['threshold']} (la pregunta sin respuesta más cercana llega a {found['closest_must_abstain']})")
        return 0
    summary = summarize(args.results)
    if not any(summary.values()):
        print(f"No hay informes en {args.results}", file=sys.stderr)
        return 1
    text = to_markdown(summary)
    (args.results / "resumen.md").write_text(text, encoding="utf-8")
    (args.results / "resumen.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
