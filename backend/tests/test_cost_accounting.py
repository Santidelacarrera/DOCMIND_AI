"""Per-document LLM cost: every paid call is counted and an optional cap stops runaway spend.

Before this, a rejected answer that was re-asked, or a repair answer that came back unusable,
was billed by the provider but missing from the run's tokens and cost.
"""

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app import processing, worker
from app.core import settings
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.models import ExtractionRun, ProcessingJob
from app.processing import add_usage, estimate_cost, price_configured, projected_cost

INVALID = {"fields": None, "confidence": None}
VALID = {"fields": {"invoice_number": "INV-1"}, "confidence": {"invoice_number": 0.95}}


class Scripted:
    """A provider that returns the given answers in order (the last one repeats)."""

    def __init__(self, *answers: tuple[dict[str, Any], int, int]) -> None:
        self.answers = list(answers)
        self.calls = 0

    def extract(self, text: str, schema: dict[str, Any], prompt_instructions: str | None = None) -> dict[str, Any]:
        self.calls += 1
        answer, prompt, completion = self.answers[min(self.calls, len(self.answers)) - 1]
        return {**answer, "usage": {"prompt_tokens": prompt, "completion_tokens": completion, "estimated": False}}


@pytest.fixture
def paid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings(), "llm_provider", "openai")
    monkeypatch.setattr(settings(), "openai_input_price_per_1m", 0.15)
    monkeypatch.setattr(settings(), "openai_output_price_per_1m", 0.60)


