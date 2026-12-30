"""Automatizaciones por eventos (DocuMind 2.0, M18). Datos sintéticos: PDFs en blanco con OCR falso.

El LLM mock extrae customer_name "Juan Pérez", invoice_number "TEST-001", total_amount 15000 (confianza
0,55, bajo el umbral 0,70) y document_type; el OCR falso clasifica el documento como "invoice". Las
personas son cuentas sintéticas agregadas a la organización con el rol de cada prueba.
"""

import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from alembic import command
from app import automations, retention, worker
from app.db import Base, SessionLocal
from app.models import (
    ApprovalRequest,
    AuditLog,
    AutomationRule,
    AutomationRun,
    Document,
    DocumentVersion,
    ExtractionRun,
    JobStatus,
    OrganizationMember,
    ProcessingJob,
    Role,
    RunStatus,
    Webhook,
    WebhookDelivery,
    utcnow,
)
from app.processing import ProcessingError
from tests.conftest import make_pdf

TAG = {"type": "add_tag", "tag": "revisar"}


@pytest.fixture(autouse=True)
def _queued_automation_webhooks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str, dict[str, Any]]]:
    calls: list[tuple[str, str, str, dict[str, Any]]] = []
    monkeypatch.setattr(
        worker.dispatch_automation_webhook, "delay",
        lambda org, webhook_id, event, payload: calls.append((org, webhook_id, event, payload)),
    )
    worker.queued_automation_webhooks = calls  # type: ignore[attr-defined]
    return calls


# ------------------------------------------------------------------------------------------- helpers


class Org:
    def __init__(self, client: Any, register: Any, label: str = "automatiza") -> None:
        self.client = client
        self.register = register
        self.owner = register(label)
        self.org = self.owner.org
        self.project = self.owner.project("p1")

    def person(self, label: str, role: Role) -> Any:
        acct = self.register(label)
        acct.user = self.client.get("/api/v1/auth/me", headers=acct.headers).json()["id"]
        with SessionLocal.begin() as db:
            db.add(OrganizationMember(organization_id=uuid.UUID(self.org), user_id=uuid.UUID(acct.user), role=role))
        return acct

    def rule(self, event: str, actions: list[dict[str, Any]], conditions: list[dict[str, Any]] | None = None,
             acct: Any | None = None, **extra: Any) -> Any:
        body = {"name": "Regla sintética", "event": event, "conditions": conditions or [], "actions": actions,
                **extra}
        return self.client.post(
            f"/api/v1/automations/rules?organization_id={self.org}", json=body, headers=(acct or self.owner).headers
        )

    def made(self, event: str, actions: list[dict[str, Any]], conditions: list[dict[str, Any]] | None = None,
             **extra: Any) -> dict[str, Any]:
        response = self.rule(event, actions, conditions, **extra)
        assert response.status_code == 201, response.text
        return dict(response.json())

    def upload(self, project: str | None = None, filename: str = "factura-sintetica.pdf") -> dict[str, Any]:
        return dict(self.owner.upload(project or self.project, make_pdf(1), filename).json())

    def process(self, project: str | None = None, filename: str = "factura-sintetica.pdf") -> str:
        upload = self.upload(project, filename)
        worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
        return str(upload["document_id"])

    def document(self, document_id: str) -> Document:
        with SessionLocal() as db:
            doc = db.get(Document, uuid.UUID(document_id))
            assert doc is not None
            return doc

    def runs(self, acct: Any | None = None, query: str = "") -> dict[str, Any]:
        response = self.client.get(
            f"/api/v1/automations/runs?organization_id={self.org}{query}", headers=(acct or self.owner).headers
        )
        assert response.status_code == 200, response.text
        return dict(response.json())

    def field(self, document_id: str, name: str) -> dict[str, Any]:
        data = self.client.get(
            f"/api/v1/documents/{document_id}/extraction?organization_id={self.org}", headers=self.owner.headers
        ).json()
        return dict(next(f for f in data["fields"] if f["name"] == name))

    def correct(self, document_id: str, name: str, value: Any) -> Any:
        field = self.field(document_id, name)
        return self.client.patch(
            f"/api/v1/extraction-fields/{field['id']}?organization_id={self.org}&reason=sintetico",
            content=json.dumps(value), headers={**self.owner.headers, "Content-Type": "application/json"},
        )

    def set_category(self, document_id: str, category: str) -> Any:
        return self.client.patch(
            f"/api/v1/documents/{document_id}/metadata?organization_id={self.org}",
            json={"category": category}, headers=self.owner.headers,
        )

    def webhook(self, url: str = "https://example.com/automatizaciones", events: list[str] | None = None) -> str:
        response = self.client.post(
            f"/api/v1/webhooks?organization_id={self.org}",
            json={"url": url, "events": events or ["document.completed"]}, headers=self.owner.headers,
        )
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def workflow(self) -> str:
        response = self.client.post(
            f"/api/v1/approvals/workflows?organization_id={self.org}",
            json={"name": "Facturas", "applies_to": "any",
                  "steps": [{"name": "Revisión", "min_role": "member", "required_approvals": 1}]},
            headers=self.owner.headers,
        )
        assert response.status_code == 201, response.text
        return str(response.json()["id"])


def _runs_of(rule_id: str) -> list[AutomationRun]:
    with SessionLocal() as db:
        return list(db.scalars(select(AutomationRun).where(AutomationRun.rule_id == uuid.UUID(rule_id))).all())


# -------------------------------------------------------------------------------------------- events


def test_document_processed_runs_matching_rule_and_records_it(client: Any, register: Any) -> None:
    o = Org(client, register)
    rule = o.made(
        "document.processed", [TAG],
        [{"type": "category", "equals": "invoice"},
         {"type": "field", "field": "total_amount", "op": "gte", "number": 10000},
         {"type": "field", "field": "invoice_number", "op": "eq", "text": "test-001"},
         {"type": "project", "project_id": o.project}],
    )
    document = o.process()
    assert "revisar" in o.document(document).tags
    [run] = o.runs()["items"]
    assert run["rule_id"] == rule["id"] and run["document_id"] == document
    assert run["status"] == "ok" and run["detail"] == "add_tag:TAGGED" and run["event"] == "document.processed"
    assert run["rule_name"] == "Regla sintética" and run["filename"] == "factura-sintetica.pdf"


def test_conditions_that_do_not_hold_record_a_skipped_run(client: Any, register: Any) -> None:
    o = Org(client, register)
    rule = o.made(
        "document.processed", [TAG],
        [{"type": "field", "field": "total_amount", "op": "gt", "number": 20000},
         {"type": "field", "field": "no_existe", "op": "eq", "number": 1},
         {"type": "category", "equals": "contract"}],
    )
    document = o.process()
    assert "revisar" not in (o.document(document).tags or [])
    [run] = _runs_of(rule["id"])
    assert run.status == "skipped"
    assert run.detail and "field:FIELD_NO_MATCH" in run.detail and "field:FIELD_MISSING" in run.detail
    assert "category:CATEGORY_DIFFERENT" in run.detail


