"""Periodic tasks: schedule shape, registration, and idempotency of a repeated run.

Deterministic and local. Whether beat actually fires these on time is checked by the beat smoke run
(docs/evaluation/beat-smoke-2026-10-27.txt), which needs a real broker and is not part of pytest.
"""

import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa

from app import worker
from app.core import settings
from app.db import SessionLocal, engine
from app.models import JobStatus, ProcessingJob, utcnow
from tests.conftest import make_pdf

EXPECTED = {
    # name in beat -> (task, maximum interval in seconds)
    "recover-stuck-jobs": ("app.worker.recover_stuck_jobs", 60),
    "purge-expired-data": ("app.worker.purge_expired_data", 3600),
    "process-vector-deletions": ("app.worker.process_vector_deletions", 60),
    "reconcile-storage": ("app.worker.reconcile_storage", 86400),
    # Agent plans (M8): resume plans whose worker died or whose broker message was lost.
    "recover-stuck-agent-plans": ("app.worker.recover_stuck_plans", 60),
    "evaluate-due-alerts": ("app.worker.evaluate_due_alerts", 3600),
}
# ContextRAG sync retirement phase 2: these tasks no longer exist.
RETIRED = {"deliver-contextrag-events": "app.worker.deliver_contextrag_events",
           "reconcile-contextrag": "app.worker.reconcile_contextrag"}


def test_every_expected_periodic_task_is_scheduled_with_its_interval() -> None:
    schedule = worker.celery_app.conf.beat_schedule
    assert set(schedule) == set(EXPECTED), "an unexpected or missing periodic task"
    for name, (task, max_interval) in EXPECTED.items():
        assert schedule[name]["task"] == task
        assert 0 < float(schedule[name]["schedule"]) <= max_interval, name


def test_every_scheduled_task_is_registered_with_celery() -> None:
    for entry in worker.celery_app.conf.beat_schedule.values():
        assert entry["task"] in worker.celery_app.tasks, entry["task"]


def test_retired_contextrag_tasks_are_gone() -> None:
    schedule = worker.celery_app.conf.beat_schedule
    for name, task in RETIRED.items():
        assert name not in schedule and task not in worker.celery_app.tasks


def test_a_task_that_runs_twice_on_the_same_state_changes_nothing_the_second_time(
    register, monkeypatch
) -> None:
    class OCR:
        def extract_pages(self, content: bytes) -> list[str]:
            return ["Idempotent periodic work."]

    monkeypatch.setattr(worker, "TesseractProvider", OCR)
    acct = register("idem")
    upload = acct.upload(acct.project(), make_pdf(1)).json()
    job_id = upload["job_id"]
    with SessionLocal() as db:  # a queued job whose message was lost long ago
        job = db.get(ProcessingJob, uuid.UUID(job_id))
        assert job is not None and job.status == JobStatus.queued
        job.enqueued_at = utcnow() - timedelta(seconds=settings().queued_stuck_seconds + 60)
        db.commit()
    first = worker.recover_stuck_jobs()
    second = worker.recover_stuck_jobs()
    assert first == 1
    assert second == 0  # the first run refreshed enqueued_at; the second finds nothing to do


@pytest.mark.parametrize("task_name", ["purge_expired_data", "reconcile_storage"])
def test_periodic_entry_points_are_callable_without_arguments(task_name: str) -> None:
    """Beat calls them with no arguments; a signature change would break them silently in production."""
    function = getattr(worker, task_name)
    function.run()  # Celery's task entry point, no arguments


def test_with_the_sync_retired_documents_are_processed_and_no_event_is_written(register, monkeypatch) -> None:
    """Retirement evidence: processing and deletion work and write nothing to the retained outbox table."""
    class OCR:
        def extract_pages(self, content: bytes) -> list[str]:
            return ["No outbox."]

    monkeypatch.setattr(worker, "TesseractProvider", OCR)
    acct = register("noout")
    upload = acct.upload(acct.project(), make_pdf(1)).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    assert acct.client.delete(f"/api/v1/documents/{upload['document_id']}?organization_id={acct.org}",
                              headers=acct.headers).status_code == 204
    assert "contextrag_events" not in sa.inspect(engine).get_table_names()