def _process(acct: Any, provider: Scripted, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(worker, "llm", lambda: provider)
    upload = acct.upload(acct.project(), digital_pdf([["Invoice Number: INV-1", "Total Due: $100.00"]])).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    return upload


def _run(document_id: str) -> ExtractionRun:
    with SessionLocal() as db:
        run = db.scalar(select(ExtractionRun).where(ExtractionRun.document_id == uuid.UUID(document_id)))
        assert run is not None
        db.expunge(run)
        return run


def test_add_usage_counts_every_call_and_keeps_the_estimate_flag() -> None:
    total: dict[str, Any] = {}
    add_usage(total, {"prompt_tokens": 10, "completion_tokens": 2, "estimated": False})
    add_usage(total, {"prompt_tokens": 5, "completion_tokens": 1, "estimated": True, "llm_calls": 3})
    add_usage(total, None)  # a provider that reports nothing is still one paid call
    assert total == {"llm_calls": 5, "prompt_tokens": 15, "completion_tokens": 3, "estimated": True}


def test_a_rejected_answer_that_is_re_asked_is_still_counted(client, register, paid, monkeypatch) -> None:
    provider = Scripted((INVALID, 100, 10), (VALID, 200, 20))
    upload = _process(register(), provider, monkeypatch)
    run = _run(upload["document_id"])
    assert provider.calls == 2
    assert (run.prompt_tokens, run.completion_tokens) == (300, 30)
    assert run.estimated_cost == pytest.approx(estimate_cost(300, 30))


def test_an_unusable_repair_answer_is_still_counted(client, register, paid, monkeypatch) -> None:
    acct = register()
    client.post(
        f"/api/v1/schemas?organization_id={acct.org}&name=invoice",
        json={"type": "object", "properties": {"invoice_number": {"type": "string", "pattern": "^X"}}},
        headers=acct.headers,
    )
    provider = Scripted((VALID, 100, 10), (INVALID, 50, 5))
    upload = _process(acct, provider, monkeypatch)
    run = _run(upload["document_id"])
    assert provider.calls == 2  # the extraction and its repair
    assert (run.prompt_tokens, run.completion_tokens) == (150, 15)
    assert run.requires_review  # the schema violation stays flagged


def test_a_failed_run_records_what_its_rejected_answers_cost(client, register, paid, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "llm_invalid_output_retries", 1)
    provider = Scripted((INVALID, 100, 10))
    upload = _process(register(), provider, monkeypatch)
    run = _run(upload["document_id"])
    assert run.error == "LLM_SCHEMA_INVALID" and provider.calls == 2
    assert (run.prompt_tokens, run.completion_tokens) == (200, 20)
    assert run.estimated_cost == pytest.approx(estimate_cost(200, 20))


def test_a_document_over_the_cost_cap_fails_before_any_call(client, register, paid, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "max_cost_per_document_usd", 0.000001)
    provider = Scripted((VALID, 100, 10))
    upload = _process(register(), provider, monkeypatch)
    assert provider.calls == 0
    with SessionLocal() as db:
        job = db.get(ProcessingJob, uuid.UUID(upload["job_id"]))
        assert job is not None and job.failure_code == "COST_BUDGET_EXCEEDED"
    run = _run(upload["document_id"])
    assert run.error == "COST_BUDGET_EXCEEDED" and run.requires_review
    assert (run.prompt_tokens, run.completion_tokens, run.estimated_cost) == (0, 0, 0.0)


def test_re_asking_an_unusable_answer_over_the_cap_fails_with_the_budget(client, register, paid, monkeypatch) -> None:
    # The first call fits the cap; what it actually cost leaves no room to ask again.
    monkeypatch.setattr(settings(), "max_cost_per_document_usd", 0.05)
    monkeypatch.setattr(settings(), "llm_invalid_output_retries", 1)
    provider = Scripted((INVALID, 1_000_000, 10))
    upload = _process(register(), provider, monkeypatch)
    assert provider.calls == 1
    with SessionLocal() as db:
        job = db.get(ProcessingJob, uuid.UUID(upload["job_id"]))
        assert job is not None and job.failure_code == "COST_BUDGET_EXCEEDED"
    run = _run(upload["document_id"])
    assert run.error == "COST_BUDGET_EXCEEDED" and run.prompt_tokens == 1_000_000


def test_the_cap_skips_a_repair_that_would_pass_it(client, register, paid, monkeypatch) -> None:
    acct = register()
    client.post(
        f"/api/v1/schemas?organization_id={acct.org}&name=invoice",
        json={"type": "object", "properties": {"invoice_number": {"type": "string", "pattern": "^X"}}},
        headers=acct.headers,
    )
    # The first call fits the cap; what it actually cost leaves no room for the re-ask.
    monkeypatch.setattr(settings(), "max_cost_per_document_usd", 0.05)
    provider = Scripted((VALID, 1_000_000, 10))
    upload = _process(acct, provider, monkeypatch)
    run = _run(upload["document_id"])
    assert provider.calls == 1 and run.requires_review and run.error is None


def test_the_cap_only_applies_when_prices_are_known(monkeypatch) -> None:
    monkeypatch.setattr(settings(), "llm_provider", "gemini")
    monkeypatch.setattr(settings(), "gemini_input_price_per_1m", 0.0)
    monkeypatch.setattr(settings(), "gemini_output_price_per_1m", 0.0)
    assert not price_configured()
    monkeypatch.setattr(settings(), "llm_provider", "mock")
    assert not price_configured()


def test_projected_cost_grows_with_the_number_of_windows(paid, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "openai_max_input_chars", 1_000)
    assert projected_cost(3_000) > projected_cost(900) > 0


def test_windowed_extraction_reports_its_number_of_calls() -> None:
    provider = Scripted((VALID, 10, 1))
    result = processing.extract_pages_windowed(provider, ["a" * 600, "b" * 600, "c" * 600], {}, max_chars=700)
    assert result["usage"]["llm_calls"] == provider.calls >= 2


def test_windowed_extraction_can_be_limited_to_some_pages() -> None:
    pages = ["a" * 600, "b" * 600, "c" * 600, "d" * 600]
    every = Scripted((VALID, 10, 1))
    processing.extract_pages_windowed(every, pages, {}, max_chars=700)
    only_last = Scripted((VALID, 10, 1))
    result = processing.extract_pages_windowed(only_last, pages, {}, max_chars=700, only_pages={4})
    assert only_last.calls == result["usage"]["llm_calls"] < every.calls
    nowhere = Scripted((VALID, 10, 1))
    processing.extract_pages_windowed(nowhere, pages, {}, max_chars=700, only_pages={99})
    assert nowhere.calls == every.calls  # no window holds that page: read them all


def test_repair_pages_point_at_the_values_to_fix_or_at_the_whole_document() -> None:
    pages = ["Invoice Number: INV-1", "Total Due: 100", "RUT: 11.111.111-K"]
    issue = {"rule": "cl_rut", "field": "rut", "message": "bad"}
    assert worker._repair_pages([issue], {"rut": "11.111.111-K"}, pages) == {3}
    assert worker._repair_pages([issue], {"rut": None}, pages) is None  # missing: could be anywhere
    assert worker._repair_pages([issue], {"rut": "not in the text"}, pages) is None
    assert worker._repair_pages([{"rule": "schema", "message": "object"}], {}, pages) is None


def test_a_repair_on_a_long_document_only_re_reads_the_page_of_the_bad_value(client, register, paid, monkeypatch) -> None:
    acct = register()
    client.post(
        f"/api/v1/schemas?organization_id={acct.org}&name=invoice",
        json={"type": "object", "properties": {"invoice_number": {"type": "string", "pattern": "^X"}}},
        headers=acct.headers,
    )
    monkeypatch.setattr(settings(), "openai_max_input_chars", 120)
    pages = [["Filler text for page one", "y" * 80], ["Filler text for page two", "z" * 80],
             ["Invoice Number: INV-1", "Total Due: $100.00", "w" * 60]]
    upload = acct.upload(acct.project(), digital_pdf(pages)).json()
    asked: list[str] = []

    class Recording(Scripted):
        def extract(self, text: str, schema: dict[str, Any], prompt_instructions: str | None = None) -> dict[str, Any]:
            asked.append("repair" if prompt_instructions and "failed validation" in prompt_instructions else "first")
            return super().extract(text, schema, prompt_instructions)

    provider = Recording((VALID, 10, 1))
    monkeypatch.setattr(worker, "llm", lambda: provider)
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    assert _run(upload["document_id"]).requires_review
    # The first pass reads every window; the repair only the window(s) holding page 3.
    assert asked.count("first") >= 3 and 1 <= asked.count("repair") < asked.count("first")
