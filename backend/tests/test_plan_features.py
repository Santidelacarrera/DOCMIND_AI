"""What each plan includes and where it is applied (PLAN_FEATURES_ENFORCED). Datos sintéticos."""

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import func, select

from app import plans, vector_index, worker
from app.core import settings
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore
from app.intelligence import SCHEMA_TEMPLATES
from app.models import (
    AgentPendingAction,
    Organization,
    OrganizationSubscription,
    WebhookDelivery,
    utcnow,
)

CUSTOM_SCHEMA = {"type": "object", "properties": {"numero_interno": {"type": "string"}}}
TEMPLATE = SCHEMA_TEMPLATES["contract"]["json_schema"]
HOOK = {"url": "https://example.com/hook", "events": ["document.completed"]}
LINES = ["DATO SINTETICO DE PRUEBA.", "Contrato con Andes Ficticia SpA, RUT 76.086.428-5.", "La multa es de 5 UF."]
QUESTION = "¿De cuánto es la multa?"


@pytest.fixture
def enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings(), "plan_features_enforced", True)


@pytest.fixture
def index(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline = IngestionPipeline(QdrantStore(QdrantClient(":memory:"), "plan_features"), HashingEmbedder(256))
    monkeypatch.setattr(settings(), "qdrant_url", "http://in-memory")
    monkeypatch.setattr(vector_index, "get_store", lambda: pipeline.store)
    monkeypatch.setattr(vector_index, "get_pipeline", lambda: pipeline)


def _set_plan(acct: Any, plan: str, **values: Any) -> None:
    with SessionLocal() as db:
        org = db.get(Organization, uuid.UUID(acct.org))
        assert org is not None
        org.plan = plans.db_plan_enum(plan)
        sub = plans.get_or_build_subscription(db, org)
        if sub is None:
            sub = OrganizationSubscription(organization_id=org.id, current_period_start=utcnow())
            db.add(sub)
        sub.plan, sub.status = plan, "active"
        for name, value in values.items():
            setattr(sub, name, value)
        db.commit()


def _call(acct: Any, method: str, path: str, body: Any = None, key: str | None = None) -> Any:
    sep = "&" if "?" in path else "?"
    headers = {"Authorization": f"Bearer {key}"} if key else acct.headers
    return acct.client.request(method, f"/api/v1/{path}{sep}organization_id={acct.org}", json=body, headers=headers)


def _document(acct: Any, project: str, name: str = "contrato.pdf", extra: str = "") -> str:
    up = acct.upload(project, digital_pdf([[*LINES, extra or name]]), name)
    assert up.status_code == 202, up.text
    worker.process_document.run(up.json()["job_id"])  # type: ignore[attr-defined]
    if vector_index.enabled():
        assert vector_index.index_document(acct.org, up.json()["document_id"]) == "indexed"
    return str(up.json()["document_id"])


def _refused(response: Any, feature: str) -> None:
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "PLAN_FEATURE_NOT_INCLUDED", "feature": feature}


