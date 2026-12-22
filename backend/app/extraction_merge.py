"""Extraction results held in memory, and how a repair answer is merged into the first one."""

import uuid
from dataclasses import dataclass
from typing import Any

from app import calibration as calibration_mod
from app.processing import (
    estimate_tokens,
)
from app.provenance import (
    Evidence,
    locate,
)
from app.validation import (
    validate_fields,
)


@dataclass
class _Computed:
    pages_text: list[str]
    ocr_used: bool
    ocr_confidences: list[float | None]
    result: dict[str, Any]
    fields: dict[str, Any]
    confidence_by_field: dict[str, float | None]
    issues: list[dict[str, Any]]
    schema_version_id: uuid.UUID | None
    usage: dict[str, Any]
    evidence: dict[str, Evidence]
    tables_detected: int = 0
    format_name: str = "pdf"
    # 1-based pages whose text came from OCR; ``None`` = every page when ``ocr_used`` (full OCR).
    ocr_page_numbers: set[int] | None = None


REPAIRABLE_RULES = ("schema", "cl_rut")


def _calibrated(calibration: "calibration_mod.Calibration | None", value: float | None) -> float | None:
    return calibration.apply(value) if calibration is not None else value


def merge_repair(
    json_schema: dict[str, Any] | None,
    fields: dict[str, Any],
    confidence: dict[str, float | None],
    issues: list[dict[str, Any]],
    repaired_fields: dict[str, Any],
    repaired_confidence: dict[str, float | None],
) -> tuple[dict[str, Any], dict[str, float | None], list[dict[str, Any]], list[str]]:
    """Take a repaired value field by field, only where it removes a repairable issue and adds none.

    Comparing whole answers by their number of issues let two serious problems replace two minor
    ones, and let a repair answer quietly drop or change fields that were already fine.
    """

    def known(conf: dict[str, float | None]) -> dict[str, float]:
        return {name: score for name, score in conf.items() if score is not None}

    def repairable(found: list[dict[str, Any]]) -> int:
        return sum(1 for issue in found if issue["rule"] in REPAIRABLE_RULES)

    def keys(found: list[dict[str, Any]]) -> set[tuple[Any, str]]:
        return {(issue.get("field"), issue["rule"]) for issue in found}

    accepted: list[str] = []
    for name, value in repaired_fields.items():
        if name in fields and fields[name] == value:
            continue
        trial_fields = {**fields, name: value}
        trial_conf = {**confidence, name: repaired_confidence.get(name)}
        trial_issues = validate_fields(json_schema, trial_fields, known(trial_conf))
        if repairable(trial_issues) < repairable(issues) and not keys(trial_issues) - keys(issues):
            fields, confidence, issues = trial_fields, trial_conf, trial_issues
            accepted.append(name)
    return fields, confidence, issues, accepted


def _repair_pages(issues: list[dict[str, Any]], fields: dict[str, Any], pages_text: list[str]) -> set[int] | None:
    """Pages that hold the values a repair has to fix, or None to re-read the whole document.

    A field that is missing, empty or not found in the text (or an issue about the whole object)
    may be anywhere, so it needs every window.
    """
    pages: set[int] = set()
    for issue in issues:
        name = issue.get("field")
        if not isinstance(name, str) or name not in fields:
            return None
        page = locate(fields[name], pages_text).page
        if page is None:
            return None
        pages.add(page)
    return pages or None


def _with_token_estimate(usage: dict[str, Any], text: str, result: Any) -> dict[str, Any]:
    """Usage as reported, or a character-based estimate when the provider reported none."""
    if "prompt_tokens" in usage:
        return usage
    return {
        "prompt_tokens": estimate_tokens(text),
        "completion_tokens": estimate_tokens(str(result)),
        "estimated": True,
        "llm_calls": int(usage.get("llm_calls") or 0),
    }