def test_rule_of_another_project_and_inactive_rule_do_not_run(client: Any, register: Any) -> None:
    o = Org(client, register)
    other = o.owner.project("p2")
    scoped = o.made("document.processed", [TAG], project_id=other)
    paused = o.made("document.processed", [TAG], active=False)
    document = o.process()
    assert not _runs_of(scoped["id"]) and not _runs_of(paused["id"])
    assert "revisar" not in (o.document(document).tags or [])


def test_document_failed_event(client: Any, register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    o = Org(client, register)
    failed = o.made("document.failed", [{"type": "add_tag", "tag": "fallido"}])
    processed = o.made("document.processed", [TAG])

    def broken(*_: Any, **__: Any) -> Any:
        raise ProcessingError("DOCUMENT_INVALID")

    monkeypatch.setattr(worker, "_compute", broken)
    document = o.process(filename="roto.pdf")
    assert "fallido" in o.document(document).tags
    assert [r.status for r in _runs_of(failed["id"])] == ["ok"] and not _runs_of(processed["id"])


def test_low_confidence_condition_and_request_approval_action(client: Any, register: Any) -> None:
    o = Org(client, register)
    workflow = o.workflow()
    rule = o.made(
        "document.processed", [{"type": "request_approval", "workflow_id": workflow}],
        [{"type": "low_confidence", "min_fields": 1}],
    )
    strict = o.made("document.processed", [TAG], [{"type": "low_confidence", "threshold": 0.1}])
    document = o.process()
    [run] = _runs_of(rule["id"])
    assert run.status == "ok" and run.detail == "request_approval:APPROVAL_REQUESTED"
    assert _runs_of(strict["id"])[0].detail == "conditions: low_confidence:CONFIDENCE_OK"
    with SessionLocal() as db:
        [request] = db.scalars(select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document)))
        assert request.status == "pending" and str(request.workflow_id) == workflow
        assert request.created_by is None and request.extraction_run_id is not None
    # A second request for the same document is not opened while one is pending.
    automations.emit(automations.DOCUMENT_PROCESSED, uuid.UUID(o.org), uuid.UUID(document), "otra-ocurrencia")
    runs = _runs_of(rule["id"])
    assert sorted(r.detail or "" for r in runs) == ["request_approval:ALREADY_PENDING",
                                                    "request_approval:APPROVAL_REQUESTED"]


def test_request_approval_replaces_a_request_left_behind_by_a_reprocess(client: Any, register: Any) -> None:
    """QA #257 (mejora 134): reprocessing the same content left the old request pending and the rule answered
    ALREADY_PENDING. Now the rule cancels the stale request (audited with the rule) and opens one on the new run."""
    o = Org(client, register)
    o.workflow()
    rule = o.made("document.processed", [{"type": "request_approval"}])
    document = o.process()
    with SessionLocal() as db:
        [old] = db.scalars(select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document)))
    reprocess = o.client.post(
        f"/api/v1/documents/{document}/process?organization_id={o.org}", headers=o.owner.headers
    )
    assert reprocess.status_code == 202, reprocess.text
    worker.process_document.run(reprocess.json()["job_id"])  # type: ignore[attr-defined]
    assert sorted(r.detail or "" for r in _runs_of(rule["id"])) == [
        "request_approval:APPROVAL_REQUESTED", "request_approval:APPROVAL_REQUESTED"]
    with SessionLocal() as db:
        rows = db.scalars(select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document))).all()
        by_status = {r.status: r for r in rows}
        assert set(by_status) == {"cancelled", "pending"} and by_status["cancelled"].id == old.id
        latest = db.scalar(
            select(ExtractionRun.id).where(ExtractionRun.document_id == uuid.UUID(document))
            .order_by(ExtractionRun.created_at.desc())
        )
        assert by_status["pending"].extraction_run_id == latest
        [audit] = db.scalars(select(AuditLog).where(AuditLog.action == "approval_request.cancelled_as_stale"))
        assert audit.actor_id is None and audit.metadata_["automation_rule_id"] == rule["id"]


def test_request_approval_on_another_flow_is_audited(client: Any, register: Any) -> None:
    """Seguridad y QA #257 (mejora 137): a rule that names a flow other than the one that applies to the
    document (both apply) is audited as approval_request.workflow_override, with the rule; the flow that
    applies is not audited."""
    o = Org(client, register)
    general = o.workflow()
    project_flow = o.client.post(
        f"/api/v1/approvals/workflows?organization_id={o.org}",
        json={"name": "Proyecto", "applies_to": "any", "project_id": o.project,
              "steps": [{"name": "Revisión", "min_role": "member", "required_approvals": 1}]},
        headers=o.owner.headers,
    )
    assert project_flow.status_code == 201, project_flow.text
    named = o.made("document.processed", [{"type": "request_approval", "workflow_id": general}])
    first = o.process()
    with SessionLocal() as db:
        [request] = db.scalars(select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(first)))
        assert str(request.workflow_id) == general
        [audit] = db.scalars(select(AuditLog).where(AuditLog.action == "approval_request.workflow_override"))
        assert audit.target_id == str(request.id) and audit.actor_id is None
        assert audit.metadata_["automation_rule_id"] == named["id"]
        assert audit.metadata_["expected_workflow_id"] == str(project_flow.json()["id"])
        assert audit.metadata_["event"] == "document.processed" and audit.metadata_["document_id"] == first
        # That row is the record of the request the rule opened: no second automation.request_approval row.
        assert not db.scalars(select(AuditLog).where(AuditLog.action == "automation.request_approval",
                                                     AuditLog.target_id == str(request.id))).all()
    o.client.patch(f"/api/v1/automations/rules/{named['id']}?organization_id={o.org}", json={"active": False},
                   headers=o.owner.headers)
    o.made("document.processed", [{"type": "request_approval"}])
    o.process(filename="otra-factura-sintetica.pdf")
    with SessionLocal() as db:
        assert len(db.scalars(select(AuditLog).where(
            AuditLog.action == "approval_request.workflow_override")).all()) == 1


def test_extraction_corrected_with_date_condition(client: Any, register: Any) -> None:
    o = Org(client, register)
    rule = o.made(
        "extraction.corrected", [{"type": "add_tag", "tag": "corregido"}],
        [{"type": "field", "field": "customer_name", "op": "gte", "date": "2026-01-01"}],
    )
    document = o.process()
    # A confirmation (same value) is no correction: nothing runs.
    assert o.correct(document, "invoice_number", "TEST-001").status_code == 200
    assert not _runs_of(rule["id"])
    assert o.correct(document, "customer_name", "2026-05-10").status_code == 200
    assert "corregido" in o.document(document).tags
    assert o.correct(document, "customer_name", "2025-01-01").status_code == 200
    statuses = sorted(r.status for r in _runs_of(rule["id"]))
    assert statuses == ["ok", "skipped"]