# Every feature that is not in all plans, and each endpoint that applies it. ``p`` is the project; ``a`` and
# ``b`` two processed documents.
ENDPOINTS: list[tuple[str, str, Callable[[dict[str, str]], tuple[str, str, Any]], int]] = [
    ("api_keys", "create", lambda c: ("POST", "api-keys?name=erp", ["documents:read"]), 201),
    ("webhooks", "create", lambda c: ("POST", "webhooks", HOOK), 201),
    ("custom_schemas", "create", lambda c: ("POST", "schemas?name=propio", CUSTOM_SCHEMA), 201),
    ("custom_schemas", "template with own instructions",
     lambda c: ("POST", "schemas?name=plantilla&prompt_instructions=solo+anexos", TEMPLATE), 201),
    ("entity_extraction", "entities", lambda c: ("GET", f"documents/{c['a']}/entities", None), 200),
    ("summarization", "document", lambda c: ("POST", f"documents/{c['a']}/summarize", {}), 200),
    ("summarization", "project", lambda c: ("POST", f"projects/{c['p']}/summarize", {}), 200),
    ("document_comparison", "compare",
     lambda c: ("POST", "documents/compare", {"document_ids": [c["a"], c["b"]]}), 200),
    ("document_comparison", "compare export",
     lambda c: ("POST", "documents/compare?format=csv", {"document_ids": [c["a"], c["b"]]}), 200),
    ("document_comparison", "ask compare",
     lambda c: ("POST", "ask/multidoc", {"question": QUESTION, "mode": "compare",
                                         "document_ids": [c["a"], c["b"]]}), 200),
    ("document_comparison", "ask contradictions",
     lambda c: ("POST", "ask/multidoc", {"question": QUESTION, "mode": "contradictions",
                                         "document_ids": [c["a"], c["b"]]}), 200),
    *[(feature, f"agent {tool}",
       lambda c, tool=tool: ("POST", "assistant/plans", {"order": "orden sintética", "document_ids": [c["a"], c["b"]],  # type: ignore[misc]
                                                         "steps": [{"tool": tool, "arguments": {}}]}), 201)
      for tool, feature in (("compare_documents", "document_comparison"), ("identify_entities", "entity_extraction"),
                            ("summarize_document", "summarization"))],
]
# Applied without a refusal: the answer quotes the documents instead of being written by the model.
DEGRADED = {"generative_ask"}


def test_every_advertised_feature_is_applied_somewhere_or_in_every_plan() -> None:
    applied = {feature for feature, *_ in ENDPOINTS} | DEGRADED
    assert applied.isdisjoint(plans.EVERY_PLAN)
    assert applied | set(plans.EVERY_PLAN) == set(plans.FEATURES)
    for spec in plans.DEFAULT_PLANS.values():
        assert set(plans.EVERY_PLAN) <= set(spec.features) <= set(plans.FEATURES)
        assert len(set(spec.features)) == len(spec.features)


@pytest.mark.parametrize("on", [False, True])
@pytest.mark.parametrize("plan", plans.PLAN_ORDER)
def test_each_endpoint_follows_the_plan(
    register: Any, index: None, monkeypatch: pytest.MonkeyPatch, plan: str, on: bool
) -> None:
    acct = register("funciones")
    project = acct.project("p")
    ctx = {"p": project, "a": _document(acct, project, "a.pdf"), "b": _document(acct, project, "b.pdf")}
    _set_plan(acct, plan)
    monkeypatch.setattr(settings(), "plan_features_enforced", on)
    for feature, name, request, ok in ENDPOINTS:
        response = _call(acct, *request(ctx))
        if on and feature not in plans.DEFAULT_PLANS[plan].features:
            _refused(response, feature)
        else:
            assert response.status_code == ok, (feature, name, response.text)


def test_the_switch_is_off_by_default() -> None:
    from app.core import Settings

    assert Settings(_env_file=None).plan_features_enforced is False  # type: ignore[call-arg]


