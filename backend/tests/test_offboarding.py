"""Closing an organization (app.offboarding, scripts/close_organization.py): what is handed over, what is
deleted, what stays, and what happens when it stops half-way. Datos sintéticos."""

import csv
import importlib.util
import io
import json
import re
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from app import offboarding, vector_index, worker
from app.core import settings
from app.db import Base, SessionLocal, engine
from app.models import (
    AgentPendingAction,
    AiUsageEvent,
    AlertNotification,
    AlertRule,
    AnswerFeedback,
    ApiKey,
    ApprovalDecision,
    ApprovalRequest,
    ApprovalWorkflow,
    AuditLog,
    AutomationRule,
    AutomationRun,
    BillingTransaction,
    BillingWebhookEvent,
    ClassificationRule,
    Conversation,
    ConversationMessage,
    Document,
    ExtractionField,
    ExtractionRun,
    ExtractionSchema,
    ExtractionSchemaVersion,
    Invitation,
    JobStatus,
    OrganizationMember,
    OrganizationSubscription,
    PasswordResetToken,
    ProcessingJob,
    Project,
    ProjectMember,
    QueryHistory,
    Role,
    User,
    UserSemanticMemory,
    VectorDeletion,
    Webhook,
    WebhookDelivery,
    utcnow,
)
from app.offboarding import CloseError, close_organization, export_organization, read_export
from app.retention import purge_expired
from app.storage import storage
from app.webhooks import signing_secret
from tests.conftest import PASSWORD, make_pdf

POSTGRES = engine.dialect.name == "postgresql"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "close_organization.py"
SECRET = "SECRETO"  # part of every seeded value that must never leave in an export
FORMULA = '=HYPERLINK("https://example.com","ver")'


class FakeStore:
    def __init__(self) -> None:
        self.closed: list[str] = []
        self.down = False

    def delete_tenant(self, tenant_id: str) -> None:
        if self.down:
            raise ConnectionError("vector store down")
        self.closed.append(tenant_id)

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        return None


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setattr(settings(), "qdrant_url", "https://qdrant.test")
    monkeypatch.setattr(vector_index, "get_store", lambda: fake)
    return fake


# ------------------------------------------------------------------------------------------- helpers
def _database() -> dict[str, list[str]]:
    """Every row of every table."""
    with SessionLocal() as db:
        return {
            table.name: sorted(repr(tuple(row)) for row in db.execute(select(table)))
            for table in Base.metadata.sorted_tables
        }


def _objects() -> list[str]:
    return sorted(key for key, _ in storage.list_objects())


def _count(model: Any) -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count()).select_from(model)) or 0)


def _user_id(email: str) -> uuid.UUID:
    with SessionLocal() as db:
        return db.scalars(select(User.id).where(User.email == email)).one()


def _document(acct: Any, project: str, filename: str = "factura.pdf", content: bytes | None = None) -> dict[str, str]:
    response = acct.upload(project, content or make_pdf(), filename)
    assert response.status_code == 202, response.text
    body: dict[str, str] = response.json()
    worker.process_document.run(body["job_id"])  # type: ignore[attr-defined]
    return body


def _correct(acct: Any, document_id: str, name: str, value: object) -> None:
    with SessionLocal() as db:
        field_id = db.scalars(
            select(ExtractionField.id)
            .join(ExtractionRun, ExtractionRun.id == ExtractionField.extraction_run_id)
            .where(ExtractionRun.document_id == uuid.UUID(document_id), ExtractionField.name == name)
            .order_by(ExtractionRun.created_at.desc())
        ).first()
    response = acct.client.patch(
        f"/api/v1/extraction-fields/{field_id}?organization_id={acct.org}&reason=prueba",
        json=value, headers=acct.headers,
    )
    assert response.status_code == 200, response.text