def test_classification_changed_from_metadata_and_from_review(client: Any, register: Any) -> None:
    o = Org(client, register)
    rule = o.made("classification.changed", [{"type": "add_tag", "tag": "contrato"}],
                  [{"type": "category", "equals": "contract"}])
    document = o.process()
    response = o.set_category(document, "contract")
    assert response.status_code == 200 and "contrato" in response.json()["tags"]
    assert len(_runs_of(rule["id"])) == 1
    # Same category again: no change, no event.
    o.set_category(document, "contract")
    assert len(_runs_of(rule["id"])) == 1
    review = client.post(
        f"/api/v1/classification/review/{document}?organization_id={o.org}",
        json={"category": "invoice"}, headers=o.owner.headers,
    )
    assert review.status_code == 200, review.text
    assert [r.status for r in sorted(_runs_of(rule["id"]), key=lambda r: r.created_at)] == ["ok", "skipped"]


def test_approval_completed_with_outcome_condition(client: Any, register: Any) -> None:
    o = Org(client, register)
    o.workflow()
    approved = o.made("approval.completed", [{"type": "add_tag", "tag": "aprobado"}],
                      [{"type": "approval_outcome", "equals": "approved"}])
    rejected = o.made("approval.completed", [{"type": "add_tag", "tag": "rechazado"}],
                      [{"type": "approval_outcome", "equals": "rejected"}])
    document = o.process()
    data = o.field(document, "total_amount")
    assert o.correct(document, "total_amount", data["value"]).status_code == 200  # confirm the flagged field
    approver = o.person("aprobador", Role.member)
    client.put(f"/api/v1/projects/{o.project}/members?organization_id={o.org}",
               json={"user_id": approver.user, "access": "write"}, headers=o.owner.headers)
    opened = client.post(f"/api/v1/approvals/requests?organization_id={o.org}",
                         json={"document_id": document}, headers=o.owner.headers)
    assert opened.status_code == 201, opened.text
    decided = client.post(
        f"/api/v1/approvals/requests/{opened.json()['id']}/decide?organization_id={o.org}",
        json={"step": 0, "decision": "approve"}, headers=approver.headers,
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    tags = o.document(document).tags
    assert "aprobado" in tags and "rechazado" not in tags
    assert [r.status for r in _runs_of(approved["id"])] == ["ok"]
    assert _runs_of(rejected["id"])[0].detail == "conditions: approval_outcome:OUTCOME_DIFFERENT"


# ------------------------------------------------------------------------------------------- actions


def test_set_category_keeps_a_manual_category(client: Any, register: Any) -> None:
    o = Org(client, register)
    first = o.process()
    assert o.set_category(first, "manual-elegida").status_code == 200
    rule = o.made("document.processed", [{"type": "set_category", "category": "contract"}])
    second = o.process()
    assert o.document(second).category == "contract"
    assert o.document(second).category_source == "org_rule"
    assert not o.document(second).category_needs_review
    with SessionLocal() as db:
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == uuid.UUID(first)))
        assert job is not None
    automations.emit(automations.DOCUMENT_PROCESSED, uuid.UUID(o.org), uuid.UUID(first), "manual")
    assert o.document(first).category == "manual-elegida"
    details = {r.document_id: r.detail for r in _runs_of(rule["id"])}
    assert details[uuid.UUID(first)] == "set_category:MANUAL_CATEGORY_KEPT"


def test_no_loops_an_automation_change_triggers_no_rule(client: Any, register: Any) -> None:
    o = Org(client, register)
    setter = o.made("document.processed", [{"type": "set_category", "category": "contract"}])
    listener = o.made("classification.changed", [{"type": "set_category", "category": "invoice"}],
                      [{"type": "category", "equals": "contract"}])
    document = o.process()
    assert o.document(document).category == "contract"
    assert [r.status for r in _runs_of(setter["id"])] == ["ok"]
    assert not _runs_of(listener["id"])  # the change came from an automation (depth 1)
    caused = automations.Event(automations.CLASSIFICATION_CHANGED, uuid.UUID(o.org), uuid.UUID(document), "x",
                               depth=automations.MAX_DEPTH, origin="automation:test")
    assert automations.fire(caused) == 0


def test_dedupe_same_occurrence_runs_once(client: Any, register: Any) -> None:
    o = Org(client, register)
    rule = o.made("document.processed", [TAG])
    upload = o.upload()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    org, document = uuid.UUID(o.org), uuid.UUID(upload["document_id"])
    assert automations.emit(automations.DOCUMENT_PROCESSED, org, document, uuid.UUID(upload["job_id"])) == 0
    assert len(_runs_of(rule["id"])) == 1
    assert automations.emit(automations.DOCUMENT_PROCESSED, org, document, "reprocesado") == 1
    assert len(_runs_of(rule["id"])) == 2
    assert automations.emit("document.unknown", org, document, "x") == 0