def test_templates_are_in_every_plan_and_saved_schemas_keep_working(
    register: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct = register()
    _set_plan(acct, "PROFESSIONAL")
    monkeypatch.setattr(settings(), "plan_features_enforced", True)
    own = _call(acct, "POST", "schemas?name=propio", CUSTOM_SCHEMA).json()["id"]
    _set_plan(acct, "FREE")
    assert _call(acct, "POST", "schemas?name=plantilla", TEMPLATE).status_code == 201
    _refused(_call(acct, "POST", f"schemas/{own}/versions", CUSTOM_SCHEMA), "custom_schemas")
    assert own in {s["id"] for s in _call(acct, "GET", "schemas").json()}
    assert _call(acct, "GET", f"schemas/{own}/versions").json()[0]["json_schema"] == CUSTOM_SCHEMA
    project = acct.project()
    up = acct.client.post(
        f"/api/v1/documents?organization_id={acct.org}&project_id={project}&schema_id={own}",
        files={"file": ("a.pdf", digital_pdf([LINES]), "application/pdf")}, headers=acct.headers)
    assert up.status_code == 202, up.text


def test_a_key_of_a_plan_without_api_keys_only_exports_until_the_plan_returns(
    register: Any, enforced: None
) -> None:
    acct = register()
    _document(acct, acct.project())
    _set_plan(acct, "STARTER")
    scopes = ["documents:read", "exports:read", "usage:read"]
    created = _call(acct, "POST", "api-keys?name=erp", scopes).json()
    key = created["key"]
    assert _call(acct, "GET", "documents", key=key).status_code == 200
    _set_plan(acct, "FREE")
    _refused(_call(acct, "GET", "documents", key=key), "api_keys")
    _refused(_call(acct, "GET", "billing/usage", key=key), "api_keys")
    assert _call(acct, "GET", "documents/export?format=csv", key=key).status_code == 200
    # Not revoked, and the owner can still see it and revoke it.
    assert _call(acct, "GET", "api-keys").json()[0]["revoked_at"] is None
    _set_plan(acct, "STARTER")
    assert _call(acct, "GET", "documents", key=key).status_code == 200
    _set_plan(acct, "FREE")
    assert _call(acct, "DELETE", f"api-keys/{created['id']}").status_code == 204
    assert _call(acct, "GET", "documents/export?format=csv", key=key).status_code == 401


def test_an_organization_does_not_borrow_the_plan_of_another(register: Any, enforced: None) -> None:
    free, paid = register("free"), register("paid")
    _set_plan(paid, "BUSINESS")
    assert _call(paid, "POST", "webhooks", HOOK).status_code == 201
    _refused(_call(free, "POST", "webhooks", HOOK), "webhooks")


def test_webhooks_pause_without_the_plan_and_are_kept(
    register: Any, enforced: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []

    def deliver(_id: Any, url: str, _event: str, _payload: Any) -> tuple[bool, int, None]:
        sent.append(url)
        return True, 200, None

    monkeypatch.setattr(worker, "deliver_webhook_request", deliver)
    acct = register()
    document = _document(acct, acct.project())
    _set_plan(acct, "PROFESSIONAL")
    hook = _call(acct, "POST", "webhooks", HOOK).json()["id"]
    rule = {"name": "aviso", "event": "document.processed", "conditions": [],
            "actions": [{"type": "send_webhook", "webhook_id": hook}]}
    assert _call(acct, "POST", "automations/rules", rule).status_code == 201

    def dispatch() -> int:
        payload = {"document_id": document}
        both = worker.dispatch_webhooks.run(acct.org, "document.completed", payload)  # type: ignore[attr-defined]
        return both + worker.dispatch_automation_webhook.run(  # type: ignore[attr-defined]
            acct.org, hook, "automation.document.processed", payload)

    assert dispatch() == 2 and len(sent) == 2
    _set_plan(acct, "PROFESSIONAL", status="unpaid")  # without service the FREE plan applies
    assert dispatch() == 0 and len(sent) == 2
    _refused(_call(acct, "POST", "automations/rules", rule), "webhooks")
    with SessionLocal() as db:
        assert db.scalar(select(func.count(WebhookDelivery.id))) == 2
    assert [w["id"] for w in _call(acct, "GET", "webhooks").json()] == [hook]
    _set_plan(acct, "PROFESSIONAL")
    assert dispatch() == 2
    _set_plan(acct, "FREE")
    assert _call(acct, "DELETE", f"webhooks/{hook}").status_code == 204


def test_an_automation_skips_the_webhook_and_still_runs_the_rest(
    register: Any, enforced: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued: list[Any] = []
    monkeypatch.setattr(worker.dispatch_automation_webhook, "delay", lambda *args: queued.append(args))
    acct = register()
    project = acct.project()
    _set_plan(acct, "PROFESSIONAL")
    hook = _call(acct, "POST", "webhooks", HOOK).json()["id"]
    created = _call(acct, "POST", "automations/rules", {
        "name": "aviso", "event": "document.processed", "conditions": [],
        "actions": [{"type": "send_webhook", "webhook_id": hook}, {"type": "add_tag", "tag": "revisar"}]})
    assert created.status_code == 201, created.text
    _set_plan(acct, "FREE")
    document = _document(acct, project)
    run = _call(acct, "GET", "automations/runs").json()["items"][0]
    assert "send_webhook:PLAN_FEATURE_NOT_INCLUDED" in run["detail"] and run["status"] == "ok"
    assert queued == [] and "revisar" in _call(acct, "GET", f"documents/{document}").json()["tags"]


@pytest.mark.parametrize("plan", ["FREE", "PROFESSIONAL"])
def test_the_model_writes_answers_only_where_the_plan_includes_it(
    register: Any, index: None, enforced: None, monkeypatch: pytest.MonkeyPatch, plan: str
) -> None:
    from pydantic import SecretStr

    from app.rag import generation

    built: list[str] = []

    def build(provider: str) -> Any:
        built.append(provider)
        return generation.ExtractiveGenerator()

    monkeypatch.setattr(generation, "build_generator", build)
    monkeypatch.setattr(settings(), "ask_mode", "generative")
    monkeypatch.setattr(settings(), "conversation_encryption_key", SecretStr("clave-sintetica-0123456789abcdef"))
    acct = register()
    project = acct.project()
    documents = [_document(acct, project, "a.pdf")]
    _set_plan(acct, plan)
    conversation = _call(acct, "POST", "conversations", {"title": "x"}).json()["id"]
    question = {"question": QUESTION}
    for path, body in (
        ("ask", question), (f"projects/{project}/ask", question), (f"conversations/{conversation}/ask", question),
        ("ask/multidoc", question),
        ("ask/multidoc", {**question, "mode": "obligations", "document_ids": documents}),
        ("assistant/chat", question),
    ):
        built.clear()
        response = _call(acct, "POST", path, body)
        assert response.status_code == 200, (path, response.text)
        assert bool(built) is (plan == "PROFESSIONAL"), path


def test_the_assistant_says_what_the_plan_does_not_include_and_answers_the_rest(
    register: Any, index: None, enforced: None
) -> None:
    acct = register()
    project = acct.project()
    _document(acct, project, "a.pdf")
    body = {"question": "Resume los documentos: ¿de cuánto es la multa?"}
    free = _call(acct, "POST", "assistant/chat", body).json()
    assert {"tool": "summarize_document", "status": "plan_feature_not_included"} in free["tool_calls"]
    assert "Tu plan no incluye esta función: Resúmenes de documentos." in free["answer"]
    assert "Se encontraron montos en 1 documento(s)" in free["answer"]  # the rest of the order is answered
    _set_plan(acct, "PROFESSIONAL")
    paid = _call(acct, "POST", "assistant/chat", body).json()
    assert "Tu plan no incluye" not in paid["answer"]


def test_an_agent_plan_stops_at_a_step_the_plan_no_longer_includes(register: Any, enforced: None) -> None:
    acct = register()
    document = _document(acct, acct.project())
    _set_plan(acct, "PROFESSIONAL")
    created = _call(acct, "POST", "assistant/plans", {
        "order": "resumir", "document_ids": [document], "steps": [{"tool": "summarize_document", "arguments": {}}]})
    assert created.status_code == 201, created.text
    _set_plan(acct, "FREE")
    ran = _call(acct, "POST", f"assistant/plans/{created.json()['id']}/run")
    assert ran.json()["status"] == "failed" and ran.json()["error"] == "PLAN_FEATURE_NOT_INCLUDED"
    before = _agent_plans()
    _refused(_call(acct, "POST", "assistant/plans", {"order": "Resume el contrato", "document_ids": [document]}),
             "summarization")
    assert _agent_plans() == before


def _agent_plans() -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count(AgentPendingAction.id))) or 0)