def _fill(acct: Any) -> dict[str, str]:
    """At least one row in every table for this organization and its owner, with one processed document."""
    project = acct.project("caso")
    document = _document(acct, project)
    _correct(acct, document["document_id"], "customer_name", FORMULA)
    org, user = uuid.UUID(acct.org), _user_id(acct.email)
    doc, case, tag = uuid.UUID(document["document_id"]), uuid.UUID(project), uuid.uuid4().hex
    soon = utcnow() + timedelta(days=1)
    with SessionLocal.begin() as db:
        run_id = db.scalars(select(ExtractionRun.id).where(ExtractionRun.document_id == doc)).one()

        def add(row: Any) -> Any:
            db.add(row)
            db.flush()  # one by one: the models declare no relationships to order the inserts by
            return row

        add(PasswordResetToken(user_id=user, token_hash=f"{SECRET}-reset-{tag}", expires_at=soon))
        add(ProjectMember(project_id=case, user_id=user, access="write"))
        add(ApiKey(organization_id=org, name="integración", prefix=SECRET, key_hash=f"{SECRET}-key-{tag}", scopes=[]))
        add(Invitation(organization_id=org, email=f"{tag}@example.com", token_hash=f"{SECRET}-inv-{tag}",
                       invited_by=user, expires_at=soon))
        hook = add(Webhook(organization_id=org, url=f"https://hooks.example.com/{SECRET}/{tag}", created_by=user))
        add(WebhookDelivery(webhook_id=hook.id, event="document.completed", success=True))
        schema = add(ExtractionSchema(organization_id=org, name="Factura", created_by=user))
        add(ExtractionSchemaVersion(schema_id=schema.id, version=1, json_schema={"type": "object"}))
        add(VectorDeletion(organization_id=org, document_id=uuid.uuid4()))
        talk = add(Conversation(organization_id=org, user_id=user, project_id=case))
        add(ConversationMessage(organization_id=org, conversation_id=talk.id, seq=1, role="user",
                                payload=f"{SECRET}-turno".encode()))
        add(UserSemanticMemory(organization_id=org, user_id=user, payload=f"{SECRET}-memoria".encode()))
        add(QueryHistory(organization_id=org, user_id=user, question=f"{SECRET} pregunta"))
        add(AnswerFeedback(organization_id=org, user_id=user, conversation_id=talk.id, question=f"{SECRET} pregunta",
                           answer=f"{SECRET} respuesta", rating="positive"))
        add(AgentPendingAction(organization_id=org, user_id=user, conversation_id=talk.id, tool_name="prueba",
                               summary=f"{SECRET} acción", expires_at=soon))
        add(OrganizationSubscription(organization_id=org))
        add(BillingTransaction(organization_id=org, provider="sandbox", external_tx_id=tag, idempotency_key=tag))
        add(BillingWebhookEvent(organization_id=org, provider="sandbox", event_id=tag, event_type="x",
                                payload_hash=tag))
        add(AiUsageEvent(organization_id=org, user_id=user, document_id=doc, provider="mock", model="mock",
                         operation="extract"))
        add(ClassificationRule(organization_id=org, category="facturas", label="Facturas", keywords=["factura"]))
        alert = add(AlertRule(organization_id=org, name="Vence", kind="date_due", active=False))
        add(AlertNotification(organization_id=org, rule_id=alert.id, user_id=user, document_id=doc, title="t",
                              body="b", dedupe_key=tag))
        flow = add(ApprovalWorkflow(organization_id=org, name="Flujo", applies_to="any"))
        request = add(ApprovalRequest(organization_id=org, workflow_id=flow.id, document_id=doc,
                                      extraction_run_id=run_id, status="approved", created_by=user))
        add(ApprovalDecision(organization_id=org, request_id=request.id, step=0, user_id=user, decision="approve"))
        rule = add(AutomationRule(organization_id=org, name="Etiqueta", event="document_completed", active=False))
        add(AutomationRun(organization_id=org, rule_id=rule.id, document_id=doc, event="document_completed",
                          status="ok", dedupe_key=tag))
    return document