def test_send_webhook_goes_only_to_the_registered_webhook(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    o = Org(client, register)
    target = o.webhook("https://example.com/automatizaciones")
    bystander = o.webhook("https://example.com/otro", ["document.completed"])
    rule = o.made("document.processed", [{"type": "send_webhook", "webhook_id": target}])
    document = o.process()
    [(org, webhook_id, event, payload)] = worker.queued_automation_webhooks  # type: ignore[attr-defined]
    assert (org, webhook_id, event) == (o.org, target, "automation.document.processed")
    assert payload["document_id"] == document and payload["automation_rule_id"] == rule["id"]
    assert payload["origin"] == "automation" and "filename" not in payload
    assert _runs_of(rule["id"])[0].detail == "send_webhook:WEBHOOK_QUEUED"

    delivered: list[tuple[str, str]] = []

    def fake_deliver(webhook_id: Any, url: str, event: str, body: dict[str, Any]) -> tuple[bool, int, None]:
        delivered.append((str(webhook_id), url))
        return True, 200, None

    monkeypatch.setattr(worker, "deliver_webhook_request", fake_deliver)
    sent = worker.dispatch_automation_webhook.run(org, webhook_id, event, payload)  # type: ignore[attr-defined]
    assert sent == 1 and delivered == [(target, "https://example.com/automatizaciones")]
    assert bystander not in {w for w, _ in delivered}
    with SessionLocal() as db:
        [log] = db.scalars(select(WebhookDelivery).where(WebhookDelivery.webhook_id == uuid.UUID(target)))
        assert log.event == "automation.document.processed" and log.success
    # Another organization's id, or a malformed one, delivers nothing.
    assert worker.dispatch_automation_webhook.run(str(uuid.uuid4()), target, event, payload) == 0  # type: ignore[attr-defined]
    assert worker.dispatch_automation_webhook.run(org, "no-es-uuid", event, payload) == 0  # type: ignore[attr-defined]


def test_send_webhook_to_an_inactive_or_deleted_webhook(client: Any, register: Any) -> None:
    o = Org(client, register)
    hook = o.webhook()
    rule = o.made("document.processed", [{"type": "send_webhook", "webhook_id": hook}, TAG])
    with SessionLocal.begin() as db:
        item = db.get(Webhook, uuid.UUID(hook))
        assert item is not None
        item.active = False
    o.process()
    assert _runs_of(rule["id"])[0].detail == "send_webhook:WEBHOOK_INACTIVE; add_tag:TAGGED"
    assert worker.queued_automation_webhooks == []  # type: ignore[attr-defined]


def test_rules_never_hold_a_url_and_only_name_own_webhooks(client: Any, register: Any) -> None:
    o = Org(client, register)
    other = Org(client, register, "ajena")
    foreign = other.webhook()
    with_url = o.rule("document.processed", [{"type": "send_webhook", "webhook_id": foreign,
                                              "url": "https://evil.example.com"}])
    assert with_url.status_code == 422 and with_url.json()["detail"]["code"] == "AUTOMATION_RULE_INVALID"
    response = o.rule("document.processed", [{"type": "send_webhook", "webhook_id": foreign}])
    assert response.status_code == 422 and response.json()["detail"]["code"] == "AUTOMATION_REFERENCE_INVALID"
    missing = o.rule("document.processed", [{"type": "request_approval", "workflow_id": str(uuid.uuid4())}])
    assert missing.status_code == 422 and missing.json()["detail"]["code"] == "AUTOMATION_REFERENCE_INVALID"


def test_failing_action_never_breaks_processing(client: Any, register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    o = Org(client, register)
    rule = o.made("document.processed", [{"type": "request_approval"}, TAG])
    document = o.process()
    [run] = _runs_of(rule["id"])
    assert run.status == "failed" and run.detail == "request_approval:NO_APPROVAL_WORKFLOW; add_tag:TAGGED"
    assert "revisar" in o.document(document).tags  # the other action still ran

    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("falla sintética de automatización")

    monkeypatch.setattr(automations, "_add_tag", boom)
    monkeypatch.setitem(automations._HANDLERS, "add_tag", boom)
    second = o.process()
    with SessionLocal() as db:
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == uuid.UUID(second)))
        assert job is not None and job.status == JobStatus.completed
    details = sorted(r.detail or "" for r in _runs_of(rule["id"]))
    assert "request_approval:NO_APPROVAL_WORKFLOW; add_tag:ACTION_ERROR" in details

    monkeypatch.setattr(automations, "run_rules", boom)
    third = o.process()
    with SessionLocal() as db:
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == uuid.UUID(third)))
        assert job is not None and job.status == JobStatus.completed
    # A correction still answers 200 when automations fail.
    assert o.correct(third, "customer_name", "Otra Persona Sintética").status_code == 200


def test_tag_limit_skips(client: Any, register: Any) -> None:
    o = Org(client, register)
    document = o.process()
    with SessionLocal.begin() as db:
        doc = db.get(Document, uuid.UUID(document))
        assert doc is not None
        doc.tags = [f"t{i}" for i in range(automations.MAX_TAGS)]
    rule = o.made("extraction.corrected", [TAG])
    o.correct(document, "customer_name", "Persona Sintética")
    [run] = _runs_of(rule["id"])
    assert run.status == "skipped" and run.detail == "add_tag:TAG_LIMIT"


# ---------------------------------------------------------------------------------------------- rules


@pytest.mark.parametrize(
    ("event", "conditions", "actions"),
    [
        ("document.unknown", [], [TAG]),
        ("document.processed", [], []),
        ("document.processed", [], [TAG] * (automations.MAX_ACTIONS + 1)),
        ("document.processed", [{"type": "regex", "pattern": ".*"}], [TAG]),
        ("document.processed", [{"type": "field", "field": "total", "op": "gt", "text": "x"}], [TAG]),
        ("document.processed", [{"type": "field", "field": "total", "op": "eq", "number": 1, "text": "1"}], [TAG]),
        ("document.processed", [{"type": "field", "field": "total", "op": "eq"}], [TAG]),
        ("document.processed", [{"type": "field", "field": "to<tal", "op": "eq", "number": 1}], [TAG]),
        ("document.processed", [{"type": "approval_outcome", "equals": "approved"}], [TAG]),
        ("document.processed", [{"type": "category", "equals": "Mal Categoría!"}], [TAG]),
        ("document.processed", [], [{"type": "add_tag", "tag": "<script>"}]),
        ("document.processed", [], [{"type": "run_code", "code": "x"}]),
        ("document.processed", [], [{"type": "set_category", "category": "a b"}]),
        ("document.processed", [], [{"type": "send_webhook", "url": "https://example.com"}]),
        ("document.processed", [{"type": "low_confidence", "threshold": 2}], [TAG]),
        ("document.processed", [{"type": "category", "equals": "x"}] * 11, [TAG]),
    ],
)
def test_invalid_rules_are_refused(
    client: Any, register: Any, event: str, conditions: list[Any], actions: list[Any]
) -> None:
    o = Org(client, register)
    response = o.rule(event, actions, conditions)
    assert response.status_code == 422, response.text


def test_validate_rule_unit_errors_and_references() -> None:
    with pytest.raises(automations.InvalidRule) as exc:
        automations.validate_rule("document.processed", "no-list", [TAG])
    assert exc.value.errors[0]["loc"] == ["conditions"]
    with pytest.raises(automations.InvalidRule):
        automations.validate_rule("document.processed", [], [TAG] * 11)
    wf, hook, project = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    conds, acts = automations.validate_rule(
        "approval.completed",
        [{"type": "project", "project_id": str(project)}, {"type": "approval_outcome", "equals": "rejected"},
         {"type": "field", "field": " Total  Amount ", "op": "lt", "date": "2026-02-01"}],
        [{"type": "request_approval", "workflow_id": str(wf)}, {"type": "send_webhook", "webhook_id": str(hook)},
         {"type": "add_tag", "tag": "  Urgente  "}],
    )
    assert conds[2] == {"type": "field", "field": "total amount", "op": "lt", "date": "2026-02-01"}
    assert acts[2] == {"type": "add_tag", "tag": "urgente"}
    refs = automations.references(conds, acts)
    assert refs.projects == {project} and refs.workflows == {wf} and refs.webhooks == {hook}
    assert automations.summarize([]) == ("skipped", "")
    for op, value, wanted in (("eq", 1, 1), ("ne", 1, 2), ("gt", 2, 1), ("gte", 1, 1), ("lt", 1, 2), ("lte", 2, 2)):
        assert automations._compare(value, op, wanted)


