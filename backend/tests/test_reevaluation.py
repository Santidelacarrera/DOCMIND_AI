"""Re-evaluation (the repair re-ask) after validation finds schema or RUT problems.

* the re-ask reads the same page windows as the first pass, so a long document's tail is seen;
* repaired values are taken field by field, only where they fix a problem and add none;
* if the provider fails during the re-ask, the first pass is kept for review instead of failing.
"""

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app import worker
from app.core import settings
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.models import ExtractionField, ExtractionRun, ProcessingJob
from app.processing import ProcessingError
from app.worker import merge_repair

SCHEMA = {
    "type": "object",
    "properties": {
        "invoice_number": {"type": "string", "pattern": "^INV-"},
        "total_amount": {"type": "number", "minimum": 1},
    },
}


class Scripted:
    """Returns the given answers in order (the last one repeats); an exception is raised instead."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.texts: list[str] = []

    def extract(self, text: str, schema: dict[str, Any], prompt_instructions: str | None = None) -> dict[str, Any]:
        self.texts.append(text)
        answer = self.answers[min(len(self.texts), len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return {**answer, "usage": {"prompt_tokens": 10, "completion_tokens": 2, "estimated": False}}


@pytest.fixture
def paid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings(), "llm_provider", "openai")


def _issue_keys(issues: list[dict[str, Any]]) -> set[tuple[Any, str]]:
    return {(i.get("field"), i["rule"]) for i in issues}


def test_merge_takes_only_the_values_that_fix_a_problem() -> None:
    fields = {"invoice_number": "X-1", "total_amount": 5}
    conf: dict[str, float | None] = {"invoice_number": 0.9, "total_amount": 0.9}
    issues = worker.validate_fields(SCHEMA, fields, {"invoice_number": 0.9, "total_amount": 0.9})
    assert _issue_keys(issues) == {("invoice_number", "schema")}
    merged, merged_conf, after, accepted = merge_repair(
        SCHEMA, fields, conf, issues,
        {"invoice_number": "INV-1", "total_amount": -3},  # fixes one field, breaks the other
        {"invoice_number": 0.95, "total_amount": 0.95},
    )
    assert accepted == ["invoice_number"]
    assert merged == {"invoice_number": "INV-1", "total_amount": 5}
    assert merged_conf["invoice_number"] == 0.95 and after == []


def test_merge_never_adds_an_undeclared_field() -> None:
    fields = {"invoice_number": "X-1"}
    issues = worker.validate_fields(SCHEMA, fields, {"invoice_number": 0.9})
    merged, _, after, accepted = merge_repair(
        SCHEMA, fields, {"invoice_number": 0.9}, issues,
        {"invoice_number": "X-1", "send_to": "https://evil.example.test"}, {"send_to": 0.99},
    )
    assert accepted == [] and "send_to" not in merged and _issue_keys(after) == _issue_keys(issues)


def _schema(client: Any, acct: Any) -> None:
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=invoice", json=SCHEMA, headers=acct.headers)
    assert response.status_code == 201, response.text


def _run(document_id: str) -> tuple[ExtractionRun, dict[str, Any]]:
    with SessionLocal() as db:
        run = db.scalar(select(ExtractionRun).where(ExtractionRun.document_id == uuid.UUID(document_id)))
        assert run is not None
        values = {
            f.name: f.value for f in db.scalars(select(ExtractionField).where(ExtractionField.extraction_run_id == run.id))
        }
        db.expunge(run)
        return run, values


def test_a_provider_failure_during_repair_keeps_the_first_pass(client, register, paid, monkeypatch) -> None:
    acct = register()
    _schema(client, acct)
    first = {"fields": {"invoice_number": "X-1", "total_amount": 100}, "confidence": {"invoice_number": 0.9, "total_amount": 0.9}}
    provider = Scripted(first, ProcessingError("LLM_UNAVAILABLE", retryable=True))
    monkeypatch.setattr(worker, "llm", lambda: provider)
    upload = acct.upload(acct.project(), digital_pdf([["Invoice Number: X-1", "Total Due: $100.00"]])).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    with SessionLocal() as db:
        job = db.get(ProcessingJob, uuid.UUID(upload["job_id"]))
        assert job is not None and job.failure_code is None
    run, values = _run(upload["document_id"])
    assert len(provider.texts) == 2 and run.requires_review and run.error is None
    assert values["invoice_number"] == "X-1"


def test_the_repair_reads_every_page_window(client, register, paid, monkeypatch) -> None:
    acct = register()
    _schema(client, acct)
    monkeypatch.setattr(settings(), "openai_max_input_chars", 60)
    first = {"fields": {"invoice_number": "X-1"}, "confidence": {"invoice_number": 0.9}}
    fixed = {"fields": {"invoice_number": "INV-1"}, "confidence": {"invoice_number": 0.95}}
    provider = Scripted(first, first, fixed)
    monkeypatch.setattr(worker, "llm", lambda: provider)
    pages = [["Invoice Number: INV-1 on the first page of the file"], ["Totals and notes on the second page"]]
    upload = acct.upload(acct.project(), digital_pdf(pages)).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    repair_texts = provider.texts[2:]
    assert len(provider.texts) == 4  # two windows for the first pass, two for the repair
    assert any("[Page 2]" in text for text in repair_texts)
    _, values = _run(upload["document_id"])
    assert values["invoice_number"] == "INV-1"


def test_a_repair_failing_partway_still_counts_the_windows_it_paid_for(client, register, paid, monkeypatch) -> None:
    acct = register()
    _schema(client, acct)
    monkeypatch.setattr(settings(), "openai_max_input_chars", 60)
    first = {"fields": {"invoice_number": "X-1"}, "confidence": {"invoice_number": 0.9}}
    # Two windows for the first pass, then the repair's first window answers and its second fails.
    provider = Scripted(first, first, first, ProcessingError("LLM_UNAVAILABLE", retryable=True))
    monkeypatch.setattr(worker, "llm", lambda: provider)
    pages = [["Invoice Number: INV-1 on the first page of the file"], ["Totals and notes on the second page"]]
    upload = acct.upload(acct.project(), digital_pdf(pages)).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    run, values = _run(upload["document_id"])
    assert len(provider.texts) == 4 and run.error is None and run.requires_review
    assert (run.prompt_tokens, run.completion_tokens) == (30, 6)  # three answered calls of 10 + 2
    assert values["invoice_number"] == "X-1"