def _refused(acct: Any, name: str, **options: Any) -> str:
    """The code a deletion is refused with; nothing at all may have changed."""
    rows, objects = _database(), _objects()
    with pytest.raises(CloseError) as stopped:
        close_organization(uuid.UUID(acct.org), confirm_name=name, **options)
    assert _database() == rows and _objects() == objects
    return stopped.value.code


# ------------------------------------------------------------------------------------------- deletion
def test_closing_leaves_the_database_and_storage_as_if_the_organization_had_never_existed(
    client: Any, register: Any, store: FakeStore
) -> None:
    stays = register("queda")
    _fill(stays)
    rows, objects = _database(), _objects()

    leaves = register("termina")
    _fill(leaves)
    with SessionLocal.begin() as db:  # a person of both organizations
        db.add(OrganizationMember(organization_id=uuid.UUID(leaves.org), user_id=_user_id(stays.email)))
    storage.put(f"{leaves.org}/{uuid.uuid4()}.pdf", b"an object no row refers to")
    seeded = _database()
    unseeded = [name for name in seeded if len(seeded[name]) <= len(rows[name])]
    assert unseeded == [], "a new table: add a row for it in _fill, so this test covers its deletion"

    report = close_organization(uuid.UUID(leaves.org), confirm_name="termina", skip_export=True)

    after = _database()
    record = set(after["audit_logs"]) - set(rows["audit_logs"])
    assert len(record) == 1 and len(after["audit_logs"]) == len(rows["audit_logs"]) + 1
    del after["audit_logs"], rows["audit_logs"]
    assert after == rows
    assert _objects() == objects
    assert set(store.closed) == {leaves.org}
    assert report["accounts_deleted"] == 1 and report["accounts_kept"] == 1 and report["accounts_anonymized"] == 0
    with SessionLocal() as db:
        kept = db.scalars(select(AuditLog).where(AuditLog.organization_id.is_(None))).one()
    assert kept.action == "organization.closed" and kept.target_id == leaves.org and kept.actor_id is None
    assert kept.metadata_["rows"]["documents"] == 1 and kept.metadata_["objects"] == 2
    assert kept.metadata_["export"] == "skipped"
    text = json.dumps(kept.metadata_)
    assert "@" not in text and "termina" not in text

    with pytest.raises(CloseError) as again:
        close_organization(uuid.UUID(leaves.org), confirm_name="termina", skip_export=True)
    assert again.value.code == "ORGANIZATION_NOT_FOUND" and again.value.details["closed_at"]


def test_every_table_is_covered_and_declared_exported_or_not() -> None:
    covered = {table.name for table, _ in offboarding.organization_tables(uuid.uuid4())}
    # People and their reset links belong to no organization: _close_accounts decides about them.
    assert covered == set(Base.metadata.tables) - {"users", "password_reset_tokens"}
    assert offboarding.EXPORTED | set(offboarding.NOT_EXPORTED) == covered
    assert not offboarding.EXPORTED & set(offboarding.NOT_EXPORTED)


def test_an_account_with_history_of_its_own_is_emptied_instead_of_deleted(client: Any, register: Any) -> None:
    acct = register("historia")
    login = client.post("/api/v1/auth/login", json={"email": acct.email, "password": PASSWORD})
    assert login.status_code == 200, login.text
    client.cookies.clear()
    user_id = _user_id(acct.email)
    report = close_organization(uuid.UUID(acct.org), confirm_name="historia", skip_export=True)
    assert report["accounts_anonymized"] == 1 and report["accounts_deleted"] == 0
    with SessionLocal() as db:
        user = db.get(User, user_id)
        assert user is not None and not user.is_active and not user.mfa_enabled and user.mfa_secret_encrypted is None
        assert user.email.endswith("@anonimo.invalid") and "historia" not in user.email
    assert client.get("/api/v1/auth/me", headers=acct.headers).status_code == 401
    # The address is free again: the person can open a new account with it.
    again = client.post(
        "/api/v1/auth/register", json={"email": acct.email, "password": PASSWORD, "organization_name": "otra"}
    )
    assert again.status_code == 201, again.text
    client.cookies.clear()


