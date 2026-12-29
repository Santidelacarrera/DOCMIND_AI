"""Flujos de aprobación multietapa (DocuMind 2.0, M13). Datos sintéticos: PDFs en blanco con OCR falso.

El LLM mock extrae total_amount con confianza 0,55 (bajo el umbral 0,70), así que la extracción queda
marcada para revisión hasta que alguien confirma ese campo; el OCR falso clasifica el documento como
"invoice". Las personas son cuentas sintéticas agregadas a la organización con el rol de cada prueba.
"""

import dataclasses
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, update
from sqlalchemy.exc import IntegrityError

from alembic import command
from app import approvals, classification, retention, worker
from app.db import Base, SessionLocal
from app.models import (
    ApprovalDecision,
    ApprovalRequest,
    ApprovalWorkflow,
    AuditLog,
    AutomationRun,
    Document,
    DocumentVersion,
    ExtractionRun,
    JobStatus,
    OrganizationMember,
    ProcessingJob,
    Role,
    RunStatus,
)
from app.processing import ProcessingError
from app.routers import approvals as approvals_router
from tests.conftest import make_pdf

MEMBER_STEP = {"name": "Revisión de área", "min_role": "member", "required_approvals": 1}
ADMIN_STEP = {"name": "Visto bueno de gerencia", "min_role": "admin", "required_approvals": 1}


# ------------------------------------------------------------------------------------------- helpers


class Org:
    def __init__(self, client: Any, register: Any, label: str = "aprobaciones") -> None:
        self.client = client
        self.register = register
        self.owner = register(label)
        self.org = self.owner.org
        self.owner.user = client.get("/api/v1/auth/me", headers=self.owner.headers).json()["id"]
        self.project = self.owner.project("p1")

    def person(self, label: str, role: Role) -> Any:
        acct = self.register(label)
        acct.user = self.client.get("/api/v1/auth/me", headers=acct.headers).json()["id"]
        with SessionLocal.begin() as db:
            db.add(OrganizationMember(organization_id=uuid.UUID(self.org), user_id=uuid.UUID(acct.user), role=role))
        return acct

    def grant(self, project: str, user: str, access: str = "write") -> None:
        response = self.client.put(
            f"/api/v1/projects/{project}/members?organization_id={self.org}",
            json={"user_id": user, "access": access}, headers=self.owner.headers,
        )
        assert response.status_code == 200, response.text

    def member(self, label: str, access: str = "write", project: str | None = None) -> Any:
        acct = self.person(label, Role.member)
        self.grant(project or self.project, acct.user, access)
        return acct

    def workflow(self, steps: list[dict[str, Any]], headers: dict[str, str] | None = None, **extra: Any) -> Any:
        body = {"name": "Facturas", "applies_to": "any", "steps": steps, **extra}
        return self.client.post(
            f"/api/v1/approvals/workflows?organization_id={self.org}", json=body,
            headers=headers or self.owner.headers,
        )

    def made(self, steps: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
        response = self.workflow(steps, **extra)
        assert response.status_code == 201, response.text
        return dict(response.json())

    def document(self, project: str | None = None, confirm: bool = True) -> str:
        upload = self.owner.upload(project or self.project, make_pdf(1), "factura-sintetica.pdf").json()
        worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
        if confirm:
            self.confirm(upload["document_id"])
        return str(upload["document_id"])

    def confirm(self, document_id: str) -> None:
        data = self.client.get(
            f"/api/v1/documents/{document_id}/extraction?organization_id={self.org}", headers=self.owner.headers
        ).json()
        field = next(f for f in data["fields"] if f["name"] == "total_amount")
        response = self.client.patch(
            f"/api/v1/extraction-fields/{field['id']}?organization_id={self.org}&reason=confirmado",
            content=json.dumps(15000), headers={**self.owner.headers, "Content-Type": "application/json"},
        )
        assert response.status_code == 200, response.text

    def open(self, document_id: str, acct: Any | None = None, workflow_id: str | None = None) -> Any:
        body: dict[str, Any] = {"document_id": document_id}
        if workflow_id:
            body["workflow_id"] = workflow_id
        return self.client.post(
            f"/api/v1/approvals/requests?organization_id={self.org}", json=body,
            headers=(acct or self.owner).headers,
        )

    def opened(self, document_id: str, acct: Any | None = None, workflow_id: str | None = None) -> dict[str, Any]:
        response = self.open(document_id, acct, workflow_id)
        assert response.status_code == 201, response.text
        return dict(response.json())

    def decide(self, request_id: str, acct: Any, step: int, decision: str = "approve", comment: str | None = None,
               org: str | None = None) -> Any:
        body: dict[str, Any] = {"step": step, "decision": decision}
        if comment is not None:
            body["comment"] = comment
        return self.client.post(
            f"/api/v1/approvals/requests/{request_id}/decide?organization_id={org or self.org}",
            json=body, headers=acct.headers,
        )

    def get(self, request_id: str, acct: Any | None = None) -> Any:
        return self.client.get(
            f"/api/v1/approvals/requests/{request_id}?organization_id={self.org}", headers=(acct or self.owner).headers
        )

    def listing(self, acct: Any | None = None, query: str = "") -> dict[str, Any]:
        response = self.client.get(
            f"/api/v1/approvals/requests?organization_id={self.org}{query}", headers=(acct or self.owner).headers
        )
        assert response.status_code == 200, response.text
        return dict(response.json())


def _run(document_id: str) -> ExtractionRun:
    with SessionLocal() as db:
        run = db.scalar(select(ExtractionRun).where(ExtractionRun.document_id == uuid.UUID(document_id)))
        assert run is not None
        return run


def _decisions(request_id: str) -> list[ApprovalDecision]:
    with SessionLocal() as db:
        return list(db.scalars(
            select(ApprovalDecision).where(ApprovalDecision.request_id == uuid.UUID(request_id))
        ).all())


def _actions(org: str) -> list[str]:
    with SessionLocal() as db:
        return list(db.scalars(select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(org))).all())


# ------------------------------------------------------------------------------------------- flows


def test_two_steps_end_approved_and_sign_off_the_extraction(client: Any, register: Any) -> None:
    o = Org(client, register)
    analyst = o.member("analista")
    manager = o.person("gerente", Role.admin)
    o.made([MEMBER_STEP, ADMIN_STEP])
    doc = o.document(confirm=False)
    req = o.opened(doc)
    assert req["status"] == "pending" and req["current_step"] == 0 and len(req["steps"]) == 2
    assert req["extraction_run_id"] == str(_run(doc).id)

    first = o.decide(req["id"], analyst, 0, comment="Montos cuadran")
    assert first.status_code == 200, first.text
    assert first.json()["current_step"] == 1 and first.json()["status"] == "pending"
    # A member cannot decide the admin step.
    refused = o.decide(req["id"], analyst, 1)
    assert refused.status_code == 403 and refused.json()["detail"] == "APPROVAL_NOT_ALLOWED"

    # The last approval reuses the one-step sign-off: refused, with nothing recorded, while a flagged
    # field is unverified.
    blocked = o.decide(req["id"], manager, 1)
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == {"code": "REVIEW_INCOMPLETE", "pending_fields": ["total_amount"]}
    assert len(_decisions(req["id"])) == 1 and _run(doc).reviewed_at is None

    o.confirm(doc)
    done = o.decide(req["id"], manager, 1)
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["status"] == "approved" and body["closed_at"] and body["can_decide"] is False
    assert [(d["step"], d["decision"], d["user_email"]) for d in body["decisions"]] == [
        (0, "approve", analyst.email), (1, "approve", manager.email)
    ]
    assert body["decisions"][0]["comment"] == "Montos cuadran"
    run = _run(doc)
    assert run.reviewed_at is not None and str(run.reviewed_by) == manager.user
    extraction = client.get(
        f"/api/v1/documents/{doc}/extraction?organization_id={o.org}", headers=o.owner.headers
    ).json()
    assert extraction["review"]["status"] == "approved"
    actions = _actions(o.org)
    for action in ("approval_workflow.create", "approval_request.create", "approval_request.approve",
                   "approval_request.approved", "extraction.approve"):
        assert action in actions, action
    # Closed: no more decisions.
    assert o.decide(req["id"], manager, 1).json()["detail"] == "APPROVAL_CLOSED"


def test_three_steps_with_a_minimum_of_approvals_per_step(client: Any, register: Any) -> None:
    o = Org(client, register)
    a, b, c = o.member("ana"), o.member("beto"), o.member("caro")
    boss = o.person("jefa", Role.admin)
    o.made([
        {"name": "Contabilidad", "min_role": "member", "required_approvals": 2},
        {"name": "Responsables", "user_ids": [b.user, c.user], "required_approvals": 1},
        ADMIN_STEP,
    ])
    req = o.opened(o.document())

    assert o.decide(req["id"], a, 0).json()["current_step"] == 0  # 1 of 2
    detail = o.get(req["id"], b).json()
    assert detail["approvals_at_current_step"] == 1 and detail["can_decide"] is True
    assert o.decide(req["id"], b, 0).json()["current_step"] == 1  # 2 of 2
    # Step 1 is only for the people it names.
    assert o.decide(req["id"], a, 1).json()["detail"] == "APPROVAL_NOT_ALLOWED"
    assert o.decide(req["id"], boss, 1).json()["detail"] == "APPROVAL_NOT_ALLOWED"
    assert o.decide(req["id"], c, 1).json()["current_step"] == 2
    final = o.decide(req["id"], boss, 2)
    assert final.json()["status"] == "approved"
    assert [(d.step, d.decision) for d in sorted(_decisions(req["id"]), key=lambda d: d.created_at)] == [
        (0, "approve"), (0, "approve"), (1, "approve"), (2, "approve")
    ]


def test_a_reject_closes_the_request(client: Any, register: Any) -> None:
    o = Org(client, register)
    a, b = o.member("ana"), o.member("beto")
    o.made([{**MEMBER_STEP, "required_approvals": 2}, ADMIN_STEP])
    doc = o.document()
    req = o.opened(doc)
    assert o.decide(req["id"], a, 0).status_code == 200
    rejected = o.decide(req["id"], b, 0, "reject", "Falta la orden de compra")
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected" and rejected.json()["closed_at"]
    assert o.decide(req["id"], o.person("otra", Role.admin), 0).json()["detail"] == "APPROVAL_CLOSED"
    assert _run(doc).reviewed_at is None
    assert "approval_request.rejected" in _actions(o.org)
    # A closed request frees the document for a new one.
    assert o.open(doc).status_code == 201


def test_nobody_approves_the_same_step_twice(client: Any, register: Any) -> None:
    o = Org(client, register)
    a = o.member("ana")
    o.made([{**MEMBER_STEP, "required_approvals": 2}])
    req = o.opened(o.document())
    assert o.decide(req["id"], a, 0).status_code == 200
    again = o.decide(req["id"], a, 0)
    assert again.status_code == 409 and again.json()["detail"] == "APPROVAL_ALREADY_DECIDED"
    assert o.decide(req["id"], a, 0, "reject").json()["detail"] == "APPROVAL_ALREADY_DECIDED"
    assert len(_decisions(req["id"])) == 1
    assert o.get(req["id"], a).json()["can_decide"] is False
    # The database refuses a second row too.
    with pytest.raises(IntegrityError), SessionLocal.begin() as db:
        first = _decisions(req["id"])[0]
        db.add(ApprovalDecision(organization_id=first.organization_id, request_id=first.request_id, step=0,
                                user_id=first.user_id, decision="approve"))


def test_separation_of_duties(client: Any, register: Any) -> None:
    o = Org(client, register)
    creator = o.member("solicitante")
    o.made([MEMBER_STEP])
    req = o.opened(o.document(), creator)
    refused = o.decide(req["id"], creator, 0)
    assert refused.status_code == 403 and refused.json()["detail"] == "SEPARATION_OF_DUTIES"
    assert o.get(req["id"], creator).json()["can_decide"] is False
    # The owner (an admin) is not the creator here, so the owner may decide.
    assert o.decide(req["id"], o.owner, 0).json()["status"] == "approved"

    # A flow without separation of duties lets the creator decide.
    loose = Org(client, register, "sin-separacion")
    loose.made([MEMBER_STEP], separation_of_duties=False)
    own = loose.opened(loose.document())
    assert own["separation_of_duties"] is False
    assert loose.decide(own["id"], loose.owner, 0).json()["status"] == "approved"


def test_insufficient_role_is_403(client: Any, register: Any) -> None:
    o = Org(client, register)
    viewer = o.person("lector", Role.viewer)
    o.grant(o.project, viewer.user, "read")
    member = o.member("miembro")
    o.made([ADMIN_STEP])
    req = o.opened(o.document())
    assert o.decide(req["id"], viewer, 0).status_code == 403  # viewers never decide
    assert o.decide(req["id"], member, 0).json()["detail"] == "APPROVAL_NOT_ALLOWED"
    # A viewer cannot open requests either.
    assert o.open(o.document(), viewer).status_code == 403
    assert _decisions(req["id"]) == []