def test_crud_audit_and_admin_only(client: Any, register: Any) -> None:
    o = Org(client, register)
    member = o.person("miembro", Role.member)
    refused = o.rule("document.processed", [TAG], acct=member)
    assert refused.status_code == 403
    rule = o.made("document.processed", [TAG])
    base = f"/api/v1/automations/rules/{rule['id']}?organization_id={o.org}"
    listed = client.get(f"/api/v1/automations/rules?organization_id={o.org}", headers=member.headers)
    assert listed.status_code == 200 and [r["id"] for r in listed.json()["items"]] == [rule["id"]]
    assert listed.json()["limits"]["active_rules"] == 20
    assert client.get(base, headers=member.headers).status_code == 200
    assert client.patch(base, json={"active": False}, headers=member.headers).status_code == 403
    assert client.delete(base, headers=member.headers).status_code == 403
    test_url = f"/api/v1/automations/rules/{rule['id']}/test?organization_id={o.org}"
    assert client.post(test_url, json={"document_id": str(uuid.uuid4())}, headers=member.headers).status_code == 403

    patched = client.patch(base, json={"name": "  Nombre   nuevo ", "event": "extraction.corrected",
                                       "conditions": [{"type": "category", "equals": "invoice"}]},
                           headers=o.owner.headers)
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Nombre nuevo" and patched.json()["event"] == "extraction.corrected"
    assert patched.json()["actions"] == [TAG]
    bad = client.patch(base, json={"actions": [{"type": "add_tag"}]}, headers=o.owner.headers)
    assert bad.status_code == 422
    scoped = client.patch(base, json={"project_id": o.project}, headers=o.owner.headers)
    assert scoped.json()["project_id"] == o.project
    cleared = client.patch(base, json={"clear_project": True}, headers=o.owner.headers)
    assert cleared.json()["project_id"] is None
    assert client.patch(base, json={"project_id": str(uuid.uuid4())}, headers=o.owner.headers).status_code == 404
    assert client.delete(base, headers=o.owner.headers).status_code == 204
    assert client.get(base, headers=o.owner.headers).status_code == 404
    assert client.get(f"/api/v1/automations/rules/no-uuid?organization_id={o.org}",
                      headers=o.owner.headers).status_code == 404
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.target_id == rule["id"])).all())
    assert {"automation_rule.create", "automation_rule.update", "automation_rule.delete"} <= actions


def test_member_sees_only_rules_and_runs_of_projects_they_can_read(client: Any, register: Any) -> None:
    o = Org(client, register)
    secret = o.owner.project("secreto")
    hidden = o.made("document.processed", [TAG], project_id=secret)
    o.made("document.processed", [{"type": "add_tag", "tag": "general"}])
    o.process(secret)
    member = o.person("lector", Role.member)
    listed = client.get(f"/api/v1/automations/rules?organization_id={o.org}", headers=member.headers).json()
    assert hidden["id"] not in [r["id"] for r in listed["items"]]
    assert client.get(f"/api/v1/automations/rules/{hidden['id']}?organization_id={o.org}",
                      headers=member.headers).status_code == 404
    assert o.runs(member)["total"] == 0
    assert o.runs()["total"] == 2


def test_active_and_total_caps(client: Any, register: Any) -> None:
    o = Org(client, register)
    for _ in range(automations.MAX_ACTIVE_RULES):
        o.made("document.processed", [TAG])
    over = o.rule("document.processed", [TAG])
    assert over.status_code == 409 and over.json()["detail"] == "AUTOMATION_ACTIVE_LIMIT"
    paused = o.made("document.processed", [TAG], active=False)
    activate = client.patch(f"/api/v1/automations/rules/{paused['id']}?organization_id={o.org}",
                            json={"active": True}, headers=o.owner.headers)
    assert activate.status_code == 409
    with SessionLocal.begin() as db:
        for _ in range(automations.MAX_RULES_PER_ORG - automations.MAX_ACTIVE_RULES - 1):
            db.add(AutomationRule(organization_id=uuid.UUID(o.org), name="relleno sintético",
                                  event="document.processed", conditions=[], actions=[TAG], active=False))
    full = o.rule("document.processed", [TAG], active=False)
    assert full.status_code == 409 and full.json()["detail"] == "AUTOMATION_RULE_LIMIT"


def test_dry_run_saves_nothing(client: Any, register: Any) -> None:
    o = Org(client, register)
    document = o.process()
    rule = o.made("document.processed", [TAG], [{"type": "field", "field": "total_amount", "op": "eq",
                                                 "number": 15000}])
    url = f"/api/v1/automations/rules/{rule['id']}/test?organization_id={o.org}"
    result = client.post(url, json={"document_id": document}, headers=o.owner.headers)
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["would_run"] and body["in_scope"] and body["actions"] == [TAG]
    assert body["conditions"] == [{"index": 0, "type": "field", "matched": True, "reason": "FIELD_MATCH"}]
    assert "revisar" not in (o.document(document).tags or []) and not _runs_of(rule["id"])
    approval = o.made("approval.completed", [TAG], [{"type": "approval_outcome", "equals": "approved"}])
    url = f"/api/v1/automations/rules/{approval['id']}/test?organization_id={o.org}"
    unknown = client.post(url, json={"document_id": document}, headers=o.owner.headers).json()
    assert not unknown["would_run"] and unknown["conditions"][0]["reason"] == "OUTCOME_UNKNOWN"
    given = client.post(url, json={"document_id": document, "approval_outcome": "approved"},
                        headers=o.owner.headers).json()
    assert given["would_run"]
    assert client.post(url, json={"document_id": str(uuid.uuid4())}, headers=o.owner.headers).status_code == 404


def test_runs_pagination_and_filters(client: Any, register: Any) -> None:
    o = Org(client, register)
    rule = o.made("document.processed", [TAG])
    o.made("document.processed", [TAG], [{"type": "category", "equals": "contract"}])
    o.process()
    o.process()
    first = o.runs(query="&limit=1")
    assert first["total"] == 4 and len(first["items"]) == 1 and first["next_offset"] == 1
    assert o.runs(query=f"&rule_id={rule['id']}")["total"] == 2
    assert o.runs(query="&status=skipped")["total"] == 2
    assert o.runs(query="&status=failed")["total"] == 0
    bad = client.get(f"/api/v1/automations/runs?organization_id={o.org}&rule_id=x", headers=o.owner.headers)
    assert bad.status_code == 404


def test_purge_removes_the_run_history(client: Any, register: Any) -> None:
    o = Org(client, register)
    rule = o.made("document.processed", [TAG])
    document = o.process()
    assert _runs_of(rule["id"])
    with SessionLocal.begin() as db:
        doc = db.get(Document, uuid.UUID(document))
        assert doc is not None
        retention.hard_delete_document(db, doc)
    assert not _runs_of(rule["id"])


# ------------------------------------------------------------------------------------------ isolation