@pytest.mark.parametrize("failing", ["storage", "vectors"])
def test_a_failure_keeps_every_row_and_the_same_command_finishes_the_job(
    failing: str, client: Any, register: Any, store: FakeStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    acct = register("reintento")
    _fill(acct)
    project = acct.project("segundo")
    _document(acct, project)
    org, target = uuid.UUID(acct.org), tmp_path / "entrega.zip"
    export_organization(org, target)
    documents, fields, objects = _count(Document), _count(ExtractionField), _objects()

    real_delete, stuck = storage.delete, objects[0]

    def delete(key: str) -> None:
        if key == stuck:
            raise OSError("bucket unreachable")
        real_delete(key)

    with monkeypatch.context() as broken:
        if failing == "storage":
            broken.setattr(storage, "delete", delete)
        else:
            store.down = True
        with pytest.raises(CloseError) as stopped:
            close_organization(org, confirm_name="reintento", export_file=target)
    store.down = False
    assert stopped.value.code == ("STORAGE_DELETE_FAILED" if failing == "storage" else "VECTOR_STORE_UNAVAILABLE")
    # Storage only fails for one object: the rest are gone. Without vectors nothing has been removed yet.
    assert _objects() == ([stuck] if failing == "storage" else objects)
    assert (_count(Document), _count(ExtractionField)) == (documents, fields)
    # Nobody can add anything meanwhile, and the roles to restore are on record.
    assert acct.upload(project).status_code == 403
    with SessionLocal() as db:
        closing = db.scalars(select(AuditLog).where(AuditLog.action == "organization.closing")).one()
        assert closing.metadata_["previous_roles"] == {str(_user_id(acct.email)): "OWNER"}
        assert db.scalars(select(ApiKey)).one().revoked_at is not None

    report = close_organization(org, confirm_name="reintento", export_file=target)
    assert report["rows"]["documents"] == 2 and _objects() == [] and _count(Document) == 0
    with SessionLocal() as db:
        record = db.scalars(select(AuditLog)).one()
        assert record.action == "organization.closed" and record.metadata_["export"] == "verified"


def test_periodic_tasks_and_late_messages_carry_on_after_a_closing(
    client: Any, register: Any, store: FakeStore
) -> None:
    acct = register("tareas")
    document = _fill(acct)
    close_organization(uuid.UUID(acct.org), confirm_name="tareas", skip_export=True)
    worker.process_document.run(document["job_id"])  # type: ignore[attr-defined]
    assert vector_index.index_document(acct.org, document["document_id"]) == "skipped"
    assert worker.recover_stuck_jobs() == 0
    assert worker.recover_stuck_plans() == 0
    assert worker.process_vector_deletions() == {"deleted": 0, "failed": 0}
    assert worker.purge_expired_data()["purged"] == 0
    assert worker.evaluate_due_alerts()["organizations"] == 0
    assert worker.reconcile_storage()["orphans"] == 0


@pytest.mark.skipif(not POSTGRES, reason="row locks need PostgreSQL")
def test_the_purge_leaves_a_document_that_is_being_closed_for_later(client: Any, register: Any) -> None:
    acct = register("purga")
    document = _document(acct, acct.project())
    client.delete(f"/api/v1/documents/{document['document_id']}?organization_id={acct.org}", headers=acct.headers)
    later = utcnow() + timedelta(days=settings().retention_deleted_days + 1)
    with SessionLocal() as closing:
        closing.execute(select(Document.id).with_for_update()).all()
        assert purge_expired(later)["purged"] == 0
        closing.rollback()
    assert purge_expired(later)["purged"] == 1


# ------------------------------------------------------------------------------------------- refusals
def test_a_deletion_needs_the_exact_name_and_an_export_or_an_explicit_skip(
    client: Any, register: Any, store: FakeStore, tmp_path: Path
) -> None:
    acct, other = register("nombre-exacto"), register("ajena")
    _fill(acct)
    _document(other, other.project())
    assert _refused(acct, "Nombre-Exacto", skip_export=True) == "NAME_MISMATCH"
    assert _refused(acct, "nombre-exacto") == "EXPORT_REQUIRED"
    assert _refused(acct, "nombre-exacto", export_file=tmp_path / "no-existe.zip") == "EXPORT_INVALID"
    export_organization(uuid.UUID(other.org), tmp_path / "ajena.zip")
    assert _refused(acct, "nombre-exacto", export_file=tmp_path / "ajena.zip") == "EXPORT_OTHER_ORGANIZATION"

    export_organization(uuid.UUID(acct.org), tmp_path / "propia.zip")
    with zipfile.ZipFile(tmp_path / "propia.zip") as source, zipfile.ZipFile(tmp_path / "tocada.zip", "w") as copy:
        for name in source.namelist():
            copy.writestr(name, b"[]" if name == "miembros.json" else source.read(name))
    assert _refused(acct, "nombre-exacto", export_file=tmp_path / "tocada.zip") == "EXPORT_INVALID"


def test_an_export_older_than_the_data_is_refused(
    client: Any, register: Any, store: FakeStore, tmp_path: Path
) -> None:
    acct = register("cambios")
    document = _fill(acct)
    export_organization(uuid.UUID(acct.org), tmp_path / "1.zip")
    _correct(acct, document["document_id"], "total_amount", 16000)
    assert _refused(acct, "cambios", export_file=tmp_path / "1.zip") == "EXPORT_OUTDATED"
    export_organization(uuid.UUID(acct.org), tmp_path / "2.zip")
    _document(acct, acct.project("nuevo"))
    assert _refused(acct, "cambios", export_file=tmp_path / "2.zip") == "EXPORT_OUTDATED"


@pytest.mark.parametrize("late", ["decision", "project", "rule", "schema"])
def test_what_people_decided_or_set_up_after_the_export_is_not_lost(
    late: str, client: Any, register: Any, store: FakeStore, tmp_path: Path
) -> None:
    acct = register("tardio")
    _fill(acct)
    org, user = uuid.UUID(acct.org), _user_id(acct.email)
    export_organization(org, tmp_path / "1.zip")
    with SessionLocal.begin() as db:
        if late == "decision":
            request = db.scalars(select(ApprovalRequest.id)).one()
            db.add(ApprovalDecision(organization_id=org, request_id=request, step=1, user_id=user,
                                    decision="reject", comment="falta la orden de compra"))
        elif late == "project":
            db.add(Project(organization_id=org, name="sin documentos"))
        elif late == "rule":
            db.scalars(select(AlertRule)).one().name = "Vence pronto"
        else:
            schema = db.scalars(select(ExtractionSchema.id)).one()
            db.add(ExtractionSchemaVersion(schema_id=schema, version=2, json_schema={"type": "object"}))
    assert _refused(acct, "tardio", export_file=tmp_path / "1.zip") == "EXPORT_OUTDATED"
    export_organization(org, tmp_path / "2.zip")
    assert close_organization(org, confirm_name="tardio", export_file=tmp_path / "2.zip")["rows"]["documents"] == 1


def test_a_closing_called_off_starts_again_from_the_beginning(
    client: Any, register: Any, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct = register("arrepentida")
    _document(acct, acct.project())
    org = uuid.UUID(acct.org)
    store.down = True
    with pytest.raises(CloseError):
        close_organization(org, confirm_name="arrepentida", skip_export=True)
    store.down = False
    with SessionLocal.begin() as db:
        db.scalars(select(OrganizationMember)).one().role = Role.admin  # called off, with another role

    with monkeypatch.context() as elsewhere:
        elsewhere.setattr(storage, "list_objects", lambda: iter(()))
        assert _refused(acct, "arrepentida", skip_export=True) == "STORAGE_MISMATCH"
    store.down = True
    with pytest.raises(CloseError):
        close_organization(org, confirm_name="arrepentida", skip_export=True)
    with SessionLocal() as db:
        roles = [row.metadata_["previous_roles"][str(_user_id(acct.email))] for row in db.scalars(
            select(AuditLog).where(AuditLog.action == "organization.closing").order_by(AuditLog.created_at)
        )]
    assert roles == ["OWNER", "ADMIN"]


@pytest.mark.parametrize(("provider", "ends_in_days", "stops"), [
    ("stripe", 5, True),  # asked for, but the paid period goes on
    ("stripe", -1, False),  # over: the stored status stays "active"
    ("manual", 30, False),  # a direct sale: no gateway keeps charging
])
def test_only_a_gateway_that_may_still_charge_stops_a_closing(
    provider: str, ends_in_days: int, stops: bool, register: Any
) -> None:
    acct = register("cobro")
    org = uuid.UUID(acct.org)
    with SessionLocal.begin() as db:
        db.add(OrganizationSubscription(
            organization_id=org, plan="PRO", payment_provider=provider, cancel_at_period_end=provider == "stripe",
            external_subscription_id="sub_prueba", current_period_end=utcnow() + timedelta(days=ends_in_days),
        ))
    with SessionLocal() as db:
        assert offboarding.blockers(db, org) == (["ACTIVE_SUBSCRIPTION"] if stops else [])


def test_an_export_without_every_original_is_not_enough_to_delete(
    client: Any, register: Any, tmp_path: Path
) -> None:
    acct = register("faltante")
    _document(acct, acct.project())
    storage.delete(_objects()[0])
    report = export_organization(uuid.UUID(acct.org), tmp_path / "e.zip")
    assert report["problems"] == 1
    assert read_export(tmp_path / "e.zip", uuid.UUID(acct.org))["problems"][0]["reason"] == "MISSING"
    assert _refused(acct, "faltante", export_file=tmp_path / "e.zip") == "EXPORT_INCOMPLETE"


def test_unfinished_work_a_live_subscription_or_the_wrong_environment_stop_it(
    client: Any, register: Any, store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct = register("activa")
    document = _document(acct, acct.project())
    org = uuid.UUID(acct.org)

    with SessionLocal.begin() as db:
        job = db.get(ProcessingJob, uuid.UUID(document["job_id"]))
        assert job is not None
        job.status = JobStatus.extracting
    assert _refused(acct, "activa", skip_export=True) == "JOBS_RUNNING"
    with SessionLocal.begin() as db:
        job = db.get(ProcessingJob, uuid.UUID(document["job_id"]))
        assert job is not None
        job.status = JobStatus.completed
        plan = AgentPendingAction(organization_id=org, user_id=_user_id(acct.email), tool_name="agent_plan",
                                  summary="plan", status="queued", expires_at=utcnow())
        db.add(plan)
    assert _refused(acct, "activa", skip_export=True) == "PLANS_RUNNING"
    with SessionLocal.begin() as db:
        db.get(AgentPendingAction, plan.id).status = "done"  # type: ignore[union-attr]
        db.add(OrganizationSubscription(organization_id=org, plan="PRO", payment_provider="stripe",
                                        external_subscription_id="sub_prueba"))
    assert _refused(acct, "activa", skip_export=True) == "ACTIVE_SUBSCRIPTION"
    with SessionLocal.begin() as db:
        db.scalars(select(OrganizationSubscription)).one().status = "canceled"
        db.get(Document, uuid.UUID(document["document_id"])).indexed_at = utcnow()  # type: ignore[union-attr]

    with monkeypatch.context() as elsewhere:
        elsewhere.setattr(settings(), "qdrant_url", None)
        assert _refused(acct, "activa", skip_export=True) == "VECTOR_STORE_NOT_CONFIGURED"
    real_list = storage.list_objects
    with monkeypatch.context() as elsewhere:
        elsewhere.setattr(storage, "list_objects", lambda: iter(()))
        with pytest.raises(CloseError) as stopped:
            close_organization(org, confirm_name="activa", skip_export=True)
        assert stopped.value.code == "STORAGE_MISMATCH"
    assert len(list(real_list())) == 1 and _count(Document) == 1

    assert close_organization(org, confirm_name="activa", skip_export=True)["rows"]["documents"] == 1


# ------------------------------------------------------------------------------------------- export
def test_the_export_holds_originals_versions_corrections_and_no_secret(
    client: Any, register: Any, store: FakeStore, tmp_path: Path
) -> None:
    acct = register("entrega")
    first = _fill(acct)["document_id"]
    project = acct.project("otro")
    old, new = make_pdf(), make_pdf(2)
    second = _document(acct, project, "contrato.pdf", old)["document_id"]
    response = client.post(
        f"/api/v1/documents/{second}/versions?organization_id={acct.org}",
        files={"file": ("contrato.pdf", new, "application/pdf")}, headers=acct.headers,
    )
    assert response.status_code == 202, response.text
    worker.process_document.run(response.json()["job_id"])  # type: ignore[attr-defined]
    _correct(acct, second, "customer_name", FORMULA)
    with SessionLocal.begin() as db:
        user = db.scalars(select(User).where(User.email == acct.email)).one()
        user.mfa_secret_encrypted = f"{SECRET}-mfa".encode()
        hidden = [user.password_hash, *(signing_secret(w) for w in db.scalars(select(Webhook.id)))]
        for document in db.scalars(select(Document)):  # both with the same hostile name
            document.filename = "..\\..\\CON/ventas: \u202emarzo?*.pdf"

    target = tmp_path / "entrega.zip"
    report = export_organization(uuid.UUID(acct.org), target)
    assert list(tmp_path.iterdir()) == [target]  # no temporary file left
    index = read_export(target, uuid.UUID(acct.org))
    assert index["problems"] == [] and index["documents"] == report["documents"] == 2
    assert index["not_included"] == offboarding.NOT_EXPORTED
    assert any("Privacidad" in notice for notice in index["notices"])

    with zipfile.ZipFile(target) as archive:
        content = {name: archive.read(name) for name in archive.namelist()}
    assert len(content) == len(set(content)) == report["files"] + 1
    assert all(re.fullmatch(r"[\w-]+(/[\w-]+)*\.\w+", name) for name in content)
    for name, blob in content.items():
        assert SECRET.encode() not in blob, name
        assert not any(value.encode() in blob for value in hidden), name

    versions = sorted(name for name in content if name.startswith(f"documentos/{second}/"))
    assert [content[name] for name in versions] == [old, new]
    extraction = json.loads(content[f"extracciones/{second}.json"])
    assert [f["path"] for f in extraction["files"]] == versions
    field = next(f for f in extraction["extraction"]["fields"] if f["name"] == "customer_name")
    assert field["value"] == FORMULA and field["original_value"] == "Juan Pérez"
    assert [(c["previous_value"], c["new_value"], c["reason"]) for c in field["corrections"]] == [
        ("Juan Pérez", FORMULA, "prueba")
    ]
    rows = list(csv.DictReader(io.StringIO(content["extracciones.csv"].decode("utf-8"))))
    assert {row["document_id"] for row in rows} == {first, second}
    assert {row["value"] for row in rows if row["field"] == "customer_name"} == {"'" + FORMULA}

    assert {p["name"] for p in json.loads(content["proyectos.json"])} == {"caso", "otro"}
    member = json.loads(content["miembros.json"])[0]
    assert member["email"] == acct.email and member["role"] == "OWNER" and len(member["projects"]) == 1
    assert json.loads(content["reglas/webhooks.json"])[0]["host"] == "hooks.example.com"
    assert json.loads(content["reglas/clasificacion.json"])[0]["category"] == "facturas"
    assert "extraction.edit" in {a["action"] for a in json.loads(content["auditoria.json"])}

    with pytest.raises(CloseError) as stopped:
        export_organization(uuid.UUID(acct.org), target)
    assert stopped.value.code == "EXPORT_FILE_EXISTS"


def test_an_export_of_an_empty_organization_is_valid_and_a_failed_one_leaves_no_file(
    client: Any, register: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    acct = register("vacia")
    export_organization(uuid.UUID(acct.org), tmp_path / "vacia.zip")
    with zipfile.ZipFile(tmp_path / "vacia.zip") as archive:
        assert json.loads(archive.read("proyectos.json")) == []
    _document(acct, acct.project())

    def unreachable(key: str) -> bytes:
        raise ConnectionError("bucket unreachable")

    monkeypatch.setattr(storage, "get", unreachable)
    with pytest.raises(CloseError) as stopped:
        export_organization(uuid.UUID(acct.org), tmp_path / "otra.zip")
    assert stopped.value.code == "STORAGE_UNAVAILABLE"
    assert [path.name for path in tmp_path.iterdir()] == ["vacia.zip"]


# ------------------------------------------------------------------------------------------- script
def _script(capsys: Any, *args: str) -> tuple[int, dict[str, Any]]:
    spec = importlib.util.spec_from_file_location("close_organization", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    status = module.main(list(args))
    return status, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_the_script_simulates_by_default_then_exports_and_deletes(
    client: Any, register: Any, store: FakeStore, capsys: Any, tmp_path: Path
) -> None:
    acct = register("consola")
    _fill(acct)
    rows, objects = _database(), _objects()
    org = ("--organization-id", acct.org)
    status, report = _script(capsys, *org)
    assert status == 0 and report["mode"] == "simulation" and report["name"] == "consola"
    assert report["rows"]["documents"] == 1 and report["rows"]["extraction_fields"] == 4
    assert report["files_referenced"] == report["files_stored"] == 1 and report["live_documents_bytes"] > 0
    assert report["accounts_only_here"] == 1 and report["blockers"] == {}
    assert (_database(), _objects()) == (rows, objects)

    target = str(tmp_path / "consola.zip")
    assert _script(capsys, *org, "--export", target)[0] == 0
    status, report = _script(capsys, *org, "--delete", "--confirm-name", "otra", "--export-file", target)
    assert status == 1 and report["error"] == "NAME_MISMATCH" and report["message"]
    status, report = _script(capsys, *org, "--delete", "--confirm-name", "consola", "--export-file", target)
    assert status == 0 and report["rows"]["organizations"] == 1
    assert _script(capsys, *org)[1]["error"] == "ORGANIZATION_NOT_FOUND"


@pytest.mark.parametrize("args", [
    ("--delete",),
    ("--skip-export",),
    ("--delete", "--export", "x.zip"),
    ("--delete", "--confirm-name", "x", "--skip-export", "--export-file", "x.zip"),
])
def test_the_script_refuses_options_that_do_not_go_together(capsys: Any, args: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as stopped:
        _script(capsys, "--organization-id", str(uuid.uuid4()), *args)
    assert stopped.value.code == 2


def test_members_can_only_read_once_a_closing_has_started(client: Any, register: Any) -> None:
    acct = register("lectura")
    acct.project()
    offboarding._close_entry(uuid.UUID(acct.org))
    with SessionLocal() as db:
        assert db.scalars(select(OrganizationMember.role)).all() == [Role.viewer]
    # Reading and exporting one's own data still work until the rows go.
    mine = client.get(f"/api/v1/privacy/me/export?organization_id={acct.org}", headers=acct.headers)
    assert mine.status_code == 200, mine.text