def test_taking_data_out_is_never_cut_by_plan(register: Any, enforced: None) -> None:
    acct = register()
    document = _document(acct, acct.project())
    _set_plan(acct, "FREE", custom_limits={"features": []})
    for path in (
        "documents/export?format=csv", "documents/export?format=xlsx",
        *(f"documents/{document}/export?format={f}" for f in ("json", "csv", "xlsx", "docx", "pdf")),
        f"documents/{document}/download", f"documents/{document}/extraction", "calendar.ics",
        "finance/export?format=csv", "tax/cl/export?format=csv", "legal/cl/deadlines?format=csv",
        "privacy/me/export", "audit-logs",
    ):
        assert _call(acct, "GET", path).status_code == 200, path


# ------------------------------------------------------------------------------------------- configuration
def test_configured_features_keep_the_basics_and_ignore_what_does_not_exist(
    register: Any, enforced: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    plans._warn_unknown_features.cache_clear()
    monkeypatch.setattr(settings(), "plans_config_json", json.dumps(
        {"FREE": {"features": ["webhooks", "sso_ready", "inventada"]}, "STARTER": {"features": "webhooks"}}))
    assert plans.plan_spec("FREE").features == (*plans.EVERY_PLAN, "webhooks")
    assert plans.plan_spec("STARTER").features == plans.DEFAULT_PLANS["STARTER"].features  # not a list
    assert plans.plan_spec("FREE") and caplog.text.count("inventada, sso_ready") == 1
    acct = register()
    assert _call(acct, "POST", "webhooks", HOOK).status_code == 201
    _refused(_call(acct, "POST", "api-keys?name=x", ["documents:read"]), "api_keys")
    # What was agreed with one customer replaces the list of the plan.
    _set_plan(acct, "ENTERPRISE", custom_limits={"features": ["api_keys", "dedicated_rls", 7]})
    assert _call(acct, "POST", "api-keys?name=x", ["documents:read"]).status_code == 201
    _refused(_call(acct, "POST", "webhooks", HOOK), "webhooks")


def test_an_unknown_feature_in_the_code_is_an_error() -> None:
    with SessionLocal() as db, pytest.raises(ValueError):
        plans.has_feature(db, uuid.uuid4(), "webhook")


def test_the_catalog_names_only_what_this_installation_delivers(
    register: Any, client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def labels(code: str) -> dict[str, str]:
        found = next(p for p in client.get("/api/v1/plans").json() if p["code"] == code)
        assert list(found["feature_labels"]) == found["features"]
        return dict(found["feature_labels"])

    monkeypatch.setattr(settings(), "qdrant_url", None)
    assert {"extractive_ask", "generative_ask"}.isdisjoint(labels("BUSINESS"))
    monkeypatch.setattr(settings(), "qdrant_url", "http://in-memory")
    assert "extractive_ask" in labels("FREE") and "generative_ask" not in labels("BUSINESS")
    monkeypatch.setattr(settings(), "ask_mode", "generative")
    assert "generative_ask" not in labels("BUSINESS")  # the mock provider writes nothing
    monkeypatch.setattr(settings(), "llm_provider", "vertex")
    assert "generative_ask" in labels("BUSINESS") and "generative_ask" not in labels("STARTER")
    acct = register()
    assert _call(acct, "GET", "billing/plans").json()["features_enforced"] is False
    monkeypatch.setattr(settings(), "plan_features_enforced", True)
    assert _call(acct, "GET", "billing/plans").json()["features_enforced"] is True
    assert "webhooks" not in _call(acct, "GET", "billing/subscription").json()["plan"]["features"]