def test_two_organizations_never_see_each_other(client: Any, register: Any) -> None:
    a = Org(client, register, "org-a")
    b = Org(client, register, "org-b")
    rule = a.made("document.processed", [TAG])
    document = a.process()
    b_rule = b.made("document.processed", [{"type": "add_tag", "tag": "de-b"}])
    b.process()
    rule_url = f"/api/v1/automations/rules/{rule['id']}"
    # With its own organization id, B gets 404 for A's rule; with A's, 403 before any lookup.
    for method, suffix, body in (("GET", "", None), ("PATCH", "", {"active": False}), ("DELETE", "", None),
                                 ("POST", "/test", {"document_id": document})):
        own = client.request(method, f"{rule_url}{suffix}?organization_id={b.org}", json=body, headers=b.owner.headers)
        assert own.status_code == 404, (method, own.text)
        foreign = client.request(method, f"{rule_url}{suffix}?organization_id={a.org}", json=body,
                                 headers=b.owner.headers)
        assert foreign.status_code == 403, (method, foreign.text)
    # B's own rule tested against A's document: 404.
    tested = client.post(f"/api/v1/automations/rules/{b_rule['id']}/test?organization_id={b.org}",
                         json={"document_id": document}, headers=b.owner.headers)
    assert tested.status_code == 404
    # B can name neither A's project nor A's webhook.
    assert b.rule("document.processed", [TAG], project_id=a.project).status_code == 404
    assert b.rule("document.processed", [TAG], [{"type": "project", "project_id": a.project}]).status_code == 404
    hook = a.webhook()
    assert b.rule("document.processed", [{"type": "send_webhook", "webhook_id": hook}]).status_code == 422
    # Lists and runs stay within each organization.
    listed = client.get(f"/api/v1/automations/rules?organization_id={b.org}", headers=b.owner.headers).json()
    assert [r["id"] for r in listed["items"]] == [b_rule["id"]]
    assert {r["rule_id"] for r in b.runs()["items"]} == {b_rule["id"]}
    assert b.runs(query=f"&rule_id={rule['id']}")["total"] == 0
    assert client.get(f"/api/v1/automations/runs?organization_id={a.org}", headers=b.owner.headers).status_code == 403
    # An event naming A's document under B's organization runs nothing.
    assert automations.emit(automations.DOCUMENT_PROCESSED, uuid.UUID(b.org), uuid.UUID(document), "cruzado") == 0
    assert "de-b" not in a.document(document).tags
    assert len(_runs_of(rule["id"])) == 1


# ------------------------------------------------------------------------------------------ migration


def test_alembic_0024_creates_and_drops_the_automation_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import settings

    db_url = f"sqlite:///{(tmp_path / 'mig0024.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        eng = create_engine(db_url)
        Base.metadata.create_all(eng)
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.stamp(cfg, "0024_automation_rules")
        command.downgrade(cfg, "0023_approval_workflows")
        tables = set(inspect(create_engine(db_url)).get_table_names())
        assert not tables & {"automation_rules", "automation_runs"}
        assert {"approval_workflows", "documents", "webhooks"} <= tables
        command.upgrade(cfg, "head")
        insp = inspect(create_engine(db_url))
        assert {"automation_rules", "automation_runs"} <= set(insp.get_table_names())
        for table in ("automation_rules", "automation_runs"):
            assert "organization_id" in {c["name"] for c in insp.get_columns(table)}, table
        assert {"event", "conditions", "actions", "active", "project_id", "created_by"} <= {
            c["name"] for c in insp.get_columns("automation_rules")
        }
        assert "uq_automation_run_dedupe" in {u["name"] for u in insp.get_unique_constraints("automation_runs")}
        assert "ix_automation_rules_org_event_active" in {i["name"] for i in insp.get_indexes("automation_rules")}
        command.upgrade(cfg, "head")  # already there: a no-op
    finally:
        monkeypatch.undo()
        settings.cache_clear()


def test_request_approval_needs_a_completed_extraction(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    o = Org(client, register)
    o.workflow()
    rule = o.made("document.failed", [{"type": "request_approval"}])

    def broken(*_: Any, **__: Any) -> Any:
        raise ProcessingError("DOCUMENT_INVALID")

    monkeypatch.setattr(worker, "_compute", broken)
    document = o.process(filename="roto.pdf")
    [run] = _runs_of(rule["id"])
    assert run.status == "skipped" and run.detail == "request_approval:NO_EXTRACTION"
    with SessionLocal() as db:
        assert not db.scalars(
            select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document))
        ).all()


