"""Checks for an extraction corpus of your own (``python -m app.evaluation --corpus-dir DIR``).

``DIR`` holds ``manifest.json``, in the format of ``eval_corpus/manifest.json``, and the documents it
names (template: docs/evaluation/extraction_manifest_template.json). Both carry real text, and so do the
reports of a run, so nothing here prints a value: only document ids, file names, field names and counts.

Nothing from the application is imported at module level: ``app.evaluation.__main__`` decides where the
reports go before it sets the environment that the application reads on import.
"""

import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from app.evaluation import corpus

KINDS = (corpus.DIGITAL, corpus.SCANNED, corpus.MULTIPAGE, corpus.MALFORMED, corpus.ADVERSARIAL)
MIN_DOCUMENTS = 30  # a first figure; under this one document moves the rate by more than three points
# Document ids and types become file names and URL parameters.
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def git_would_record(path: Path) -> bool:
    """Is ``path`` tracked by git, or inside a work tree that does not ignore it? Also True when git cannot
    say (not installed, or it refuses to read the repository): the caller then keeps real text out."""
    path = path.resolve()
    root = next((parent for parent in path.parents if (parent / ".git").exists()), None)
    if root is None:
        return False
    try:
        # Exit code 0 only for an ignored path; a tracked file is never reported as ignored.
        result = subprocess.run(["git", "check-ignore", "-q", "--", str(path)], cwd=root,
                                capture_output=True, check=False)
    except OSError:
        return True
    return result.returncode != 0


def output_problem(output_dir: Path) -> str | None:
    """Why the reports of a corpus of your own may not be written to ``output_dir``, or None."""
    if not git_would_record(output_dir / "report.json"):
        return None
    return (f"refusing to write the reports to {output_dir}: git does not ignore that folder, and the reports "
            "contain text from the documents. Use a folder under backend/eval_private/ (ignored by git) or one "
            "outside any repository.")


def _truth_problems(schema: dict[str, Any], truth: dict[str, Any]) -> list[str]:
    from app import rut
    from app.validation import local_validator

    declared: dict[str, Any] = schema["properties"]
    problems = []
    unknown, missing = sorted(set(truth) - set(declared)), sorted(set(declared) - set(truth))
    if unknown:
        problems.append(f"fields that are not in the schema: {', '.join(unknown)}")
    if missing:
        problems.append(f"fields without annotation (write null when the document does not have them): {', '.join(missing)}")
    # null means "not in the document" and is valid for every field, required ones included.
    present = {name: value for name, value in truth.items() if name in declared and value is not None}
    failed: dict[str, set[str]] = {}
    for error in local_validator(schema).iter_errors(present):
        if error.path:  # an error of the object as a whole (a required field left out) is not about a value
            failed.setdefault(str(error.path[0]), set()).add(str(error.validator))
    for name, value in present.items():
        spec = declared[name]
        if isinstance(spec, dict) and spec.get("format") == "cl-rut" and isinstance(value, str) and not rut.is_valid(value):
            failed.setdefault(name, set()).add("cl-rut check digit")
    problems += [f"the value of {name} breaks its schema ({', '.join(sorted(rules))})"
                 for name, rules in sorted(failed.items())]
    return problems


def _pages_problem(pages: Any, page_count: int | None) -> str | None:
    if not isinstance(pages, list) or not all(
        isinstance(page, list) and all(isinstance(line, str) for line in page) for page in pages
    ):
        return "'pages' is a list of pages, each one a list of lines (or [] without annotated text)"
    if pages and page_count is not None and len(pages) != page_count:
        return f"'pages' annotates {len(pages)} pages and the file has {page_count}"
    return None