def test_a_member_with_read_access_only_cannot_decide(client: Any, register: Any) -> None:
    o = Org(client, register)
    reader = o.member("solo-lectura", access="read")
    o.made([MEMBER_STEP])
    req = o.opened(o.document())
    assert o.get(req["id"], reader).status_code == 200
    assert o.get(req["id"], reader).json()["can_decide"] is False
    assert o.listing(reader, "&awaiting_me=true")["items"] == []
    refused = o.decide(req["id"], reader, 0)
    assert refused.status_code == 403 and refused.json()["detail"] == "PROJECT_WRITE_DENIED"


# ------------------------------------------------------------------------------------- concurrency


def test_a_decision_on_a_step_that_moved_on_is_refused(client: Any, register: Any) -> None:
    """Two people look at step 0 (one approval needed); the first approves; the second must not count
    for step 1, which nobody showed them."""
    o = Org(client, register)
    a, b = o.member("ana"), o.member("beto")
    o.made([MEMBER_STEP, MEMBER_STEP])
    req = o.opened(o.document())
    assert o.decide(req["id"], a, 0).json()["current_step"] == 1
    late = o.decide(req["id"], b, 0)
    assert late.status_code == 409 and late.json()["detail"] == "APPROVAL_STEP_CHANGED"
    assert [(d.step, str(d.user_id)) for d in _decisions(req["id"])] == [(0, a.user)]
    assert o.get(req["id"]).json()["current_step"] == 1