def test_request_approval_skips_the_previous_contents_run_after_a_failed_version(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA #262: an "any" flow and a rule on document.failed that opens a request. The document processed
    once; its new version fails, so the newest completed run is the previous content's. The rule skips with
    EXTRACTION_OUTDATED and no request signs data the document no longer shows."""
    o = Org(client, register)
    o.workflow()
    document = o.process()
    rule = o.made("document.failed", [{"type": "request_approval"}])

    def broken(*_: Any, **__: Any) -> Any:
        raise ProcessingError("DOCUMENT_INVALID")

    monkeypatch.setattr(worker, "_compute", broken)
    version = o.client.post(
        f"/api/v1/documents/{document}/versions?organization_id={o.org}",
        files={"file": ("factura-nueva.pdf", make_pdf(1), "application/pdf")}, headers=o.owner.headers,
    )
    assert version.status_code == 202, version.text
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    [run] = _runs_of(rule["id"])
    assert run.status == "skipped" and run.detail == "request_approval:EXTRACTION_OUTDATED"
    with SessionLocal() as db:
        assert not db.scalars(
            select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document))
        ).all()


def test_set_category_never_moves_a_document_out_of_its_approval_flow(client: Any, register: Any) -> None:
    o = Org(client, register)
    o.workflow()
    opener = o.made("document.processed", [{"type": "request_approval"}])
    document = o.process()
    assert [r.detail for r in _runs_of(opener["id"])] == ["request_approval:APPROVAL_REQUESTED"]
    before = o.document(document).category
    setter = o.made("document.processed", [{"type": "set_category", "category": "contract"}])
    automations.emit(automations.DOCUMENT_PROCESSED, uuid.UUID(o.org), uuid.UUID(document), "otra-ocurrencia")
    [run] = _runs_of(setter["id"])
    assert run.status == "skipped" and run.detail == "set_category:APPROVAL_FLOW_KEPT"
    assert o.document(document).category == before


def test_request_approval_waits_for_a_category_when_a_category_flow_exists(client: Any, register: Any) -> None:
    o = Org(client, register)
    response = o.client.post(
        f"/api/v1/approvals/workflows?organization_id={o.org}",
        json={"name": "Facturas", "applies_to": "invoice",
              "steps": [{"name": "Revisión", "min_role": "member", "required_approvals": 1},
                        {"name": "Visto bueno", "min_role": "admin", "required_approvals": 1}]},
        headers=o.owner.headers,
    )
    assert response.status_code == 201, response.text
    o.workflow()  # a one-step "any" flow, which must not be picked while the category is unknown
    document = o.process()
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(document))
        assert row is not None
        row.category = None
        db.commit()
    rule = o.made("document.processed", [{"type": "request_approval"}])
    automations.emit(automations.DOCUMENT_PROCESSED, uuid.UUID(o.org), uuid.UUID(document), "sin-categoria")
    [run] = _runs_of(rule["id"])
    assert run.status == "skipped" and run.detail == "request_approval:APPROVAL_CATEGORY_REQUIRED"
    with SessionLocal() as db:
        assert not db.scalars(
            select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document))
        ).all()


# ------------------------------------------------- nota 146: a rule that skips keeps the pending request


def _requests_of(document: str) -> dict[str, list[ApprovalRequest]]:
    by_status: dict[str, list[ApprovalRequest]] = {}
    with SessionLocal() as db:
        for row in db.scalars(select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document))):
            by_status.setdefault(row.status, []).append(row)
    return by_status


def _stale_audits(org: str) -> list[AuditLog]:
    with SessionLocal() as db:
        return list(db.scalars(select(AuditLog).where(
            AuditLog.organization_id == uuid.UUID(org), AuditLog.action == "approval_request.cancelled_as_stale"
        )).all())


def _open_by_hand(o: Org, document: str) -> Any:
    return o.client.post(
        f"/api/v1/approvals/requests?organization_id={o.org}", json={"document_id": document},
        headers=o.owner.headers,
    )


def test_request_approval_that_skips_without_extraction_keeps_the_pending_request(
    client: Any, register: Any
) -> None:
    """Seguridad, nota 146: the rule cancelled the stale request before knowing it would open a new one. With
    no completed run left (here the only one is marked failed by hand), it ended NO_EXTRACTION and the
    document was left with no request at all. Now it skips and the pending request stays as it was."""
    o = Org(client, register)
    o.workflow()
    rule = o.made("document.processed", [{"type": "request_approval"}])
    document = o.process()
    [old] = _requests_of(document)["pending"]
    with SessionLocal.begin() as db:
        run = db.get(ExtractionRun, old.extraction_run_id)
        assert run is not None
        run.status = RunStatus.failed
    automations.emit(automations.DOCUMENT_PROCESSED, uuid.UUID(o.org), uuid.UUID(document), "otra-ocurrencia")
    assert sorted(r.detail or "" for r in _runs_of(rule["id"])) == [
        "request_approval:APPROVAL_REQUESTED", "request_approval:NO_EXTRACTION"]
    requests = _requests_of(document)
    assert set(requests) == {"pending"} and requests["pending"][0].id == old.id
    assert not _stale_audits(o.org)


def test_request_approval_that_skips_an_outdated_extraction_keeps_the_pending_request(
    client: Any, register: Any
) -> None:
    """Nota 146: a stale request (the document was reprocessed) and a newer version whose processing has not
    finished (recorded here by hand), so the newest completed run is superseded. The rule ends
    EXTRACTION_OUTDATED without cancelling the stale request; the same holds when a person opens one (409
    APPROVAL_CONTENT_CHANGED, nothing cancelled)."""
    o = Org(client, register)
    o.workflow()
    document = o.process()
    opened = _open_by_hand(o, document)
    assert opened.status_code == 201, opened.text
    reprocess = o.client.post(f"/api/v1/documents/{document}/process?organization_id={o.org}", headers=o.owner.headers)
    assert reprocess.status_code == 202, reprocess.text
    worker.process_document.run(reprocess.json()["job_id"])  # type: ignore[attr-defined]
    with SessionLocal.begin() as db:
        db.add(DocumentVersion(document_id=uuid.UUID(document), version=2, storage_key="sintetico/v2.pdf",
                               checksum="0" * 64))
    rule = o.made("document.failed", [{"type": "request_approval"}])
    automations.emit(automations.DOCUMENT_FAILED, uuid.UUID(o.org), uuid.UUID(document), "version-pendiente")
    [run] = _runs_of(rule["id"])
    assert run.status == "skipped" and run.detail == "request_approval:EXTRACTION_OUTDATED"
    refused = _open_by_hand(o, document)
    assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    requests = _requests_of(document)
    assert set(requests) == {"pending"} and str(requests["pending"][0].id) == opened.json()["id"]
    assert not _stale_audits(o.org)


# --------------------------------------------------------- nota 147: retention of automation_runs


def _age_runs(rule_id: str, days: int) -> None:
    with SessionLocal.begin() as db:
        for run in db.scalars(select(AutomationRun).where(AutomationRun.rule_id == uuid.UUID(rule_id))):
            run.created_at = utcnow() - timedelta(days=days)


def test_purge_runs_removes_old_runs_of_one_organization_only(client: Any, register: Any) -> None:
    """QA, nota 147: automation_runs only went with its document. The purge deletes the runs older than the
    cutoff of the organization it is given; recent runs, another organization's and those of a document
    whose processing job has not finished (the dedupe may still need them) stay."""
    a = Org(client, register, "retencion-a")
    b = Org(client, register, "retencion-b")
    old_rule = a.made("document.processed", [TAG])
    old_document = a.process()
    recent_rule = a.made("document.failed", [TAG])
    automations.emit(automations.DOCUMENT_FAILED, uuid.UUID(a.org), uuid.UUID(old_document), "reciente")
    pending_upload = a.upload()  # its job is still queued: it can still raise document.processed
    automations.emit(automations.DOCUMENT_FAILED, uuid.UUID(a.org), uuid.UUID(pending_upload["document_id"]), "x")
    other_rule = b.made("document.processed", [TAG])
    b.process()
    _age_runs(old_rule["id"], 120)
    _age_runs(other_rule["id"], 120)
    with SessionLocal.begin() as db:
        for run in db.scalars(select(AutomationRun).where(
            AutomationRun.document_id == uuid.UUID(pending_upload["document_id"])
        )):
            run.created_at = utcnow() - timedelta(days=120)
    cutoff = utcnow() - timedelta(days=90)
    with SessionLocal.begin() as db:
        assert automations.purge_runs(db, uuid.UUID(a.org), cutoff, batch=1) == 1
    assert not _runs_of(old_rule["id"])
    assert len(_runs_of(recent_rule["id"])) == 2  # one recent, one old but its document's job is queued
    assert len(_runs_of(other_rule["id"])) == 1  # another organization: untouched
    with SessionLocal.begin() as db:
        assert automations.purge_runs(db, uuid.UUID(a.org), cutoff) == 0


def test_retention_job_purges_automation_runs_of_every_organization(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import settings

    a = Org(client, register, "retencion-c")
    b = Org(client, register, "retencion-d")
    rule_a = a.made("document.processed", [TAG])
    rule_b = b.made("document.processed", [TAG])
    a.process()
    b.process()
    _age_runs(rule_a["id"], 40)
    _age_runs(rule_b["id"], 10)
    monkeypatch.setenv("AUTOMATION_RUN_RETENTION_DAYS", "30")
    settings.cache_clear()
    try:
        summary = retention.purge_expired()
    finally:
        monkeypatch.undo()
        settings.cache_clear()
    assert summary["automation_runs"] >= 1
    assert not _runs_of(rule_a["id"]) and len(_runs_of(rule_b["id"])) == 1


def test_automation_run_retention_has_a_floor() -> None:
    from pydantic import ValidationError

    from app.core import Settings

    with pytest.raises(ValidationError):
        Settings(automation_run_retention_days=6)
    assert Settings(automation_run_retention_days=7).automation_run_retention_days == 7


# ------------------------------------------------------------------------------------- audit (mejora 152)


def _automation_audits(org: str, rule_id: str | None = None) -> list[AuditLog]:
    with SessionLocal() as db:
        rows = db.scalars(
            select(AuditLog)
            .where(AuditLog.organization_id == uuid.UUID(org), AuditLog.action.like("automation.%"))
            .order_by(AuditLog.created_at)
        ).all()
    return [r for r in rows if rule_id is None or r.metadata_.get("automation_rule_id") == rule_id]


def test_every_action_that_changes_something_is_audited_with_its_rule(client: Any, register: Any) -> None:
    """Seguridad, mejora 152: automation_runs is purged after 90 days and was the only trace of which rule
    changed a document. Each action that changes something leaves an audit row with the rule; an action that
    changes nothing (already tagged, same category, already pending) leaves none."""
    o = Org(client, register)
    o.workflow()
    hook = o.webhook()
    rule = o.made("document.processed", [
        TAG, {"type": "set_category", "category": "contract"}, {"type": "request_approval"},
        {"type": "send_webhook", "webhook_id": hook},
    ])
    document = o.process()
    [run] = _runs_of(rule["id"])
    assert run.detail == ("add_tag:TAGGED; set_category:CATEGORY_SET; request_approval:APPROVAL_REQUESTED; "
                          "send_webhook:WEBHOOK_QUEUED")
    rows = {r.action: r for r in _automation_audits(o.org)}
    assert set(rows) == {"automation.add_tag", "automation.set_category", "automation.request_approval",
                         "automation.send_webhook"}
    for row in rows.values():
        assert row.organization_id == uuid.UUID(o.org) and row.actor_id is None
        assert row.metadata_["automation_rule_id"] == rule["id"]
        assert row.metadata_["automation_rule_name"] == "Regla sintética"
        assert row.metadata_["document_id"] == document and row.metadata_["event"] == "document.processed"
    tag = rows["automation.add_tag"]
    assert (tag.target_type, tag.target_id, tag.metadata_["tag"]) == ("document", document, "revisar")
    category = rows["automation.set_category"]
    assert category.metadata_["previous_category"] == "invoice" and category.metadata_["category"] == "contract"
    assert category.metadata_["previous_category_source"] != "org_rule"
    assert category.metadata_["category_source"] == "org_rule"
    with SessionLocal() as db:
        [request] = db.scalars(select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(document)))
    approval = rows["automation.request_approval"]
    assert (approval.target_type, approval.target_id) == ("approval_request", str(request.id))
    assert approval.metadata_["extraction_run_id"] == str(request.extraction_run_id)
    assert approval.metadata_["workflow_id"] == str(request.workflow_id)
    sent = rows["automation.send_webhook"]
    assert (sent.target_type, sent.target_id) == ("webhook", hook)
    assert sent.metadata_["webhook_event"] == "automation.document.processed"
    # The same rule again: only the webhook is sent again; nothing else changes, so nothing else is audited.
    automations.emit(automations.DOCUMENT_PROCESSED, uuid.UUID(o.org), uuid.UUID(document), "otra-ocurrencia")
    assert min(r.detail or "" for r in _runs_of(rule["id"])) == (
        "add_tag:ALREADY_TAGGED; set_category:UNCHANGED; request_approval:ALREADY_PENDING; "
        "send_webhook:WEBHOOK_QUEUED")
    assert sorted(r.action for r in _automation_audits(o.org)) == [
        "automation.add_tag", "automation.request_approval", "automation.send_webhook",
        "automation.send_webhook", "automation.set_category"]


def test_skipped_or_rolled_back_actions_leave_no_audit_row(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rule whose conditions do not hold, an action that ends skipped and an action that fails after
    changing the document (its savepoint is rolled back) leave no audit row: the row and the change go
    together."""
    o = Org(client, register)
    unmet = o.made("document.processed", [TAG], [{"type": "category", "equals": "contract"}])
    failing = o.made("document.processed", [{"type": "request_approval"}])  # no flow: failed
    document = o.process()
    assert _runs_of(unmet["id"])[0].status == "skipped"
    assert _runs_of(failing["id"])[0].detail == "request_approval:NO_APPROVAL_WORKFLOW"
    assert not _automation_audits(o.org)

    with SessionLocal.begin() as db:
        doc = db.get(Document, uuid.UUID(document))
        assert doc is not None
        doc.tags = [f"t{i}" for i in range(automations.MAX_TAGS)]
    full = o.made("extraction.corrected", [TAG])
    o.correct(document, "customer_name", "Persona Sintética")
    assert _runs_of(full["id"])[0].detail == "add_tag:TAG_LIMIT"
    assert not _automation_audits(o.org)

    def tag_then_fail(db: Any, action: dict[str, Any], document: Document, ctx: Any) -> Any:
        automations._add_tag(db, action, document, ctx)  # changes the document and writes its row
        raise RuntimeError("falla sintética después de etiquetar")

    monkeypatch.setitem(automations._HANDLERS, "add_tag", tag_then_fail)
    o.client.patch(f"/api/v1/automations/rules/{unmet['id']}?organization_id={o.org}", json={"active": False},
                   headers=o.owner.headers)
    broken = o.made("document.processed", [{"type": "add_tag", "tag": "nunca"}])
    second = o.process(filename="otra-factura-sintetica.pdf")
    assert _runs_of(broken["id"])[0].detail == "add_tag:ACTION_ERROR"
    assert "nunca" not in (o.document(second).tags or [])
    assert not _automation_audits(o.org)


def test_automation_audit_rows_stay_in_their_organization(client: Any, register: Any) -> None:
    a = Org(client, register, "auditoria-a")
    b = Org(client, register, "auditoria-b")
    rule_a = a.made("document.processed", [TAG])
    rule_b = b.made("document.processed", [{"type": "add_tag", "tag": "de-b"}])
    document_a = a.process()
    document_b = b.process()
    [row_a] = _automation_audits(a.org)
    [row_b] = _automation_audits(b.org)
    assert row_a.metadata_["automation_rule_id"] == rule_a["id"] and row_a.target_id == document_a
    assert row_b.metadata_["automation_rule_id"] == rule_b["id"] and row_b.target_id == document_b
    # B's audit log (admin endpoint) lists its own row and none of A's.
    listed = client.get(f"/api/v1/audit-logs?organization_id={b.org}", headers=b.owner.headers)
    assert listed.status_code == 200, listed.text
    targets = {(r["action"], r["target_id"]) for r in listed.json()}
    assert ("automation.add_tag", document_b) in targets and ("automation.add_tag", document_a) not in targets
    assert client.get(f"/api/v1/audit-logs?organization_id={a.org}", headers=b.owner.headers).status_code == 403


def test_audit_rows_outlive_the_purge_of_automation_runs(client: Any, register: Any) -> None:
    """The retention purge deletes old automation_runs; the audit rows of what those rules changed stay."""
    o = Org(client, register, "auditoria-retencion")
    rule = o.made("document.processed", [TAG, {"type": "set_category", "category": "contract"}])
    o.process()
    _age_runs(rule["id"], 120)
    with SessionLocal.begin() as db:
        assert automations.purge_runs(db, uuid.UUID(o.org), utcnow() - timedelta(days=90)) == 1
    assert not _runs_of(rule["id"])
    assert sorted(r.action for r in _automation_audits(o.org, rule["id"])) == [
        "automation.add_tag", "automation.set_category"]