def validate(directory: Path) -> tuple[list[str], list[str], dict[str, Any]]:
    """``(errors, warnings, summary)`` of the corpus in ``directory``. An error would make the evaluation
    wrong or put real text in git; a warning is something to know when reading the result."""
    from app import calibration
    from app.processing import ProcessingError, extract_pdf_pages
    from app.routers.schemas import schema_problem

    errors: list[str] = []
    warnings: list[str] = []
    try:
        manifest = corpus.load(directory)
    except OSError:
        return [f"manifest.json not found in {directory}"], [], {}
    except ValueError as exc:  # not UTF-8, or not JSON
        where = f" (line {exc.lineno})" if isinstance(exc, json.JSONDecodeError) else ""
        return [f"manifest.json is not valid UTF-8 JSON{where}"], [], {}
    schemas = manifest.get("schemas") if isinstance(manifest, dict) else None
    documents = manifest.get("documents") if isinstance(manifest, dict) else None
    if not (isinstance(schemas, dict) and schemas and isinstance(documents, list) and documents):
        return ["manifest.json needs 'schemas' (an object) and 'documents' (a list), and neither may be empty"], [], {}
    if git_would_record(directory / "manifest.json"):
        errors.append("manifest.json is in a folder that git does not ignore: a real corpus must stay out of the repository")

    usable: dict[str, dict[str, Any]] = {}
    for doc_type, schema in schemas.items():
        problem = schema_problem(schema)  # the rule the API applies when a schema is saved
        if problem is None and not (isinstance(schema.get("properties"), dict) and schema["properties"]):
            problem = "declares no 'properties'"
        if problem is None and not _NAME.fullmatch(doc_type):
            problem = "a type name takes only letters without accents, digits, '_', '-' and '.' (64 at most)"
        if problem:
            errors.append(f"schemas[{doc_type!r}]: {problem}")
        else:
            usable[doc_type] = schema

    by_type: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    ids: set[str] = set()
    contents: dict[str, str] = {}
    values: dict[str, int] = {}  # annotated values per document
    pages_total = needs_ocr = with_text = 0
    for i, entry in enumerate(documents):
        doc_id = entry.get("id") if isinstance(entry, dict) else None
        where = f"documents[{i}] ({doc_id})"
        if not isinstance(doc_id, str) or not _NAME.fullmatch(doc_id):
            errors.append(f"documents[{i}]: needs an 'id' of letters without accents, digits, '_', '-' and '.' (64 at most)")
            continue
        if doc_id in ids:
            errors.append(f"{where}: duplicated id")
            continue
        ids.add(doc_id)
        kind, doc_type, name = entry.get("kind"), entry.get("doc_type"), entry.get("file")
        if kind not in KINDS:
            errors.append(f"{where}: 'kind' must be one of {', '.join(KINDS)}")
        if not isinstance(doc_type, str) or doc_type not in schemas:
            errors.append(f"{where}: 'doc_type' is not one of the types in 'schemas'")
        by_kind[str(kind)] += 1
        by_type[str(doc_type)] += 1

        file = directory / name if isinstance(name, str) and name else None
        if file is None or not file.resolve().is_relative_to(directory.resolve()) or not file.is_file():
            errors.append(f"{where}: 'file' not found inside the corpus folder: {name}")
            continue
        if git_would_record(file):
            errors.append(f"{where}: git does not ignore {name}: real documents must stay out of the repository")
        content = file.read_bytes()
        same = contents.setdefault(hashlib.sha256(content).hexdigest(), doc_id)
        if same != doc_id:
            errors.append(f"{where}: same file as {same}: DocuMind refuses a duplicate")

        truth = entry.get("truth")
        expect_reject = entry.get("expect_reject") or []
        if kind == corpus.MALFORMED or expect_reject:
            if kind != corpus.MALFORMED or not isinstance(expect_reject, list) or not expect_reject or truth:
                errors.append(f"{where}: a file that must be refused has kind {corpus.MALFORMED}, its codes in "
                              "'expect_reject' and an empty 'truth'")
            continue
        page_count = None
        try:
            texts = extract_pdf_pages(content)
        except ProcessingError as exc:
            # Kept in the corpus on purpose: leaving out what DocuMind cannot read would inflate the rate.
            warnings.append(f"{where}: DocuMind cannot read this file ({exc.code}); it will count as not approved")
        else:
            page_count = len(texts)
            pages_total += page_count
            needs_ocr += any(not text.strip() for text in texts)
        problem = _pages_problem(entry.get("pages") or [], page_count)
        if problem:
            errors.append(f"{where}: {problem}")
        with_text += bool(entry.get("pages"))
        if not isinstance(truth, dict):
            errors.append(f"{where}: 'truth' must be an object with every field of its schema")
        elif isinstance(doc_type, str) and doc_type in usable:
            errors += [f"{where}: {problem}" for problem in _truth_problems(usable[doc_type], truth)]
            values[doc_id] = sum(value is not None for value in truth.values())

    fit_ids = corpus.calibration_fit_ids(values)
    fit_values = sum(n for doc_id, n in values.items() if doc_id in fit_ids)
    if len(values) < MIN_DOCUMENTS:
        warnings.append(f"{len(values)} annotated documents: the target for a first figure is {MIN_DOCUMENTS} to 50, "
                        "and 100 or more for a holdout")
    if fit_values < calibration.MIN_VALUES:
        warnings.append(f"{fit_values} annotated values in the calibration part (3 of 4 documents): a confidence map "
                        f"needs {calibration.MIN_VALUES} to be used")
    if values and not needs_ocr:
        warnings.append("no scanned pages: OCR will not be evaluated")
    if values and not with_text:
        warnings.append("no document has annotated page text: the OCR error rate and the OCR/extraction split of "
                        "errors will be blank")
    summary = {
        "documents": len(ids), "by_type": dict(sorted(by_type.items())), "by_kind": dict(sorted(by_kind.items())),
        "pages": pages_total, "documents_needing_ocr": needs_ocr, "documents_with_page_text": with_text,
        "annotated_values": sum(values.values()), "annotated_values_in_calibration_part": fit_values,
    }
    return errors, warnings, summary