def test_a_concurrent_change_between_check_and_write_skips_nothing(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulated race: another approval moves the request after this one passed its checks. The
    conditional UPDATE does not match, the whole decision rolls back and nothing is skipped."""
    o = Org(client, register)
    a = o.member("ana")
    o.made([MEMBER_STEP, MEMBER_STEP, MEMBER_STEP])
    req = o.opened(o.document())
    real_move = approvals.move

    def racing_move(db: Any, item: ApprovalRequest, from_step: int, **kwargs: Any) -> bool:
        # What a concurrent decision would have committed: the request is already one step further.
        db.execute(update(ApprovalRequest).where(ApprovalRequest.id == item.id).values(current_step=from_step + 1))
        return real_move(db, item, from_step, **kwargs)

    monkeypatch.setattr(approvals, "move", racing_move)
    response = o.decide(req["id"], a, 0)
    assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_STEP_CHANGED"
    monkeypatch.undo()
    assert _decisions(req["id"]) == []
    state = o.get(req["id"]).json()
    assert state["current_step"] == 0 and state["status"] == "pending"


def test_move_only_matches_the_step_and_status_it_was_given(client: Any, register: Any) -> None:
    o = Org(client, register)
    o.made([MEMBER_STEP, MEMBER_STEP])
    req = o.opened(o.document())
    with SessionLocal.begin() as db:
        item = db.get(ApprovalRequest, uuid.UUID(req["id"]))
        assert item is not None
        assert approvals.move(db, item, 1, to_step=2) is False  # stale step
        assert approvals.move(db, item, 0, to_step=1) is True
        assert approvals.move(db, item, 0, to_step=1) is False  # already moved
        assert approvals.move(db, item, 1, status=approvals.CANCELLED) is True
        assert approvals.move(db, item, 1, status=approvals.APPROVED) is False  # closed stays closed
        assert item.status == "cancelled" and item.closed_at is not None


# ------------------------------------------------------------------------------------ cancel, inbox


def test_cancel_by_the_creator_or_an_admin_only(client: Any, register: Any) -> None:
    o = Org(client, register)
    creator, other = o.member("solicitante"), o.member("otro")
    o.made([MEMBER_STEP])
    doc = o.document()
    req = o.opened(doc, creator)
    assert o.open(doc).json()["detail"] == "APPROVAL_ALREADY_PENDING"
    url = f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}"
    refused = client.post(url, headers=other.headers)
    assert refused.status_code == 403 and refused.json()["detail"] == "APPROVAL_CANCEL_NOT_ALLOWED"
    cancelled = client.post(url, headers=creator.headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert client.post(url, headers=creator.headers).json()["detail"] == "APPROVAL_CLOSED"
    assert o.decide(req["id"], other, 0).json()["detail"] == "APPROVAL_CLOSED"
    # An admin cancels a request someone else opened.
    second = o.opened(doc, creator)
    by_admin = client.post(
        f"/api/v1/approvals/requests/{second['id']}/cancel?organization_id={o.org}", headers=o.owner.headers
    )
    assert by_admin.json()["status"] == "cancelled"
    assert "approval_request.cancel" in _actions(o.org)


def test_waiting_for_me_and_history(client: Any, register: Any) -> None:
    o = Org(client, register)
    a, b, c = o.member("ana"), o.member("beto"), o.member("caro")
    o.made([MEMBER_STEP, ADMIN_STEP])
    first = o.opened(o.document(), a)
    second = o.opened(o.document(), c)
    # a opened the first: separation of duties keeps it out of a's inbox.
    assert [r["id"] for r in o.listing(a, "&awaiting_me=true")["items"]] == [second["id"]]
    assert {r["id"] for r in o.listing(b, "&awaiting_me=true")["items"]} == {first["id"], second["id"]}
    o.decide(second["id"], b, 0)
    # Step 1 is for admins: gone from both members' inboxes, now in the owner's.
    assert [r["id"] for r in o.listing(b, "&awaiting_me=true")["items"]] == [first["id"]]
    assert [r["id"] for r in o.listing(a, "&awaiting_me=true")["items"]] == []
    owner_inbox = o.listing(query="&awaiting_me=true")
    assert {r["id"] for r in owner_inbox["items"]} == {first["id"], second["id"]}
    assert all(r["can_decide"] for r in owner_inbox["items"])
    o.decide(second["id"], o.owner, 1)
    history = o.listing(b, "&status=approved")
    assert [r["id"] for r in history["items"]] == [second["id"]] and history["total"] == 1
    everything = o.listing(b, "&limit=1")
    assert everything["total"] == 2 and len(everything["items"]) == 1
    by_doc = o.listing(b, f"&document_id={first['document_id']}")
    assert [r["id"] for r in by_doc["items"]] == [first["id"]]
    assert by_doc["items"][0]["document_filename"] == "factura-sintetica.pdf"


# ------------------------------------------------------------------------------- choosing the flow


def test_the_most_specific_active_flow_applies(client: Any, register: Any) -> None:
    o = Org(client, register)
    other_project = o.owner.project("p2")
    general = o.made([MEMBER_STEP], name="General")
    company = o.made([MEMBER_STEP], name="Facturas de toda la empresa", applies_to="invoice")
    specific = o.made([ADMIN_STEP], name="Facturas de p1", applies_to="INVOICE", project_id=o.project)
    assert specific["applies_to"] == "invoice"
    o.made([MEMBER_STEP], name="Pausado", applies_to="invoice", project_id=o.project, active=False)
    assert o.opened(o.document())["workflow_id"] == specific["id"]
    # In another project the category flow of the whole organization wins over "any".
    chosen = o.opened(o.document(other_project))
    assert chosen["workflow_id"] == company["id"] and chosen["steps"] == [{**MEMBER_STEP, "user_ids": None}]
    # An explicit flow must apply to the document.
    contracts = o.made([MEMBER_STEP], name="Contratos", applies_to="contract")
    wrong = o.open(o.document(), workflow_id=contracts["id"])
    assert wrong.status_code == 422 and wrong.json()["detail"] == "APPROVAL_WORKFLOW_NOT_APPLICABLE"
    assert o.opened(o.document(), workflow_id=general["id"])["workflow_id"] == general["id"]


def test_no_flow_means_no_request(client: Any, register: Any) -> None:
    o = Org(client, register)
    o.made([MEMBER_STEP], applies_to="contract")
    response = o.open(o.document())
    assert response.status_code == 409 and response.json()["detail"] == "NO_APPROVAL_WORKFLOW"


def test_editing_a_flow_does_not_change_an_open_request(client: Any, register: Any) -> None:
    o = Org(client, register)
    a = o.member("ana")
    flow = o.made([MEMBER_STEP])
    req = o.opened(o.document())
    patched = client.patch(
        f"/api/v1/approvals/workflows/{flow['id']}?organization_id={o.org}",
        json={"steps": [ADMIN_STEP, ADMIN_STEP], "name": "  Nuevo\u200b nombre ", "separation_of_duties": False},
        headers=o.owner.headers,
    )
    assert patched.status_code == 200 and len(patched.json()["steps"]) == 2
    assert patched.json()["name"] == "Nuevo nombre"
    assert o.decide(req["id"], a, 0).json()["status"] == "approved"


# ------------------------------------------------------------------- no way around the flow (#255)


def _review_approve(o: Org, doc: str, headers: dict[str, str]) -> Any:
    return o.client.post(f"/api/v1/documents/{doc}/review/approve?organization_id={o.org}", headers=headers)


def _api_key(o: Org, scopes: list[str]) -> dict[str, str]:
    response = o.client.post(
        f"/api/v1/api-keys?organization_id={o.org}&name=clave-sintetica", json=scopes, headers=o.owner.headers
    )
    assert response.status_code in (200, 201), response.text
    return {"Authorization": f"Bearer {response.json()['key']}"}


def test_a_member_cannot_open_a_request_on_a_lighter_flow(client: Any, register: Any) -> None:
    """Seguridad #255: with a 3-step flow for the project and a 1-step one for the whole organization, a
    member naming the general flow used to get a request one vote away from approved."""
    o = Org(client, register)
    requester, peer = o.member("solicitante"), o.member("colega")
    strict = o.made([MEMBER_STEP, MEMBER_STEP, ADMIN_STEP], name="Proyecto p1", project_id=o.project)
    general = o.made([MEMBER_STEP], name="General")
    doc = o.document()

    refused = o.open(doc, requester, workflow_id=general["id"])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {"code": "APPROVAL_WORKFLOW_OVERRIDE_DENIED", "workflow_id": strict["id"]}
    with SessionLocal() as db:
        assert db.scalars(select(ApprovalRequest)).all() == []
    # The one vote that used to approve the document now has no request to land on, and the one-step
    # approval is closed too while the flow applies.
    assert _review_approve(o, doc, peer.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _run(doc).reviewed_at is None

    # Naming the flow that applies, or none, opens the strict one.
    req = o.opened(doc, requester, workflow_id=strict["id"])
    assert req["workflow_id"] == strict["id"] and len(req["steps"]) == 3
    o.client.post(f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=requester.headers)
    assert o.opened(doc, requester)["workflow_id"] == strict["id"]

    # An admin may choose another applicable flow (documented); the choice is audited apart.
    other_doc = o.document()
    chosen = o.opened(other_doc, workflow_id=general["id"])
    assert chosen["workflow_id"] == general["id"]
    assert "approval_request.workflow_override" in _actions(o.org)
    # ... but never one that does not apply to the document.
    contracts = o.made([MEMBER_STEP], name="Contratos", applies_to="contract")
    assert o.open(o.document(), workflow_id=contracts["id"]).json()["detail"] == "APPROVAL_WORKFLOW_NOT_APPLICABLE"


def test_review_approve_is_refused_while_a_flow_applies(client: Any, register: Any) -> None:
    """Seguridad #255: the creator blocked by separation of duties (403 in decide) used to sign the
    extraction off through /review/approve, and so did an API key with documents:write."""
    o = Org(client, register)
    creator, approver = o.member("solicitante"), o.member("aprobador")
    key = _api_key(o, ["documents:read", "documents:write"])
    flow = o.made([MEMBER_STEP])
    doc = o.document()  # flagged field confirmed: nothing else stands in the way of a sign-off

    # An active flow applies, even before any request is opened.
    for headers in (creator.headers, o.owner.headers, key):
        response = _review_approve(o, doc, headers)
        assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    req = o.opened(doc, creator)
    assert o.decide(req["id"], creator, 0).json()["detail"] == "SEPARATION_OF_DUTIES"
    for headers in (creator.headers, o.owner.headers, key):
        response = _review_approve(o, doc, headers)
        assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _run(doc).reviewed_at is None
    assert "extraction.approve" not in _actions(o.org)

    # A paused flow still leaves the pending request in charge.
    client.patch(f"/api/v1/approvals/workflows/{flow['id']}?organization_id={o.org}", json={"active": False},
                 headers=o.owner.headers)
    assert _review_approve(o, doc, o.owner.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    client.patch(f"/api/v1/approvals/workflows/{flow['id']}?organization_id={o.org}", json={"active": True},
                 headers=o.owner.headers)

    # The legitimate way still works: the flow's final approval signs the extraction off.
    done = o.decide(req["id"], approver, 0)
    assert done.status_code == 200 and done.json()["status"] == "approved"
    run = _run(doc)
    assert run.reviewed_at is not None and str(run.reviewed_by) == approver.user


@pytest.mark.parametrize("caller", ["member", "key"])
def test_review_approve_refuses_the_previous_contents_run_after_a_version_that_fails(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch, caller: str
) -> None:
    """Seguridad #262: with no approval flow at all, a version that fails to process left the previous
    content's run as the newest completed one, and /review/approve signed it off (200) while the document
    showed the new file. Now it is 409 APPROVAL_CONTENT_CHANGED and nothing is signed; once a version
    processes, the one-step approval works again on the new run."""
    o = Org(client, register)
    headers = o.member("revisora").headers if caller == "member" else _api_key(
        o, ["documents:read", "documents:write"]
    )
    doc = o.document()
    old_run = _run_latest(doc).id

    def broken(*_: Any, **__: Any) -> Any:
        raise ProcessingError("DOCUMENT_INVALID")

    with monkeypatch.context() as patch:
        patch.setattr(worker, "_compute", broken)
        version = _new_version(o, doc, o.owner.headers, "factura-nueva.pdf")
        assert version.status_code == 202, version.text
        worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
        assert _job_status(version.json()["job_id"]) == JobStatus.failed
    assert _run_latest(doc).id == old_run
    refused = _review_approve(o, doc, headers)
    assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    assert _run_latest(doc).reviewed_at is None
    assert "extraction.approve" not in _actions(o.org)

    fixed = _new_version(o, doc, o.owner.headers, "factura-corregida.pdf")
    assert fixed.status_code == 202, fixed.text
    worker.process_document.run(fixed.json()["job_id"])  # type: ignore[attr-defined]
    assert _job_status(fixed.json()["job_id"]) == JobStatus.completed
    assert _run_latest(doc).id != old_run
    o.confirm(doc)
    approved = _review_approve(o, doc, headers)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert approved.json()["run_id"] == str(_run_latest(doc).id)


def test_a_worker_clock_behind_the_api_does_not_block_approvals(client: Any, register: Any) -> None:
    """QA #264: versions are written by the API and runs by the worker. If the worker's clock is behind, a
    first run looks older than version 1. The check compares the run's processing job (API clock) with the
    versions, so a normal document is still signed off in one step and a request still opens and is approved
    (here the run is dated an hour before its version, as a worker an hour behind would date it)."""
    o = Org(client, register)
    member = o.member("revisora")
    one_step = o.document()
    flowed = o.document()
    with SessionLocal.begin() as db:
        for doc in (one_step, flowed):
            run = db.scalar(select(ExtractionRun).where(ExtractionRun.document_id == uuid.UUID(doc)))
            assert run is not None and run.job_id is not None
            run.created_at = run.created_at - timedelta(hours=1)
    with SessionLocal() as db:
        version = db.scalar(select(DocumentVersion).where(DocumentVersion.document_id == uuid.UUID(one_step)))
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == uuid.UUID(one_step)))
        assert version is not None and job is not None and version.created_at == job.created_at
        assert approvals.run_superseded(db, uuid.UUID(o.org), uuid.UUID(one_step), _run(one_step).id) is False
    approved = _review_approve(o, one_step, member.headers)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    o.made([MEMBER_STEP])
    req = o.opened(flowed, member)
    done = o.decide(req["id"], o.member("aprobador"), 0)
    assert done.status_code == 200 and done.json()["status"] == "approved"


def test_alembic_0025_numbers_the_version_each_job_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0025 adds processing_jobs.document_version and fills it for jobs already there, in one statement: the
    newest version of the document created within the second after the job when no other job of the document
    was created between the two (a job a few microseconds older than the version of its own upload still gets
    that version), otherwise the newest version created no later than the job. Seguridad #264: a reprocess
    created half a second before version 2, with version 2's own job between them, keeps 1. A job with no
    version keeps it null; the downgrade drops it."""
    from app.core import settings

    db_url = f"sqlite:///{(tmp_path / 'mig0025.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        eng = create_engine(db_url)
        Base.metadata.create_all(eng)
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.stamp(cfg, "0025_processing_job_document_version")
        command.downgrade(cfg, "0024_automation_rules")
        assert "document_version" not in {
            c["name"] for c in inspect(create_engine(db_url)).get_columns("processing_jobs")
        }
        base = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
        v2_at = base + timedelta(hours=1)
        org, doc, lone, close, same = (
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
        )
        first, reprocess, second, orphan = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        close_first, close_reprocess, close_second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        same_first, same_second = uuid.uuid4(), uuid.uuid4()
        with eng.begin() as conn:
            versions = (
                (doc, 1, base),
                (doc, 2, v2_at),
                (close, 1, base),
                (close, 2, v2_at),
                (same, 1, base),
                (same, 2, v2_at + timedelta(microseconds=3)),
            )
            for document, number, at in versions:
                conn.execute(
                    sa.text(
                        "INSERT INTO document_versions (id, document_id, version, storage_key, checksum, created_at) "
                        "VALUES (:id, :doc, :n, 'sintetico/v.pdf', :sum, :at)"
                    ),
                    {
                        "id": uuid.uuid4().hex,
                        "doc": document.hex,
                        "n": number,
                        "sum": str(number) * 64,
                        "at": at,
                    },
                )
            jobs = (
                (first, doc, 1, base - timedelta(microseconds=5)),
                (reprocess, doc, 2, base + timedelta(minutes=30)),
                (second, doc, 3, v2_at + timedelta(microseconds=7)),
                (orphan, lone, 1, base),
                # Reprocess finished half a second before version 2; version 2's own job sits between them.
                (close_first, close, 1, base),
                (close_reprocess, close, 2, v2_at - timedelta(milliseconds=500)),
                (close_second, close, 3, v2_at - timedelta(microseconds=4)),
                # Normal uploads: the job at the very instant of its version, and microseconds before it.
                (same_first, same, 1, base),
                (same_second, same, 2, v2_at),
            )
            for job_id, document, attempt, at in jobs:
                conn.execute(
                    sa.text(
                        "INSERT INTO processing_jobs (id, organization_id, document_id, status, attempt, retry_count, "
                        "created_at) VALUES (:id, :org, :doc, 'completed', :attempt, 0, :at)"
                    ),
                    {
                        "id": job_id.hex,
                        "org": org.hex,
                        "doc": document.hex,
                        "attempt": attempt,
                        "at": at,
                    },
                )
        command.upgrade(cfg, "head")
        with eng.connect() as conn:
            numbers = dict(
                conn.execute(sa.text("SELECT id, document_version FROM processing_jobs")).all()
            )
        assert numbers == {
            first.hex: 1,
            reprocess.hex: 1,
            second.hex: 2,
            orphan.hex: None,
            close_first.hex: 1,
            close_reprocess.hex: 1,
            close_second.hex: 2,
            same_first.hex: 1,
            same_second.hex: 2,
        }
        command.downgrade(cfg, "0024_automation_rules")
        command.upgrade(cfg, "head")
    finally:
        monkeypatch.undo()
        settings.cache_clear()


def test_api_replica_clocks_do_not_decide_whether_a_run_is_current(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seguridad #264: compare version numbers, not clocks. The old run's job is dated hours ahead (an API
    replica with a fast clock) and the new version, which fails to process, is dated before it: the run
    still read version 1 while the document is on version 2, so the one-step approval is 409 and nothing is
    signed. Each job records the version it processes."""
    o = Org(client, register)
    member = o.member("revisora")
    doc = o.document()
    run = _run_latest(doc)

    def broken(*_: Any, **__: Any) -> Any:
        raise ProcessingError("DOCUMENT_INVALID")

    with monkeypatch.context() as patch:
        patch.setattr(worker, "_compute", broken)
        version = _new_version(o, doc, o.owner.headers, "factura-nueva.pdf")
        assert version.status_code == 202, version.text
        worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    with SessionLocal.begin() as db:
        old_job = db.get(ProcessingJob, run.job_id)
        new_job = db.get(ProcessingJob, uuid.UUID(version.json()["job_id"]))
        assert old_job is not None and new_job is not None
        assert (old_job.document_version, new_job.document_version) == (1, 2)
        old_job.created_at = old_job.created_at + timedelta(hours=6)
    assert _run_latest(doc).id == run.id
    refused = _review_approve(o, doc, member.headers)
    assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    assert _run_latest(doc).reviewed_at is None


def test_review_approve_waits_while_a_new_version_is_processing(client: Any, register: Any) -> None:
    """QA #264: a version uploaded and not processed yet (its job still queued) also leaves the previous
    content's run as the newest: the one-step approval is 409 APPROVAL_CONTENT_CHANGED; once the job runs,
    it signs off the new run."""
    o = Org(client, register)
    member = o.member("revisora")
    doc = o.document()
    version = _new_version(o, doc, o.owner.headers, "factura-nueva.pdf")
    assert version.status_code == 202, version.text
    assert _job_status(version.json()["job_id"]) == JobStatus.queued
    refused = _review_approve(o, doc, member.headers)
    assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    assert _job_status(version.json()["job_id"]) == JobStatus.completed
    o.confirm(doc)
    approved = _review_approve(o, doc, member.headers)
    assert approved.status_code == 200 and approved.json()["run_id"] == str(_run_latest(doc).id)


def test_review_approve_without_an_active_flow_is_unchanged(client: Any, register: Any) -> None:
    """Regression: no active flow and no pending request, the one-step approval works as before."""
    o = Org(client, register)
    member = o.member("revisora")
    o.made([MEMBER_STEP], applies_to="contract")  # applies to other documents only
    paused = o.made([MEMBER_STEP], name="Pausado", active=False)
    doc = o.document(confirm=False)
    incomplete = _review_approve(o, doc, member.headers)
    assert incomplete.status_code == 409 and incomplete.json()["pending_fields"] == ["total_amount"]
    o.confirm(doc)
    approved = _review_approve(o, doc, member.headers)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert str(_run(doc).reviewed_by) == member.user

    # A request that was cancelled leaves nothing pending: once its flow is paused again, the one-step
    # approval is back.
    other = o.document()
    client.patch(f"/api/v1/approvals/workflows/{paused['id']}?organization_id={o.org}", json={"active": True},
                 headers=o.owner.headers)
    req = o.opened(other)
    client.post(f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=o.owner.headers)
    client.patch(f"/api/v1/approvals/workflows/{paused['id']}?organization_id={o.org}", json={"active": False},
                 headers=o.owner.headers)
    assert _review_approve(o, other, member.headers).status_code == 200


# ------------------------------------------------- the category cannot take a document out of its flow


def _patch_category(o: Org, doc: str, headers: dict[str, str], category: str) -> Any:
    return o.client.patch(
        f"/api/v1/documents/{doc}/metadata?organization_id={o.org}", json={"category": category}, headers=headers
    )


def _review_category(o: Org, doc: str, headers: dict[str, str], category: str) -> Any:
    return o.client.post(
        f"/api/v1/classification/review/{doc}?organization_id={o.org}", json={"category": category}, headers=headers
    )


def _category(doc: str) -> str | None:
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None
        return row.category


def _audit_rows(org: str, action: str) -> list[AuditLog]:
    with SessionLocal() as db:
        return list(db.scalars(
            select(AuditLog).where(AuditLog.organization_id == uuid.UUID(org), AuditLog.action == action)
        ).all())


def test_a_member_or_a_key_cannot_move_a_document_out_of_its_flow(client: Any, register: Any) -> None:
    """Seguridad y QA #255 (a): changing the category with PATCH /metadata or classification/review used to
    take the document out of the invoice flow, and then review/approve went from 409 to 200."""
    o = Org(client, register)
    member, colleague = o.member("miembro"), o.member("colega")
    key = _api_key(o, ["documents:read", "documents:write"])
    strict = o.made([MEMBER_STEP, MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    o.made([MEMBER_STEP], name="Otros", applies_to="otro")
    doc = o.document()
    assert _category(doc) == "invoice"

    for headers in (member.headers, key):
        for change in (_patch_category, _review_category):
            for target in ("otro", "invoice", ""):
                if change is _review_category and not target:
                    continue  # the review queue needs a category
                response = change(o, doc, headers, target)
                assert response.status_code == 409, response.text
                assert response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
        assert _review_approve(o, doc, headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _category(doc) == "invoice"
    assert _run(doc).reviewed_at is None
    # The flow that applies is still the 3-step one: one colleague's vote does not approve it.
    req = o.opened(doc, member)
    assert req["workflow_id"] == strict["id"] and len(req["steps"]) == 3
    assert o.decide(req["id"], colleague, 0).json()["status"] == "pending"
    assert _review_approve(o, doc, colleague.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert "document.category_override_under_approval" not in _actions(o.org)

    # Tags and the category of a document no flow applies to are still a member's to change.
    tags = client.patch(
        f"/api/v1/documents/{doc}/metadata?organization_id={o.org}", json={"tags": ["sintetico"]},
        headers=member.headers,
    )
    assert tags.status_code == 200 and tags.json()["category"] == "invoice"
    client.patch(f"/api/v1/approvals/workflows/{strict['id']}?organization_id={o.org}",
                 json={"applies_to": "contract"}, headers=o.owner.headers)
    free = o.document()
    assert _patch_category(o, free, member.headers, "propia").status_code == 200
    assert _review_category(o, free, key, "nota").status_code == 200
    assert _category(free) == "nota"


def test_the_creator_of_a_request_cannot_change_the_category(client: Any, register: Any) -> None:
    """Seguridad y QA #255 (b): the creator changed the category, cancelled the request and approved."""
    o = Org(client, register)
    creator = o.member("solicitante")
    o.made([MEMBER_STEP], name="Facturas", applies_to="invoice")
    doc = o.document()
    req = o.opened(doc, creator)
    for change in (_patch_category, _review_category):
        response = change(o, doc, creator.headers, "otro")
        assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    cancelled = client.post(
        f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=creator.headers
    )
    assert cancelled.json()["status"] == "cancelled"
    # Nothing pending now, but the invoice flow still applies: still refused.
    for change in (_patch_category, _review_category):
        response = change(o, doc, creator.headers, "otro")
        assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _category(doc) == "invoice"
    assert _review_approve(o, doc, creator.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _run(doc).reviewed_at is None


def test_an_admin_may_change_the_category_and_it_is_audited(client: Any, register: Any) -> None:
    """(c) An admin signed in as a person may change it; the change is audited apart, with what it was,
    what it became and the request pending at that moment (which stays pending and in charge)."""
    o = Org(client, register)
    creator = o.member("solicitante")
    admin = o.person("administradora", Role.admin)
    admin_key = _api_key(o, ["documents:read", "documents:write"])  # made by the owner: still a key
    o.made([MEMBER_STEP], name="Facturas", applies_to="invoice")
    doc = o.document()
    req = o.opened(doc, creator)

    refused = _patch_category(o, doc, admin_key, "otro")
    assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    changed = _patch_category(o, doc, admin.headers, "otro")
    assert changed.status_code == 200 and changed.json()["category"] == "otro"
    rows = _audit_rows(o.org, "document.category_override_under_approval")
    assert len(rows) == 1 and str(rows[0].actor_id) == admin.user and rows[0].target_id == doc
    assert rows[0].metadata_ == {"previous_category": "invoice", "new_category": "otro", "pending_request_id": req["id"]}
    # The pending request is still the way to sign the document off.
    assert o.get(req["id"]).json()["status"] == "pending"
    assert _review_approve(o, doc, admin.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"

    # Through the classification review too (the owner counts as an admin).
    back = _review_category(o, doc, o.owner.headers, "invoice")
    assert back.status_code == 200 and back.json()["previous_category"] == "otro"
    rows = _audit_rows(o.org, "document.category_override_under_approval")
    assert len(rows) == 2 and rows[1].metadata_["new_category"] == "invoice"
    assert _category(doc) == "invoice"


# ------------------------------------- a document with no category yet (#255 f136d07, seguridad)


def _uploaded(o: Org, project: str | None = None) -> tuple[str, str]:
    """A synthetic document uploaded and not processed yet: no category, no extraction."""
    upload = o.owner.upload(project or o.project, make_pdf(1), "factura-sintetica.pdf").json()
    return str(upload["document_id"]), str(upload["job_id"])


def _open_detail(o: Org, doc: str, acct: Any) -> Any:
    return o.open(doc, acct).json().get("detail")


def test_an_unprocessed_document_gets_its_first_category_from_the_classifier(client: Any, register: Any) -> None:
    """(a) Seguridad #255 f136d07: a member or a key set "otro" on a document not processed yet; with the
    category manual, processing never put it under the invoice flow and review/approve gave 200 with one
    sign-off. Now its first category is the classifier's (or an admin's)."""
    o = Org(client, register)
    member = o.member("miembro")
    key = _api_key(o, ["documents:read", "documents:write"])
    strict = o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    doc, job = _uploaded(o)
    assert _category(doc) is None

    for headers in (member.headers, key):
        for change in (_patch_category, _review_category):
            for target in ("otro", "invoice", ""):
                if change is _review_category and not target:
                    continue
                response = change(o, doc, headers, target)
                assert response.status_code == 409, response.text
                assert response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
        refused = _review_approve(o, doc, headers)
        assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CATEGORY_REQUIRED"
    assert _open_detail(o, doc, member) == "APPROVAL_CATEGORY_REQUIRED"
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None and row.category is None and row.category_source is None
    # Tags are still the member's to change.
    tags = client.patch(f"/api/v1/documents/{doc}/metadata?organization_id={o.org}", json={"tags": ["sintetico"]},
                        headers=member.headers)
    assert tags.status_code == 200 and tags.json()["category"] is None

    worker.process_document.run(job)  # type: ignore[attr-defined]
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None and row.category == "invoice" and row.category_source != "manual"
    o.confirm(doc)
    for headers in (member.headers, key, o.owner.headers):
        response = _review_approve(o, doc, headers)
        assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _run(doc).reviewed_at is None
    req = o.opened(doc, member)
    assert req["workflow_id"] == strict["id"] and len(req["steps"]) == 2
    assert "document.category_override_under_approval" not in _actions(o.org)


def test_a_document_the_classifier_left_without_a_category(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(b) The same with a processed document the classifier left with no category (synthetic classifier
    stub): no member or key picks it, no one-step sign-off, no ``any`` flow in place of the invoice flow.
    The automatic reclassification may still give it its first category."""
    o = Org(client, register)
    member = o.member("miembro")
    key = _api_key(o, ["documents:read", "documents:write"])
    strict = o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    real = classification.classify

    def no_category(*args: Any, **kwargs: Any) -> classification.Classification:
        result = real(*args, **kwargs)
        return dataclasses.replace(result, category=None, needs_review=True)  # type: ignore[arg-type]

    with monkeypatch.context() as patched:
        patched.setattr(classification, "classify", no_category)
        doc = o.document()
    assert _category(doc) is None and _run(doc).status == RunStatus.completed

    for headers in (member.headers, key):
        for change in (_patch_category, _review_category):
            response = change(o, doc, headers, "otro")
            assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    # Nobody signs it off in one step while the flow it falls in is undecided, not even the owner.
    for headers in (member.headers, key, o.owner.headers):
        response = _review_approve(o, doc, headers)
        assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_CATEGORY_REQUIRED"
    assert _open_detail(o, doc, member) == "APPROVAL_CATEGORY_REQUIRED"
    # A 1-step "any" flow does not stand in for the 2-step invoice flow: no request on it, for anyone.
    o.made([MEMBER_STEP], name="General")
    assert _open_detail(o, doc, member) == "APPROVAL_CATEGORY_REQUIRED"
    assert _open_detail(o, doc, o.owner) == "APPROVAL_CATEGORY_REQUIRED"
    assert _review_approve(o, doc, member.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    with SessionLocal() as db:
        assert db.scalars(select(ApprovalRequest)).all() == []
    assert _category(doc) is None and _run(doc).reviewed_at is None

    # Automatic classification gives it its first category, and the invoice flow applies.
    bulk = client.post(f"/api/v1/classification/reclassify?organization_id={o.org}", json={}, headers=o.owner.headers)
    assert bulk.status_code == 200 and bulk.json()["skipped_approval_flow"] == 0
    assert _category(doc) == "invoice"
    req = o.opened(doc, member)
    assert req["workflow_id"] == strict["id"] and len(req["steps"]) == 2


def test_an_admin_may_give_an_uncategorized_document_its_category(client: Any, register: Any) -> None:
    """(c) An admin signed in as a person may set the first category (metadata or classification review);
    it is audited with no previous category. The admin's API key may not."""
    o = Org(client, register)
    member = o.member("miembro")
    admin = o.person("administradora", Role.admin)
    admin_key = _api_key(o, ["documents:read", "documents:write"])
    o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    doc, _ = _uploaded(o)
    other, _ = _uploaded(o)

    refused = _patch_category(o, doc, admin_key, "otro")
    assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    changed = _patch_category(o, doc, admin.headers, "otro")
    assert changed.status_code == 200 and changed.json()["category"] == "otro"
    assert changed.json()["category_source"] == "manual"
    reviewed = _review_category(o, other, o.owner.headers, "invoice")
    assert reviewed.status_code == 200 and reviewed.json()["previous_category"] is None
    rows = _audit_rows(o.org, "document.category_override_under_approval")
    assert len(rows) == 2
    by_doc = {r.target_id: r for r in rows}
    assert str(by_doc[doc].actor_id) == admin.user and str(by_doc[other].actor_id) == o.owner.user
    assert by_doc[doc].metadata_ == {"previous_category": None, "new_category": "otro", "pending_request_id": None}
    assert by_doc[other].metadata_["new_category"] == "invoice"
    # The admin decided: "otro" is under no flow, so a member changes it freely again; "invoice" is under the
    # invoice flow, so a member may not.
    assert _patch_category(o, doc, member.headers, "nota").status_code == 200
    assert _patch_category(o, other, member.headers, "nota").json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"


def test_without_category_flows_a_member_still_picks_the_category(client: Any, register: Any) -> None:
    """(d) Without an active flow for a specific category in the document's project, a member still sets the
    category of an uncategorized document, and the one-step approval is unchanged. Flows of another
    project, paused flows and other organizations' flows do not count."""
    o = Org(client, register)
    member = o.member("miembro")
    key = _api_key(o, ["documents:read", "documents:write"])
    doc, _ = _uploaded(o)
    assert _patch_category(o, doc, member.headers, "otro").status_code == 200

    elsewhere = o.owner.project("p2")
    o.made([MEMBER_STEP], name="Facturas p2", applies_to="invoice", project_id=elsewhere)
    o.made([MEMBER_STEP], name="Facturas pausado", applies_to="invoice", active=False)
    stranger = Org(client, register, "otra-organizacion")
    stranger.made([MEMBER_STEP], name="Facturas ajenas", applies_to="invoice")
    second, _ = _uploaded(o)
    assert _review_category(o, second, key, "nota").status_code == 200
    third, _ = _uploaded(o)
    assert _patch_category(o, third, member.headers, "").status_code == 200

    # A processed document with no category and no category flow: one-step approval as before.
    with SessionLocal() as db:
        assert approvals.category_unsettled(db, uuid.UUID(o.org), db.get(Document, uuid.UUID(second))) is False  # type: ignore[arg-type]
    plain = o.document()
    with SessionLocal.begin() as db:
        db.execute(update(Document).where(Document.id == uuid.UUID(plain)).values(category=None, category_source=None))
    assert _review_approve(o, plain, member.headers).status_code == 200
    # The other organization's documents are not reachable by passing their ids.
    foreign, _ = _uploaded(stranger)
    assert _patch_category(o, foreign, member.headers, "otro").status_code == 404
    assert client.patch(
        f"/api/v1/documents/{foreign}/metadata?organization_id={stranger.org}", json={"category": "otro"},
        headers=member.headers,
    ).status_code in (403, 404)
    assert _category(foreign) is None


# ------------------------------------------- a new version replaces the content (#255 ca167a1, QA)


def _upload_as(o: Org, headers: dict[str, str], filename: str) -> tuple[str, str]:
    """A synthetic document uploaded to the first project by ``headers`` (a member or a key)."""
    response = o.client.post(
        f"/api/v1/documents?organization_id={o.org}&project_id={o.project}",
        files={"file": (filename, make_pdf(1), "application/pdf")}, headers=headers,
    )
    assert response.status_code == 202, response.text
    return str(response.json()["document_id"]), str(response.json()["job_id"])


def _new_version(o: Org, doc: str, headers: dict[str, str], filename: str = "factura-sintetica.pdf") -> Any:
    return o.client.post(
        f"/api/v1/documents/{doc}/versions?organization_id={o.org}",
        files={"file": (filename, make_pdf(1), "application/pdf")}, headers=headers,
    )


def _source(doc: str) -> tuple[str | None, str | None, bool]:
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None
        return row.category, row.category_source, bool(row.category_needs_review)


def _innocuous_rule(o: Org) -> None:
    """Synthetic organization rule: a file named "nota-sintetica" is classified as "otro" (no flow)."""
    rule = o.client.post(
        f"/api/v1/classification/rules?organization_id={o.org}",
        json={"category": "otro", "label": "Nota (sintética)", "keywords": ["nota-sintetica"], "min_hits": 1},
        headers=o.owner.headers,
    )
    assert rule.status_code == 201, rule.text


@pytest.mark.parametrize("caller", ["member", "key"])
def test_a_new_version_lets_go_of_a_category_chosen_for_the_previous_content(
    client: Any, register: Any, caller: str
) -> None:
    """QA #255 ca167a1: a member (or a key) uploaded an innocuous file the classifier left as "otro", fixed
    "otro" by hand (free: no flow for it), uploaded an invoice as a new version, and processing kept the
    manual "otro": review/approve signed the invoice off with one sign-off. Now the new version lets go of
    the manual category and the classifier puts the invoice under the invoice flow."""
    o = Org(client, register)
    headers = o.member("miembro").headers if caller == "member" else _api_key(o, ["documents:read", "documents:write"])
    strict = o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    _innocuous_rule(o)
    doc, job = _upload_as(o, headers, "nota-sintetica.pdf")
    worker.process_document.run(job)  # type: ignore[attr-defined]
    assert _source(doc) == ("otro", classification.SOURCE_ORG_RULE, False)

    # (2) "otro" is under no flow: the caller may fix it by hand, and it becomes manual.
    fixed = _patch_category(o, doc, headers, "otro")
    assert fixed.status_code == 200 and fixed.json()["category_source"] == "manual"
    # Reprocessing the same content (also with another schema) keeps the person's choice: it was chosen for
    # this very content, and the classifier still says "otro" for it.
    reprocess = client.post(f"/api/v1/documents/{doc}/process?organization_id={o.org}", headers=headers)
    assert reprocess.status_code == 202, reprocess.text
    worker.process_document.run(reprocess.json()["job_id"])  # type: ignore[attr-defined]
    assert _source(doc) == ("otro", "manual", False)

    # (3) A new version that is an invoice: the manual category is let go at once.
    version = _new_version(o, doc, headers)
    assert version.status_code == 202, version.text
    assert version.json()["category_released"] is True
    assert _source(doc) == (None, None, False)
    # Until processing classifies the new content, nobody signs it off in one step and the caller cannot
    # pick the category again.
    pending = _review_approve(o, doc, headers)
    assert pending.status_code == 409 and pending.json()["detail"] == "APPROVAL_CATEGORY_REQUIRED"
    again = _patch_category(o, doc, headers, "otro")
    assert again.status_code == 409 and again.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"

    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    category, source, _ = _source(doc)
    assert category == "invoice" and source in classification.AUTOMATIC_SOURCES
    # (4) The one-step sign-off is closed: the invoice flow applies, with its two steps.
    o.confirm(doc)
    for approver in (headers, o.owner.headers):
        refused = _review_approve(o, doc, approver)
        assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _run_latest(doc).reviewed_at is None
    assert "extraction.approve" not in _actions(o.org)
    req = o.opened(doc)
    assert req["workflow_id"] == strict["id"] and len(req["steps"]) == 2

    rows = _audit_rows(o.org, "document.category_released_for_new_version")
    assert len(rows) == 1 and rows[0].target_id == doc
    meta = rows[0].metadata_
    assert meta["previous_category"] == "otro" and meta["previous_source"] == "manual"
    assert meta["admin_override_audit_id"] is None and meta["pending_request_id"] is None
    if caller == "member":
        assert rows[0].actor_id is not None and meta["api_key_id"] is None
    else:
        assert rows[0].actor_id is None and meta["api_key_id"]


def _run_latest(document_id: str) -> ExtractionRun:
    with SessionLocal() as db:
        run = db.scalars(
            select(ExtractionRun)
            .where(ExtractionRun.document_id == uuid.UUID(document_id))
            .order_by(ExtractionRun.created_at.desc())
        ).first()
        assert run is not None
        return run


def test_without_category_flows_a_new_version_keeps_the_manual_category(client: Any, register: Any) -> None:
    """Regression: with no active flow for a specific category in the document's project (none at all, one
    of another project, a paused one, another organization's), a new version keeps the person's choice."""
    o = Org(client, register)
    member = o.member("miembro")
    elsewhere = o.owner.project("p2")
    o.made([MEMBER_STEP], name="Facturas p2", applies_to="invoice", project_id=elsewhere)
    o.made([MEMBER_STEP], name="Facturas pausado", applies_to="invoice", active=False)
    Org(client, register, "otra-organizacion").made([MEMBER_STEP], name="Facturas ajenas", applies_to="invoice")
    _innocuous_rule(o)
    doc, job = _upload_as(o, member.headers, "nota-sintetica.pdf")
    worker.process_document.run(job)  # type: ignore[attr-defined]
    assert _patch_category(o, doc, member.headers, "otro").status_code == 200

    version = _new_version(o, doc, member.headers)
    assert version.status_code == 202 and version.json()["category_released"] is False
    assert _source(doc) == ("otro", "manual", False)
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    assert _source(doc) == ("otro", "manual", False)
    o.confirm(doc)
    assert _review_approve(o, doc, member.headers).status_code == 200
    assert _audit_rows(o.org, "document.category_released_for_new_version") == []
    # Once a flow for a specific category exists, an automatic category is let go too (QA #255 3067b0b).
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None
        row.category, row.category_source = "otro", classification.SOURCE_BUILTIN
        o.made([MEMBER_STEP], name="Facturas", applies_to="invoice")
        assert approvals.release_category_for_new_content(
            db, uuid.UUID(o.org), row, actor_id=None, api_key_id=None
        ) is True
        assert row.category is None
        db.rollback()


def test_a_category_an_admin_set_is_also_let_go_and_audited(client: Any, register: Any) -> None:
    """An admin's override was a decision about the previous content: a new version lets it go too, and the
    release is audited with the override that set it."""
    o = Org(client, register)
    member = o.member("miembro")
    admin = o.person("administradora", Role.admin)
    strict = o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    doc = o.document()
    assert _category(doc) == "invoice"
    changed = _patch_category(o, doc, admin.headers, "otro")
    assert changed.status_code == 200 and changed.json()["category_source"] == "manual"
    override = _audit_rows(o.org, "document.category_override_under_approval")
    assert len(override) == 1

    version = _new_version(o, doc, member.headers)
    assert version.status_code == 202 and version.json()["category_released"] is True
    rows = _audit_rows(o.org, "document.category_released_for_new_version")
    assert len(rows) == 1 and str(rows[0].actor_id) == member.user and rows[0].target_id == doc
    assert rows[0].metadata_ == {
        "previous_category": "otro",
        "previous_source": "manual",
        "admin_override_audit_id": str(override[0].id),
        "pending_request_id": None,
        "api_key_id": None,
    }
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    assert _category(doc) == "invoice"
    o.confirm(doc)
    assert _review_approve(o, doc, admin.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert o.opened(doc, member)["workflow_id"] == strict["id"]


def test_a_new_version_under_a_pending_request(client: Any, register: Any) -> None:
    """With a request pending, the category is let go and the request is cancelled by the upload itself
    (seguridad #255): it can no longer be decided, and once the new content is classified the document goes
    to the flow of its new category (no one-step approval)."""
    o = Org(client, register)
    requester, approver = o.member("solicitante"), o.member("aprobador")
    admin = o.person("administradora", Role.admin)
    o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    doc = o.document()
    req = o.opened(doc, requester)
    assert _patch_category(o, doc, admin.headers, "otro").status_code == 200

    version = _new_version(o, doc, requester.headers)
    assert version.status_code == 202 and version.json()["category_released"] is True
    assert version.json()["approval_request_cancelled"] == req["id"]
    rows = _audit_rows(o.org, "document.category_released_for_new_version")
    assert len(rows) == 1 and rows[0].metadata_["pending_request_id"] == req["id"]
    assert o.get(req["id"]).json()["status"] == "cancelled"
    closed = o.decide(req["id"], approver, 0)
    assert closed.status_code == 409 and closed.json()["detail"] == "APPROVAL_CLOSED"

    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    category, source, _ = _source(doc)
    assert category == "invoice" and source in classification.AUTOMATIC_SOURCES
    for headers in (requester.headers, o.owner.headers):
        response = _review_approve(o, doc, headers)
        assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _patch_category(o, doc, requester.headers, "otro").json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    assert _run_latest(doc).reviewed_at is None


def test_a_new_version_of_another_organizations_document_is_refused(client: Any, register: Any) -> None:
    """Isolation: a member of another organization cannot upload a version (and release a category) of a
    document of this one, neither with its own organization id nor with this one's."""
    o = Org(client, register)
    member = o.member("miembro")
    o.made([MEMBER_STEP], name="Facturas", applies_to="invoice")
    _innocuous_rule(o)
    doc, job = _upload_as(o, member.headers, "nota-sintetica.pdf")
    worker.process_document.run(job)  # type: ignore[attr-defined]
    assert _patch_category(o, doc, member.headers, "otro").status_code == 200
    stranger = Org(client, register, "otra-organizacion")
    own = client.post(
        f"/api/v1/documents/{doc}/versions?organization_id={stranger.org}",
        files={"file": ("factura-sintetica.pdf", make_pdf(1), "application/pdf")}, headers=stranger.owner.headers,
    )
    assert own.status_code == 404
    theirs = client.post(
        f"/api/v1/documents/{doc}/versions?organization_id={o.org}",
        files={"file": ("factura-sintetica.pdf", make_pdf(1), "application/pdf")}, headers=stranger.owner.headers,
    )
    assert theirs.status_code in (403, 404)
    assert _source(doc) == ("otro", "manual", False)
    assert _audit_rows(o.org, "document.category_released_for_new_version") == []


def test_a_correction_under_a_pending_request_is_recorded_on_it(client: Any, register: Any) -> None:
    """A new value for a field while a request is pending is recorded on the request (who, which field) and
    returned to the caller; confirming the same value is not."""
    o = Org(client, register)
    o.made([MEMBER_STEP, MEMBER_STEP])
    key = _api_key(o, ["documents:read", "documents:write"])
    doc = o.document()
    req = o.opened(doc)
    field = next(
        f for f in client.get(f"/api/v1/documents/{doc}/extraction?organization_id={o.org}",
                              headers=o.owner.headers).json()["fields"]
        if f["name"] == "total_amount"
    )

    def patch(value: Any, headers: dict[str, str]) -> Any:
        return client.patch(
            f"/api/v1/extraction-fields/{field['id']}?organization_id={o.org}&reason=sintetico",
            content=json.dumps(value), headers={**headers, "Content-Type": "application/json"},
        )

    assert patch(15000, o.owner.headers).json()["approval_request_blocked"] is None  # same value: a confirmation
    assert _audit_rows(o.org, "approval_request.fields_changed") == []
    assert patch(16000, o.owner.headers).json()["approval_request_blocked"] == req["id"]
    assert patch(17000, key).json()["approval_request_blocked"] == req["id"]
    rows = sorted(_audit_rows(o.org, "approval_request.fields_changed"), key=lambda r: r.created_at)
    assert [r.target_id for r in rows] == [req["id"], req["id"]]
    assert str(rows[0].actor_id) == o.owner.user and rows[0].metadata_["api_key_id"] is None
    assert rows[0].metadata_["field_name"] == "total_amount" and rows[0].metadata_["document_id"] == doc
    assert rows[1].actor_id is None and rows[1].metadata_["api_key_id"]
    client.post(f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=o.owner.headers)
    assert patch(18000, o.owner.headers).json()["approval_request_blocked"] is None


def test_automatic_classification_never_moves_a_document_out_of_its_flow(client: Any, register: Any) -> None:
    """Reclassification and reprocessing keep the category of a document under a flow; a pending request
    is neither cancelled nor dropped. A document no flow applies to is classified as before."""
    o = Org(client, register)
    o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    doc = o.document()
    req = o.opened(doc)
    # Synthetic organization rule: the fake OCR text names the customer, so it now classifies as "cliente".
    rule = client.post(
        f"/api/v1/classification/rules?organization_id={o.org}",
        json={"category": "cliente", "label": "Cliente (sintético)", "keywords": ["juan pérez"], "min_hits": 1},
        headers=o.owner.headers,
    )
    assert rule.status_code == 201, rule.text

    bulk = client.post(f"/api/v1/classification/reclassify?organization_id={o.org}", json={}, headers=o.owner.headers)
    assert bulk.status_code == 200 and bulk.json()["skipped_approval_flow"] == 1 and bulk.json()["changed"] == 0
    assert _category(doc) == "invoice"

    job = client.post(f"/api/v1/documents/{doc}/process?organization_id={o.org}", headers=o.owner.headers)
    assert job.status_code == 202, job.text
    worker.process_document.run(job.json()["job_id"])  # type: ignore[attr-defined]
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None and row.category == "invoice" and row.category_needs_review is True
    kept = _audit_rows(o.org, "document.category_kept_for_approval")
    assert len(kept) == 1
    assert kept[0].metadata_ == {"kept_category": "invoice", "suggested_category": "cliente"}
    pending = o.get(req["id"]).json()
    assert pending["status"] == "pending"
    assert _review_approve(o, doc, o.owner.headers).json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"

    # With the request closed, the flow that applies still keeps the category.
    client.post(f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=o.owner.headers)
    bulk = client.post(f"/api/v1/classification/reclassify?organization_id={o.org}", json={}, headers=o.owner.headers)
    assert bulk.json()["skipped_approval_flow"] == 1 and _category(doc) == "invoice"

    # A document no flow applies to is reclassified as before.
    client.patch(f"/api/v1/approvals/workflows/{req['workflow_id']}?organization_id={o.org}",
                 json={"active": False}, headers=o.owner.headers)
    bulk = client.post(f"/api/v1/classification/reclassify?organization_id={o.org}", json={}, headers=o.owner.headers)
    assert bulk.json()["skipped_approval_flow"] == 0 and _category(doc) == "cliente"


def test_automatic_category_rules(client: Any, register: Any) -> None:
    """automatic_category_blocked: the same flow in charge, or a first flow, lets the change through."""
    o = Org(client, register)
    o.made([MEMBER_STEP], name="General")  # "any": applies whatever the category
    doc = o.document()
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None
        org = uuid.UUID(o.org)
        assert approvals.automatic_category_blocked(db, org, row, "invoice") is False  # unchanged
        assert approvals.automatic_category_blocked(db, org, row, "cliente") is False  # still "General"
    o.made([MEMBER_STEP], name="Clientes", applies_to="cliente")
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None
        assert approvals.automatic_category_blocked(db, uuid.UUID(o.org), row, "cliente") is True
    other = o.document()
    with SessionLocal.begin() as db:
        db.execute(update(ApprovalWorkflow).where(ApprovalWorkflow.organization_id == uuid.UUID(o.org))
                   .values(active=False))
    o.made([MEMBER_STEP], name="Facturas", applies_to="invoice")
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(other))
        assert row is not None
        row.category = "nota"
        # Not under a flow yet: bringing it under the invoice flow goes ahead.
        assert approvals.automatic_category_blocked(db, uuid.UUID(o.org), row, "invoice") is False
        row.category = "invoice"
        assert approvals.automatic_category_blocked(db, uuid.UUID(o.org), row, "nota") is True
        # The first classification (no category yet) decides the flow: never blocked without a request.
        row.category = None
        assert approvals.automatic_category_blocked(db, uuid.UUID(o.org), row, "nota") is False


def test_a_correction_after_opening_blocks_approval(client: Any, register: Any) -> None:
    """QA/Seguridad #255: a field corrected after the request opened is 409 APPROVAL_FIELDS_CHANGED, like
    a new run; confirming a flagged field (same value) is not a correction."""
    o = Org(client, register)
    a, b = o.member("ana"), o.member("beto")
    o.made([MEMBER_STEP, MEMBER_STEP])
    doc = o.document(confirm=False)
    req = o.opened(doc)
    assert o.decide(req["id"], a, 0).status_code == 200
    o.confirm(doc)  # the flagged field verified with the value it had: still the same values
    assert o.decide(req["id"], b, 1).json()["status"] == "approved"

    other = o.document()
    second = o.opened(other)
    assert o.decide(second["id"], a, 0).status_code == 200
    field = next(
        f for f in client.get(f"/api/v1/documents/{other}/extraction?organization_id={o.org}",
                              headers=o.owner.headers).json()["fields"]
        if f["name"] == "total_amount"
    )
    corrected = client.patch(
        f"/api/v1/extraction-fields/{field['id']}?organization_id={o.org}&reason=monto-sintetico",
        content=json.dumps(16000), headers={**o.owner.headers, "Content-Type": "application/json"},
    )
    assert corrected.status_code == 200 and corrected.json()["changed"] is True
    blocked = o.decide(second["id"], b, 1)
    assert blocked.status_code == 409 and blocked.json()["detail"] == "APPROVAL_FIELDS_CHANGED"
    assert len(_decisions(second["id"])) == 1 and _run(other).reviewed_at is None
    # Rejecting is still possible; a request opened after the correction is approved normally.
    assert o.decide(second["id"], b, 1, "reject").json()["status"] == "rejected"
    fresh = o.opened(other)
    assert o.decide(fresh["id"], a, 0).status_code == 200
    assert o.decide(fresh["id"], b, 1).json()["status"] == "approved"


def test_a_request_signs_off_only_the_run_it_was_opened_on(client: Any, register: Any) -> None:
    o = Org(client, register)
    a, b = o.member("ana"), o.member("beto")
    o.made([MEMBER_STEP, MEMBER_STEP])
    doc = o.document()
    req = o.opened(doc)
    old = _run(doc)
    assert o.decide(req["id"], a, 0).status_code == 200
    # The document was reprocessed meanwhile (synthetic newer completed run).
    with SessionLocal.begin() as db:
        newer = ExtractionRun(
            organization_id=old.organization_id, document_id=old.document_id, provider="mock",
            status=RunStatus.completed, result={}, validation_issues=[],
            created_at=old.created_at + timedelta(minutes=1),
        )
        db.add(newer)
    stale = o.decide(req["id"], b, 1)
    assert stale.status_code == 409 and stale.json()["detail"] == "APPROVAL_RUN_CHANGED"
    assert len(_decisions(req["id"])) == 1
    with SessionLocal() as db:
        assert all(r.reviewed_at is None for r in db.scalars(select(ExtractionRun)).all())
    # Rejecting a stale request is still possible; reopening picks the new run.
    assert o.decide(req["id"], b, 1, "reject").json()["status"] == "rejected"
    fresh = o.opened(doc)
    assert fresh["extraction_run_id"] == str(newer.id)
    assert o.decide(fresh["id"], a, 0).status_code == 200
    assert o.decide(fresh["id"], b, 1).json()["status"] == "approved"
    with SessionLocal() as db:
        signed = db.get(ExtractionRun, newer.id)
        assert signed is not None and signed.reviewed_at is not None
        stale_run = db.get(ExtractionRun, old.id)
        assert stale_run is not None and stale_run.reviewed_at is None


def test_no_extraction_run_means_no_request_and_a_lost_run_blocks_approval(client: Any, register: Any) -> None:
    o = Org(client, register)
    a = o.member("ana")
    o.made([MEMBER_STEP])
    unprocessed = o.owner.upload(o.project, make_pdf(1), "sin-procesar-sintetico.pdf").json()["document_id"]
    response = o.open(unprocessed)
    assert response.status_code == 409 and response.json()["detail"] == "EXTRACTION_NOT_FOUND"
    # A request whose run disappeared (the foreign key sets it null) cannot be approved.
    req = o.opened(o.document())
    with SessionLocal.begin() as db:
        db.execute(update(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(req["id"]))
                   .values(extraction_run_id=None))
    lost = o.decide(req["id"], a, 0)
    assert lost.status_code == 409 and lost.json()["detail"] == "APPROVAL_RUN_CHANGED"
    assert _decisions(req["id"]) == []


def test_each_step_is_decided_by_a_different_person(client: Any, register: Any) -> None:
    o = Org(client, register)
    a, b = o.member("ana"), o.member("beto")
    boss = o.person("jefa", Role.admin)
    o.made([MEMBER_STEP, MEMBER_STEP, ADMIN_STEP])
    req = o.opened(o.document())
    assert o.decide(req["id"], a, 0).json()["current_step"] == 1
    # a approved step 0: a does not decide step 1, and is not asked to.
    for decision in ("approve", "reject"):
        same = o.decide(req["id"], a, 1, decision)
        assert same.status_code == 403 and same.json()["detail"] == "APPROVAL_SAME_PERSON"
    assert o.get(req["id"], a).json()["can_decide"] is False
    assert o.listing(a, "&awaiting_me=true")["items"] == []
    assert [r["id"] for r in o.listing(b, "&awaiting_me=true")["items"]] == [req["id"]]
    assert o.decide(req["id"], b, 1).json()["current_step"] == 2
    # An admin who approved a member step does not decide the admin step either.
    second = o.opened(o.document())
    assert o.decide(second["id"], boss, 0).status_code == 200
    assert o.decide(second["id"], boss, 1).json()["detail"] == "APPROVAL_SAME_PERSON"
    assert o.decide(second["id"], b, 1).status_code == 200
    assert o.decide(second["id"], boss, 2).json()["detail"] == "APPROVAL_SAME_PERSON"
    # The boss's inbox keeps the request where the boss approved nothing before, not the other one.
    assert [r["id"] for r in o.listing(boss, "&awaiting_me=true")["items"]] == [req["id"]]
    assert o.decide(req["id"], boss, 2).json()["status"] == "approved"
    assert approvals.already_involved([(0, "approve")], 1) is True
    assert approvals.already_involved([(0, "reject")], 1) is False
    assert approvals.already_involved([(1, "approve")], 1) is True
    assert approvals.already_involved([(2, "approve")], 1) is False


# ------------------------------------------------------------------------------- flow administration


@pytest.mark.parametrize(
    "steps",
    [
        [],
        [MEMBER_STEP] * 7,
        [{**MEMBER_STEP, "required_approvals": 6}],
        [{**MEMBER_STEP, "required_approvals": 0}],
        [{"name": "x", "required_approvals": 1}],
        [{**MEMBER_STEP, "user_ids": [str(uuid.uuid4())]}],
        [{**MEMBER_STEP, "min_role": "owner"}],
        [{**MEMBER_STEP, "name": " "}],
        [{**MEMBER_STEP, "extra": 1}],
    ],
)
def test_invalid_steps_are_refused(client: Any, register: Any, steps: list[dict[str, Any]]) -> None:
    o = Org(client, register)
    response = o.workflow(steps)
    assert response.status_code == 422, response.text


def test_user_ids_must_be_members_who_can_decide(client: Any, register: Any) -> None:
    o = Org(client, register)
    member = o.member("ana")
    viewer = o.person("lector", Role.viewer)
    outsider = register("fuera")
    outsider_id = client.get("/api/v1/auth/me", headers=outsider.headers).json()["id"]
    for ids in ([outsider_id], [viewer.user], [member.user, member.user], ["no-es-un-id"]):
        response = o.workflow([{"name": "x", "user_ids": ids, "required_approvals": 1}])
        assert response.status_code == 422, ids
    two_needed = o.workflow([{"name": "x", "user_ids": [member.user], "required_approvals": 2}])
    assert two_needed.status_code == 422
    assert o.workflow([{"name": "x", "user_ids": [member.user], "required_approvals": 1}]).status_code == 201
    assert o.workflow([MEMBER_STEP], applies_to="no vale!").status_code == 422


def test_the_same_person_in_two_steps_is_refused(client: Any, register: Any) -> None:
    """QA/Seguridad #255: each step needs a different person, so a flow naming the same user_id in two
    steps could never be completed: 422 on create and on update."""
    o = Org(client, register)
    ana, beto = o.member("ana"), o.member("beto")
    twice = [
        {"name": "Área", "user_ids": [ana.user, beto.user], "required_approvals": 1},
        {"name": "Gerencia", "user_ids": [ana.user], "required_approvals": 1},
    ]
    response = o.workflow(twice)
    assert response.status_code == 422, response.text
    errors = response.json()["detail"]["errors"]
    assert response.json()["detail"]["code"] == "APPROVAL_WORKFLOW_INVALID"
    assert len(errors) == 1 and errors[0].startswith("steps[1].user_ids") and ana.user in errors[0]
    flow = o.made([{"name": "Área", "user_ids": [ana.user], "required_approvals": 1},
                   {"name": "Gerencia", "user_ids": [beto.user], "required_approvals": 1}])
    patched = client.patch(f"/api/v1/approvals/workflows/{flow['id']}?organization_id={o.org}",
                           json={"steps": twice}, headers=o.owner.headers)
    assert patched.status_code == 422
    with pytest.raises(approvals.InvalidWorkflow):
        approvals.validate_steps(twice)
    # A role step next to a named step is fine (roles are not people).
    assert o.workflow([MEMBER_STEP, {"name": "x", "user_ids": [ana.user], "required_approvals": 1}]).status_code == 201


def test_only_admins_write_flows_and_members_read_the_visible_ones(client: Any, register: Any) -> None:
    o = Org(client, register)
    member = o.member("ana")
    hidden_project = o.owner.project("secreto")
    assert o.workflow([MEMBER_STEP], headers=member.headers).status_code == 403
    flow = o.made([MEMBER_STEP])
    o.made([MEMBER_STEP], project_id=hidden_project, name="Proyecto oculto")
    base = f"/api/v1/approvals/workflows/{flow['id']}?organization_id={o.org}"
    assert client.patch(base, json={"active": False}, headers=member.headers).status_code == 403
    assert client.delete(base, headers=member.headers).status_code == 403
    seen = client.get(f"/api/v1/approvals/workflows?organization_id={o.org}", headers=member.headers).json()
    assert [w["id"] for w in seen] == [flow["id"]]
    assert len(client.get(f"/api/v1/approvals/workflows?organization_id={o.org}", headers=o.owner.headers).json()) == 2
    assert "approval_workflow.create" in _actions(o.org)


def test_a_flow_with_an_open_request_cannot_be_deleted(client: Any, register: Any) -> None:
    o = Org(client, register)
    flow = o.made([MEMBER_STEP])
    req = o.opened(o.document())
    base = f"/api/v1/approvals/workflows/{flow['id']}?organization_id={o.org}"
    blocked = client.delete(base, headers=o.owner.headers)
    assert blocked.status_code == 409 and blocked.json()["detail"] == "APPROVAL_WORKFLOW_IN_USE"
    client.post(f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=o.owner.headers)
    assert client.delete(base, headers=o.owner.headers).status_code == 204
    kept = o.get(req["id"]).json()
    assert kept["workflow_id"] is None and kept["steps"] == [{**MEMBER_STEP, "user_ids": None}]
    assert client.delete(base, headers=o.owner.headers).status_code == 404
    assert client.patch(
        f"/api/v1/approvals/workflows/no-uuid?organization_id={o.org}", json={}, headers=o.owner.headers
    ).status_code == 404


def test_at_most_fifty_flows(client: Any, register: Any) -> None:
    o = Org(client, register)
    with SessionLocal.begin() as db:
        for i in range(approvals.MAX_WORKFLOWS_PER_ORG):
            db.add(ApprovalWorkflow(organization_id=uuid.UUID(o.org), name=f"f{i}", applies_to="any",
                                    steps=[{**MEMBER_STEP, "user_ids": None}]))
    response = o.workflow([MEMBER_STEP])
    assert response.status_code == 409 and response.json()["detail"] == "APPROVAL_WORKFLOW_LIMIT"


# --------------------------------------------------------------------------------- isolation, access


def test_two_organizations_never_see_each_other(client: Any, register: Any) -> None:
    victim = Org(client, register, "victima")
    approver = victim.member("aprobador")
    flow = victim.made([MEMBER_STEP])
    doc = victim.document()
    req = victim.opened(doc)
    attacker = Org(client, register, "atacante")
    attacker.made([MEMBER_STEP])
    own_doc = attacker.document()
    own_req = attacker.opened(own_doc)
    a = attacker.owner
    # Naming the victim's organization: refused before any id is looked up.
    for method, path, body in (
        ("GET", "/api/v1/approvals/workflows", None),
        ("GET", "/api/v1/approvals/requests", None),
        ("GET", f"/api/v1/approvals/requests/{req['id']}", None),
        ("POST", f"/api/v1/approvals/requests/{req['id']}/decide", {"step": 0, "decision": "approve"}),
        ("POST", f"/api/v1/approvals/requests/{req['id']}/cancel", None),
        ("POST", "/api/v1/approvals/requests", {"document_id": doc}),
        ("PATCH", f"/api/v1/approvals/workflows/{flow['id']}", {"active": False}),
        ("DELETE", f"/api/v1/approvals/workflows/{flow['id']}", None),
    ):
        response = client.request(method, f"{path}?organization_id={victim.org}", json=body, headers=a.headers)
        assert response.status_code == 403, (method, path, response.text)
    # Naming the victim's ids through the attacker's own organization: 404, nothing leaks.
    for method, path, body in (
        ("GET", f"/api/v1/approvals/requests/{req['id']}", None),
        ("POST", f"/api/v1/approvals/requests/{req['id']}/decide", {"step": 0, "decision": "reject"}),
        ("POST", f"/api/v1/approvals/requests/{req['id']}/cancel", None),
        ("POST", "/api/v1/approvals/requests", {"document_id": doc}),
        ("POST", "/api/v1/approvals/requests", {"document_id": own_doc, "workflow_id": flow["id"]}),
        ("PATCH", f"/api/v1/approvals/workflows/{flow['id']}", {"active": False}),
        ("DELETE", f"/api/v1/approvals/workflows/{flow['id']}", None),
    ):
        response = client.request(method, f"{path}?organization_id={attacker.org}", json=body, headers=a.headers)
        assert response.status_code == 404, (method, path, response.text)
        assert doc not in response.text and victim.owner.email not in response.text
    listing = attacker.listing(query="")
    assert [r["id"] for r in listing["items"]] == [own_req["id"]]
    flows = client.get(f"/api/v1/approvals/workflows?organization_id={attacker.org}", headers=a.headers).json()
    assert flow["id"] not in {w["id"] for w in flows}
    # A person of the victim's organization cannot be named in the attacker's flow.
    assert attacker.workflow([{"name": "x", "user_ids": [approver.user], "required_approvals": 1}]).status_code == 422
    # The victim's request is untouched.
    state = victim.get(req["id"]).json()
    assert state["status"] == "pending" and state["decisions"] == []
    with SessionLocal() as db:
        assert db.get(ApprovalWorkflow, uuid.UUID(flow["id"])) is not None


def test_a_project_the_caller_cannot_see_stays_invisible(client: Any, register: Any) -> None:
    o = Org(client, register)
    hidden = o.owner.project("oculto")
    outsider = o.member("sin-acceso")  # write access to p1 only
    o.made([MEMBER_STEP])
    hidden_doc = o.document(hidden)
    req = o.opened(hidden_doc)
    assert o.get(req["id"], outsider).status_code == 404
    assert o.decide(req["id"], outsider, 0).status_code == 404
    assert client.post(
        f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=outsider.headers
    ).status_code == 404
    assert o.listing(outsider)["items"] == [] and o.listing(outsider, "&awaiting_me=true")["items"] == []
    assert o.open(hidden_doc, outsider).status_code == 404
    # A deleted document hides its requests too.
    with SessionLocal.begin() as db:
        db.execute(update(Document).where(Document.id == uuid.UUID(hidden_doc)).values(deleted_at=Document.created_at))
    assert o.get(req["id"]).status_code == 404
    assert o.listing()["items"] == []


def test_purging_a_document_removes_its_requests(client: Any, register: Any) -> None:
    o = Org(client, register)
    a = o.member("ana")
    o.made([MEMBER_STEP, MEMBER_STEP])
    doc = o.document()
    req = o.opened(doc)
    o.decide(req["id"], a, 0)
    with SessionLocal.begin() as db:
        item = db.get(Document, uuid.UUID(doc))
        assert item is not None
        retention.hard_delete_document(db, item)
    with SessionLocal() as db:
        assert db.get(ApprovalRequest, uuid.UUID(req["id"])) is None
        assert db.scalars(select(ApprovalDecision)).all() == []


# ------------------------------------------------------------------------------------------ helpers


def test_rule_helpers() -> None:
    assert approvals.clean_text("  hola\u202e\x00 mundo\n ", 500) == "hola mundo"
    assert approvals.clean_text(None, 5) == "" and approvals.clean_text("x" * 10, 3) == "xxx"
    assert approvals.applies_to(" Invoice ") == "invoice" and approvals.applies_to("ANY") == "any"
    with pytest.raises(approvals.InvalidWorkflow):
        approvals.applies_to("a b")
    for bad in (None, "x", [1], [{"name": "a", "min_role": "member", "required_approvals": True}]):
        with pytest.raises(approvals.InvalidWorkflow):
            approvals.validate_steps(bad)
    uid = uuid.uuid4()
    member_step = {"min_role": "member", "user_ids": None}
    admin_step = {"min_role": "admin", "user_ids": None}
    named = {"min_role": None, "user_ids": [str(uid)]}
    assert approvals.may_decide(member_step, Role.member, uid)
    assert not approvals.may_decide(member_step, Role.viewer, uid)
    assert not approvals.may_decide(member_step, None, uid)
    assert approvals.may_decide(admin_step, Role.owner, uid) and not approvals.may_decide(admin_step, Role.member, uid)
    assert approvals.may_decide(named, Role.member, uid) and not approvals.may_decide(named, Role.admin, uuid.uuid4())
    assert approvals_router.MAX_INBOX_SCAN >= 100


# ---------------------------------------------------------------------------------------- migration


def test_alembic_0023_creates_and_drops_the_approval_tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import settings

    db_url = f"sqlite:///{(tmp_path / 'mig0023.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        eng = create_engine(db_url)
        Base.metadata.create_all(eng)
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.stamp(cfg, "0023_approval_workflows")
        command.downgrade(cfg, "0022_alert_rules")
        tables = set(inspect(create_engine(db_url)).get_table_names())
        assert not tables & {"approval_workflows", "approval_requests", "approval_decisions"}
        assert {"alert_rules", "documents", "extraction_runs"} <= tables
        command.upgrade(cfg, "head")
        insp = inspect(create_engine(db_url))
        assert {"approval_workflows", "approval_requests", "approval_decisions"} <= set(insp.get_table_names())
        for table in ("approval_workflows", "approval_requests", "approval_decisions"):
            assert "organization_id" in {c["name"] for c in insp.get_columns(table)}, table
        columns = {c["name"] for c in insp.get_columns("approval_requests")}
        assert {"workflow_id", "document_id", "extraction_run_id", "status", "current_step", "steps",
                "separation_of_duties", "created_by", "closed_at"} <= columns
        assert "uq_approval_decision_once" in {u["name"] for u in insp.get_unique_constraints("approval_decisions")}
        indexes = {i["name"]: i for i in insp.get_indexes("approval_requests")}
        assert indexes["uq_approval_requests_open_document"]["unique"]
        command.upgrade(cfg, "head")  # already there: a no-op
    finally:
        monkeypatch.undo()
        settings.cache_clear()


@pytest.mark.parametrize("caller", ["member", "key"])
def test_a_new_version_lets_go_of_an_automatic_category_too(client: Any, register: Any, caller: str) -> None:
    """QA #255 3067b0b: flows for "contract" (one step) and "invoice" (two). A member uploads a contract the
    classifier puts under "contract", then an invoice as its new version: the reprocess kept "contract"
    (moving to "invoice" changes flow) and the one-step contract flow signed the invoice off. Now the new
    version lets go of the automatic category too, and the reprocess classifies the invoice afresh."""
    o = Org(client, register)
    headers = o.member("miembro").headers if caller == "member" else _api_key(o, ["documents:read", "documents:write"])
    o.made([MEMBER_STEP], name="Contratos", applies_to="contract")
    strict = o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    rule = o.client.post(
        f"/api/v1/classification/rules?organization_id={o.org}",
        json={"category": "contract", "label": "Contrato (sintético)", "keywords": ["contrato-sintetico"],
              "min_hits": 1},
        headers=o.owner.headers,
    )
    assert rule.status_code == 201, rule.text
    doc, job = _upload_as(o, headers, "contrato-sintetico.pdf")
    worker.process_document.run(job)  # type: ignore[attr-defined]
    category, source, _ = _source(doc)
    assert category == "contract" and source in classification.AUTOMATIC_SOURCES

    version = _new_version(o, doc, headers)
    assert version.status_code == 202, version.text
    assert version.json()["category_released"] is True
    assert _source(doc)[0] is None
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    category, source, _ = _source(doc)
    assert category == "invoice" and source in classification.AUTOMATIC_SOURCES
    o.confirm(doc)
    refused = _review_approve(o, doc, headers)
    assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_WORKFLOW_REQUIRED"
    req = o.opened(doc)
    assert req["workflow_id"] == strict["id"] and len(req["steps"]) == 2
    rows = _audit_rows(o.org, "document.category_released_for_new_version")
    assert len(rows) == 1 and rows[0].metadata_["previous_category"] == "contract"


# --------------------------- a new version cancels the pending request (seguridad #255, version that fails)


def _contract_setup(o: Org) -> tuple[dict[str, Any], dict[str, Any]]:
    """Flows "Contratos" (one step) and "Facturas" (two steps), and a synthetic organization rule that puts a
    file named "contrato-sintetico" under "contract"."""
    contracts = o.made([MEMBER_STEP], name="Contratos", applies_to="contract")
    invoices = o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    rule = o.client.post(
        f"/api/v1/classification/rules?organization_id={o.org}",
        json={"category": "contract", "label": "Contrato (sintético)", "keywords": ["contrato-sintetico"],
              "min_hits": 1},
        headers=o.owner.headers,
    )
    assert rule.status_code == 201, rule.text
    return contracts, invoices


def _contract(o: Org) -> str:
    doc, job = _upload_as(o, o.owner.headers, "contrato-sintetico.pdf")
    worker.process_document.run(job)  # type: ignore[attr-defined]
    assert _category(doc) == "contract"
    o.confirm(doc)
    return doc


def _job_status(job_id: str) -> JobStatus:
    with SessionLocal() as db:
        job = db.get(ProcessingJob, uuid.UUID(job_id))
        assert job is not None
        return job.status


def _completed_rule(o: Org) -> str:
    """An automation on approval.completed: a cancellation must not fire it."""
    rule = o.client.post(
        f"/api/v1/automations/rules?organization_id={o.org}",
        json={"name": "Regla sintética", "event": "approval.completed", "conditions": [],
              "actions": [{"type": "add_tag", "tag": "aprobacion-cerrada"}]},
        headers=o.owner.headers,
    )
    assert rule.status_code == 201, rule.text
    return str(rule.json()["id"])


def _automation_runs(rule_id: str) -> list[AutomationRun]:
    with SessionLocal() as db:
        return list(db.scalars(select(AutomationRun).where(AutomationRun.rule_id == uuid.UUID(rule_id))).all())


@pytest.mark.parametrize("caller", ["member", "key"])
def test_a_version_that_fails_to_process_cancels_the_pending_request(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch, caller: str
) -> None:
    """Seguridad #255: a "contract" with a one-step request pending; a new version with a broken file fails to
    process, so no newer run appears. A colleague's vote approved the contract's data (200 approved) while the
    document already showed factura.pdf. Now the upload cancels the request (audited, with who uploaded it),
    no decision goes through and the extraction stays unapproved."""
    o = Org(client, register)
    requester, colleague = o.member("solicitante"), o.member("colega")
    uploader = requester.headers if caller == "member" else _api_key(o, ["documents:read", "documents:write"])
    contracts, _ = _contract_setup(o)
    automation = _completed_rule(o)
    doc = _contract(o)
    req = o.opened(doc, requester)
    assert req["workflow_id"] == contracts["id"] and len(req["steps"]) == 1

    def broken(*_: Any, **__: Any) -> Any:
        raise ProcessingError("DOCUMENT_INVALID")

    monkeypatch.setattr(worker, "_compute", broken)
    version = _new_version(o, doc, uploader, "factura.pdf")
    assert version.status_code == 202, version.text
    assert version.json()["approval_request_cancelled"] == req["id"]
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    assert _job_status(version.json()["job_id"]) == JobStatus.failed
    with SessionLocal() as db:
        row = db.get(Document, uuid.UUID(doc))
        assert row is not None and row.filename == "factura.pdf"

    detail = o.get(req["id"]).json()
    assert detail["status"] == "cancelled" and detail["closed_at"] and detail["decisions"] == []
    vote = o.decide(req["id"], colleague, 0)
    assert vote.status_code == 409 and vote.json()["detail"] == "APPROVAL_CLOSED"
    assert _decisions(req["id"]) == []
    assert _run_latest(doc).reviewed_at is None

    rows = _audit_rows(o.org, "approval_request.cancelled_by_new_version")
    assert len(rows) == 1 and rows[0].target_id == req["id"] and rows[0].target_type == "approval_request"
    meta = rows[0].metadata_
    assert meta["document_id"] == doc and meta["version"] == 2 and meta["step"] == 0
    if caller == "member":
        assert str(rows[0].actor_id) == requester.user and meta["api_key_id"] is None
    else:
        assert rows[0].actor_id is None and meta["api_key_id"]
    # A cancellation is not an approval.completed event (only approved or rejected are).
    assert _automation_runs(automation) == []

    # Second guard: even if the request were pending again (put back by hand), nobody decides on content the
    # approvers did not see.
    with SessionLocal.begin() as db:
        db.execute(update(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(req["id"]))
                   .values(status="pending", closed_at=None))
    for decision in ("approve", "reject"):
        again = o.decide(req["id"], colleague, 0, decision)
        assert again.status_code == 409 and again.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    assert _decisions(req["id"]) == [] and _run_latest(doc).reviewed_at is None
    assert "extraction.approve" not in _actions(o.org)


def test_a_version_that_processes_cancels_the_request_and_a_new_one_uses_the_new_flow(
    client: Any, register: Any
) -> None:
    """A new version that processes fine: the old request (contract flow) is cancelled at upload, and a new
    request uses the flow of the new content's category (invoice, two steps) and signs off the new run."""
    o = Org(client, register)
    requester, analyst = o.member("solicitante"), o.member("analista")
    manager = o.person("gerente", Role.admin)
    contracts, invoices = _contract_setup(o)
    automation = _completed_rule(o)
    doc = _contract(o)
    old = o.opened(doc, requester)
    assert old["workflow_id"] == contracts["id"]

    version = _new_version(o, doc, requester.headers, "factura-sintetica.pdf")
    assert version.status_code == 202 and version.json()["approval_request_cancelled"] == old["id"]
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    assert _job_status(version.json()["job_id"]) == JobStatus.completed
    assert _category(doc) == "invoice"
    assert o.get(old["id"]).json()["status"] == "cancelled"
    assert o.decide(old["id"], analyst, 0).json()["detail"] == "APPROVAL_CLOSED"

    o.confirm(doc)
    new = o.opened(doc, requester)
    assert new["id"] != old["id"] and new["workflow_id"] == invoices["id"] and len(new["steps"]) == 2
    assert new["extraction_run_id"] == str(_run_latest(doc).id)
    assert o.decide(new["id"], analyst, 0).status_code == 200
    done = o.decide(new["id"], manager, 1)
    assert done.status_code == 200 and done.json()["status"] == "approved"
    assert _run_latest(doc).reviewed_at is not None
    # The new request's approval is an approval.completed; the old one's cancellation was not.
    assert len(_automation_runs(automation)) == 1
    assert len(_audit_rows(o.org, "approval_request.cancelled_by_new_version")) == 1


def test_decide_refuses_a_pending_request_with_a_later_version(client: Any, register: Any) -> None:
    """Second guard on its own: a request still pending although the document got a version after it was
    opened (recorded here by hand, as another path would) is 409 APPROVAL_CONTENT_CHANGED for approve and
    reject, records nothing and signs nothing off; cancelling it still works."""
    o = Org(client, register)
    requester, approver = o.member("solicitante"), o.member("aprobador")
    o.made([MEMBER_STEP])
    doc = o.document()
    req = o.opened(doc, requester)
    with SessionLocal.begin() as db:
        db.add(DocumentVersion(document_id=uuid.UUID(doc), version=2, storage_key="sintetico/version-2.pdf",
                               checksum="0" * 64))
    for decision in ("approve", "reject"):
        refused = o.decide(req["id"], approver, 0, decision)
        assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    assert o.get(req["id"]).json()["status"] == "pending"
    assert _decisions(req["id"]) == [] and _run(doc).reviewed_at is None
    with SessionLocal() as db:
        item = db.get(ApprovalRequest, uuid.UUID(req["id"]))
        assert item is not None and approvals.content_changed_since(db, item) is True
    cancelled = client.post(
        f"/api/v1/approvals/requests/{req['id']}/cancel?organization_id={o.org}", headers=requester.headers
    )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"


@pytest.mark.parametrize("caller", ["member", "key"])
def test_no_request_is_opened_on_the_previous_content_after_a_version_that_fails(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch, caller: str
) -> None:
    """QA #262: an organization with only an "any" flow (no category flow, so nothing about the category
    changes), a version that fails to process, then a new request. The newest completed run is still the
    previous content's, so the request would sign data the document no longer shows. Opening it is 409
    APPROVAL_CONTENT_CHANGED for a member and for an admin, nothing is stored; once a version processes, a
    request opens again on the new run and is approved."""
    o = Org(client, register)
    requester, approver = o.member("solicitante"), o.member("aprobador")
    uploader = requester.headers if caller == "member" else _api_key(o, ["documents:read", "documents:write"])
    flow = o.made([MEMBER_STEP])
    doc = o.document()
    old_run = _run_latest(doc).id

    def broken(*_: Any, **__: Any) -> Any:
        raise ProcessingError("DOCUMENT_INVALID")

    with monkeypatch.context() as patch:
        patch.setattr(worker, "_compute", broken)
        version = _new_version(o, doc, uploader, "factura-nueva.pdf")
        assert version.status_code == 202, version.text
        worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
        assert _job_status(version.json()["job_id"]) == JobStatus.failed
    assert _run_latest(doc).id == old_run
    with SessionLocal() as db:
        assert approvals.run_superseded(db, uuid.UUID(o.org), uuid.UUID(doc), old_run) is True

    for acct in (requester, o.owner):
        refused = o.open(doc, acct)
        assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    with SessionLocal() as db:
        assert not db.scalars(
            select(ApprovalRequest).where(ApprovalRequest.document_id == uuid.UUID(doc))
        ).all()
    assert "approval_request.create" not in _actions(o.org)

    fixed = _new_version(o, doc, uploader, "factura-corregida.pdf")
    assert fixed.status_code == 202, fixed.text
    worker.process_document.run(fixed.json()["job_id"])  # type: ignore[attr-defined]
    assert _job_status(fixed.json()["job_id"]) == JobStatus.completed
    new_run = _run_latest(doc).id
    assert new_run != old_run
    o.confirm(doc)
    req = o.opened(doc, requester)
    assert req["workflow_id"] == flow["id"] and req["extraction_run_id"] == str(new_run)
    done = o.decide(req["id"], approver, 0)
    assert done.status_code == 200 and done.json()["status"] == "approved"


def test_decide_refuses_a_request_whose_run_predates_a_version(client: Any, register: Any) -> None:
    """The guard at decision time also looks at the run: a request opened after a version, on a run made
    before it (put in place by hand, as a path that skipped the check would), is 409 APPROVAL_CONTENT_CHANGED
    for approve and reject, records nothing and signs nothing off."""
    o = Org(client, register)
    requester, approver = o.member("solicitante"), o.member("aprobador")
    o.made([MEMBER_STEP])
    doc = o.document()
    req = o.opened(doc, requester)
    with SessionLocal.begin() as db:
        item = db.get(ApprovalRequest, uuid.UUID(req["id"]))
        run = db.get(ExtractionRun, uuid.UUID(req["extraction_run_id"]))
        assert item is not None and run is not None
        between = run.created_at + timedelta(seconds=1)
        db.add(DocumentVersion(document_id=uuid.UUID(doc), version=2, storage_key="sintetico/version-2.pdf",
                               checksum="1" * 64, created_at=between))
        item.created_at = between + timedelta(seconds=1)
    for decision in ("approve", "reject"):
        refused = o.decide(req["id"], approver, 0, decision)
        assert refused.status_code == 409 and refused.json()["detail"] == "APPROVAL_CONTENT_CHANGED"
    assert _decisions(req["id"]) == [] and _run(doc).reviewed_at is None


def test_other_under_an_any_flow_a_new_version_goes_to_the_invoice_flow(client: Any, register: Any) -> None:
    """QA #255 41c12d4 (mejora 138): with an "any" flow and an invoice flow, a document fixed by hand as "otro"
    falls under the "any" flow. A new version that is an invoice lets go of "otro"; once processed, a request
    opens on the two-step invoice flow, not on the one-step "any" flow."""
    o = Org(client, register)
    member = o.member("miembro")
    general = o.made([MEMBER_STEP], name="General")
    strict = o.made([MEMBER_STEP, ADMIN_STEP], name="Facturas", applies_to="invoice")
    _innocuous_rule(o)
    doc, job = _upload_as(o, member.headers, "nota-sintetica.pdf")
    worker.process_document.run(job)  # type: ignore[attr-defined]
    assert _source(doc)[0] == "otro"
    o.confirm(doc)
    first = o.opened(doc, member)
    assert first["workflow_id"] == general["id"] and len(first["steps"]) == 1

    version = _new_version(o, doc, member.headers)
    assert version.status_code == 202, version.text
    assert version.json()["approval_request_cancelled"] == first["id"]
    assert version.json()["category_released"] is True and _source(doc)[0] is None
    assert _open_detail(o, doc, member) == "APPROVAL_CATEGORY_REQUIRED"
    worker.process_document.run(version.json()["job_id"])  # type: ignore[attr-defined]
    assert _source(doc)[0] == "invoice"
    o.confirm(doc)
    second = o.opened(doc, member)
    assert second["workflow_id"] == strict["id"] and len(second["steps"]) == 2


def test_a_request_left_behind_by_a_reprocess_is_replaced(client: Any, register: Any) -> None:
    """QA #257 (mejora 134): after reprocessing the same content the pending request signs a run that is no
    longer the newest, so it can never be approved, yet it blocked a new one (409 APPROVAL_ALREADY_PENDING).
    Opening a request now cancels it (audited as approval_request.cancelled_as_stale; its earlier approvals
    are not carried over) and opens one on the new run. A request that is still current keeps blocking."""
    o = Org(client, register)
    requester, first_approver, approver = o.member("solicitante"), o.member("primero"), o.member("aprobador")
    o.made([MEMBER_STEP, MEMBER_STEP])
    doc = o.document()
    old = o.opened(doc, requester)
    assert o.decide(old["id"], first_approver, 0).status_code == 200
    again = o.open(doc, requester)
    assert again.status_code == 409 and again.json()["detail"] == "APPROVAL_ALREADY_PENDING"

    reprocess = client.post(f"/api/v1/documents/{doc}/process?organization_id={o.org}", headers=requester.headers)
    assert reprocess.status_code == 202, reprocess.text
    worker.process_document.run(reprocess.json()["job_id"])  # type: ignore[attr-defined]
    stale = o.decide(old["id"], approver, 1)
    assert stale.status_code == 409 and stale.json()["detail"] == "APPROVAL_RUN_CHANGED"

    o.confirm(doc)
    new = o.opened(doc, requester)
    assert new["id"] != old["id"] and new["extraction_run_id"] == str(_run_latest(doc).id)
    assert new["current_step"] == 0
    assert o.get(old["id"]).json()["status"] == "cancelled"
    rows = _audit_rows(o.org, "approval_request.cancelled_as_stale")
    assert len(rows) == 1 and rows[0].target_id == old["id"] and str(rows[0].actor_id) == requester.user
    assert rows[0].metadata_["current_run_id"] == str(_run_latest(doc).id)
    blocked = o.open(doc, requester)
    assert blocked.status_code == 409 and blocked.json()["detail"] == "APPROVAL_ALREADY_PENDING"


def test_without_a_new_version_the_flow_is_unchanged(client: Any, register: Any) -> None:
    """Regression: the same file uploaded again (unchanged), a version of another document and another
    organization's attempt leave the request pending; it is approved as before."""
    o = Org(client, register)
    requester, approver = o.member("solicitante"), o.member("aprobador")
    o.made([MEMBER_STEP])
    content = make_pdf(1)
    upload = client.post(
        f"/api/v1/documents?organization_id={o.org}&project_id={o.project}",
        files={"file": ("factura-sintetica.pdf", content, "application/pdf")}, headers=o.owner.headers,
    )
    assert upload.status_code == 202, upload.text
    doc = str(upload.json()["document_id"])
    worker.process_document.run(upload.json()["job_id"])  # type: ignore[attr-defined]
    o.confirm(doc)
    other = o.document()
    req = o.opened(doc, requester)

    same = client.post(
        f"/api/v1/documents/{doc}/versions?organization_id={o.org}",
        files={"file": ("factura-sintetica.pdf", content, "application/pdf")}, headers=requester.headers,
    )
    assert same.status_code == 202 and same.json() == {"document_id": doc, "status": "unchanged"}
    sibling = _new_version(o, other, requester.headers)
    assert sibling.status_code == 202 and sibling.json()["approval_request_cancelled"] is None
    stranger = Org(client, register, "otra-organizacion")
    for org in (stranger.org, o.org):
        foreign = client.post(
            f"/api/v1/documents/{doc}/versions?organization_id={org}",
            files={"file": ("factura.pdf", make_pdf(1), "application/pdf")}, headers=stranger.owner.headers,
        )
        assert foreign.status_code in (403, 404)
    assert o.get(req["id"]).json()["status"] == "pending"
    with SessionLocal() as db:
        item = db.get(ApprovalRequest, uuid.UUID(req["id"]))
        assert item is not None and approvals.content_changed_since(db, item) is False

    done = o.decide(req["id"], approver, 0)
    assert done.status_code == 200 and done.json()["status"] == "approved"
    assert _run(doc).reviewed_at is not None
    assert _audit_rows(o.org, "approval_request.cancelled_by_new_version") == []
