"""Editor de campos sin código (M2): per-field keywords, the preview endpoint and its isolation.

Synthetic organizations, documents and values only (the mock LLM's fixture: "Juan Pérez", "TEST-001", 15000).
"""
from __future__ import annotations

import copy
from typing import Any

import pytest
from sqlalchemy import func, select

from app import schema_keywords, worker
from app.db import SessionLocal
from app.models import AuditLog, ExtractionRun, ExtractionSchemaVersion
from app.processing import extraction_envelope
from app.routers.schemas import field_problems
from app.validation import validate_fields


def _schema(**props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


GOOD = _schema(
    rut_emisor={"type": ["string", "null"], "format": "cl-rut", "x-normalize": "rut", "x-min-confidence": 0.9},
    total={"type": ["number", "null"], "x-normalize": "amount"},
)


# ---------------------------------------------------------------------------- keywords (pure functions)

@pytest.mark.parametrize("bad", [1.5, -0.1, "0.9", True, None, [0.9]])
def test_a_min_confidence_outside_0_1_or_not_a_number_is_a_problem(bad: Any) -> None:
    schema = _schema(a={"type": "string", "x-min-confidence": bad})
    assert schema_keywords.keyword_problems(schema) == [("a", "x-min-confidence must be a number from 0 to 1")]


def test_an_unknown_normalizer_is_a_problem() -> None:
    schema = _schema(a={"type": "string", "x-normalize": "eval"})
    assert [f for f, _ in schema_keywords.keyword_problems(schema)] == ["a"]


@pytest.mark.parametrize("schema", [
    {"type": "object", "x-normalize": "trim", "properties": {"a": {"type": "string"}}},
    _schema(a={"type": "object", "properties": {"b": {"type": "string", "x-min-confidence": 0.9}}}),
    {**_schema(a={"$ref": "#/$defs/x"}), "$defs": {"x": {"type": "string", "x-normalize": "upper"}}},
])
def test_the_keywords_anywhere_but_a_top_level_field_are_a_problem(schema: dict[str, Any]) -> None:
    assert [f for f, _ in schema_keywords.keyword_problems(schema)] == [None]


def test_a_well_formed_schema_has_no_keyword_problem() -> None:
    assert schema_keywords.keyword_problems(GOOD) == []
    assert schema_keywords.min_confidence(GOOD) == {"rut_emisor": 0.9}


@pytest.mark.parametrize(("kind", "value", "expected"), [
    ("rut", "12.345.678-5", "12345678-5"),
    ("rut", "12.345.678-9", "12.345.678-9"),  # wrong check digit: kept, validation flags it
    ("amount", "$ 1.234.567", 1234567),
    ("amount", "1.234,50", 1234.5),
    ("amount", "mil pesos", "mil pesos"),
    ("date", "15/01/2026", "2026-01-15"),
    ("date", "2026-01-15", "2026-01-15"),
    ("date", "31/02/2026", "31/02/2026"),
    ("trim", "  Juan   Pérez \n", "Juan Pérez"),
    ("upper", "Juan Pérez", "JUAN PÉREZ"),
    ("lower", "TEST-001", "test-001"),
    ("amount", 15000, 15000),  # not a string: never touched
    ("rut", None, None),
])
def test_normalize_value(kind: str, value: Any, expected: Any) -> None:
    assert schema_keywords.normalize_value(kind, value) == expected


def test_normalize_fields_reports_only_what_changed_and_leaves_the_input_alone() -> None:
    raw = {"rut_emisor": "12.345.678-5", "total": "15000", "otro": "x"}
    fields, changed = schema_keywords.normalize_fields(GOOD, raw)
    assert fields == {"rut_emisor": "12345678-5", "total": 15000, "otro": "x"}
    assert changed == {"rut_emisor": "rut", "total": "amount"}
    assert raw["total"] == "15000"


def test_for_model_drops_the_keywords_and_lets_every_field_be_null() -> None:
    schema = _schema(
        a={"type": "string", "x-normalize": "trim", "x-min-confidence": 0.8, "description": "Folio"},
        b={"type": ["number", "null"]},
        c={"enum": ["si", "no"], "type": "string"},
        d={"$ref": "#/$defs/x"},
    )
    before = copy.deepcopy(schema)
    sent = schema_keywords.for_model(schema)
    assert sent is not None
    assert sent["properties"]["a"] == {"type": ["string", "null"], "description": "Folio"}
    assert sent["properties"]["b"] == {"type": ["number", "null"]}
    assert sent["properties"]["c"] == {"enum": ["si", "no", None], "type": ["string", "null"]}
    assert sent["properties"]["d"] == {"$ref": "#/$defs/x"}
    assert schema == before  # the tenant's schema (what validates the answer) is unchanged
    assert schema_keywords.for_model(None) is None


def test_the_envelope_sent_to_the_model_carries_no_keyword() -> None:
    envelope = extraction_envelope(GOOD)
    text = repr(envelope)
    assert "x-normalize" not in text and "x-min-confidence" not in text
    assert envelope["properties"]["fields"]["required"] == ["rut_emisor", "total"]


def test_a_field_threshold_raises_the_bar_and_never_lowers_it() -> None:
    raised = _schema(a={"type": "string", "x-min-confidence": 0.95})
    issues = validate_fields(raised, {"a": "x"}, {"a": 0.9})
    assert [(i["field"], i["rule"]) for i in issues] == [("a", "low_confidence")]
    assert "0.95" in issues[0]["message"]
    lowered = _schema(a={"type": "string", "x-min-confidence": 0.1})
    # The organization-wide 0.70 still applies.
    assert [i["rule"] for i in validate_fields(lowered, {"a": "x"}, {"a": 0.5})] == ["low_confidence"]
    assert validate_fields(lowered, {"a": "x"}, {"a": 0.8}) == []


# ---------------------------------------------------------------------------- saving

def test_a_schema_with_malformed_keywords_is_refused_on_save_and_as_a_version(client, register) -> None:
    acct = register()
    bad = _schema(a={"type": "string", "x-min-confidence": 2})
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=bad", json=bad, headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"
    created = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=ok", json=GOOD, headers=acct.headers)
    assert created.status_code == 201, created.text
    response = client.post(f"/api/v1/schemas/{created.json()['id']}/versions?organization_id={acct.org}",
                           json=bad, headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


# ---------------------------------------------------------------------------- the worker

def test_the_worker_normalizes_and_applies_the_field_threshold(client, register) -> None:
    acct = register()
    schema = _schema(
        customer_name={"type": ["string", "null"], "x-normalize": "upper", "x-min-confidence": 0.95},
        invoice_number={"type": ["string", "null"], "x-normalize": "lower"},
        total_amount={"type": ["number", "null"]},
        document_type={"type": ["string", "null"]},
    )
    created = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=m2", json=schema, headers=acct.headers)
    assert created.status_code == 201, created.text
    project = acct.project()
    upload = client.post(
        f"/api/v1/documents?organization_id={acct.org}&project_id={project}&schema_id={created.json()['id']}",
        files={"file": ("m2.txt", b"Documento sintetico de prueba\nJuan Perez\nTEST-001\n", "text/plain")},
        headers=acct.headers,
    ).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    data = client.get(f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}",
                      headers=acct.headers).json()
    values = {f["name"]: f["value"] for f in data["fields"]}
    assert values["customer_name"] == "JUAN PÉREZ"
    assert values["invoice_number"] == "test-001"
    assert data["result"]["normalized_fields"] == {"customer_name": "upper", "invoice_number": "lower"}
    assert data["result"]["fields"]["customer_name"] == "Juan Pérez"  # the raw answer is kept
    low = {i["field"] for i in data["validation_issues"] if i["rule"] == "low_confidence"}
    assert "customer_name" in low  # 0.93 < its own 0.95, though above the global 0.70


class _Scripted:
    """A paid provider that answers in order (the last answer repeats)."""

    def __init__(self, *answers: dict[str, Any]) -> None:
        self.answers = list(answers)
        self.calls = 0

    def extract(self, text: str, schema: dict[str, Any], prompt_instructions: str | None = None) -> dict[str, Any]:
        self.calls += 1
        answer = self.answers[min(self.calls, len(self.answers)) - 1]
        return {**answer, "usage": {"prompt_tokens": 10, "completion_tokens": 2, "estimated": False}}


def test_a_repair_answer_is_normalized_too_and_recorded(client, register, monkeypatch) -> None:
    from app.core import settings
    from app.evaluation.pdfgen import digital_pdf

    monkeypatch.setattr(settings(), "llm_provider", "openai")
    acct = register()
    schema = _schema(total={"type": "number", "minimum": 0, "x-normalize": "amount"})
    assert client.post(f"/api/v1/schemas?organization_id={acct.org}&name=t", json=schema,
                       headers=acct.headers).status_code == 201
    provider = _Scripted({"fields": {"total": "ilegible"}, "confidence": {"total": 0.99}},
                         {"fields": {"total": "$100.00"}, "confidence": {"total": 0.99}})
    monkeypatch.setattr(worker, "llm", lambda: provider)
    upload = acct.upload(acct.project(), digital_pdf([["Factura sintetica", "Total Due: $100.00"]])).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    assert provider.calls == 2  # the extraction and its repair
    data = client.get(f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}",
                      headers=acct.headers).json()
    assert {f["name"]: f["value"] for f in data["fields"]}["total"] == 100
    assert data["result"]["normalized_fields"] == {"total": "amount"}
    assert data["result"]["fields"]["total"] == "ilegible"  # the first raw answer is kept
    assert not [i for i in data["validation_issues"] if i["rule"] == "schema"]


# ---------------------------------------------------------------------------- preview endpoint

def _preview(acct: Any, schema: Any, document_id: str | None = None, headers: Any = None) -> Any:
    url = f"/api/v1/schemas/preview?organization_id={acct.org}"
    if document_id:
        url += f"&document_id={document_id}"
    return acct.client.post(url, json=schema, headers=headers or acct.headers)


def _processed(acct: Any) -> str:
    upload = acct.upload(acct.project()).json()
    worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
    return str(upload["document_id"])


def test_preview_of_a_valid_schema_without_a_document(client, register) -> None:
    acct = register()
    body = _preview(acct, GOOD).json()
    assert body == {"valid": True, "problems": [], "strict_output": True, "document": None}
    loose = {"type": "object", "properties": {"a": {"type": "string"}}}
    assert _preview(acct, loose).json()["strict_output"] is False


def test_preview_names_the_field_that_would_be_refused(client, register) -> None:
    acct = register()
    schema = _schema(folio={"type": "string", "pattern": "(a+)+"}, ok={"type": "string"},
                     monto={"type": "number", "x-normalize": "magic"})
    body = _preview(acct, schema).json()
    assert body["valid"] is False and body["document"] is None
    assert sorted(p["field"] for p in body["problems"]) == ["folio", "monto"]
    assert all(p["problem"] for p in body["problems"])


def test_preview_reports_a_problem_outside_any_field_without_a_name(client, register) -> None:
    acct = register()
    body = _preview(acct, {"type": "object", "properties": {"a": {"type": "string"}}, "required": "a"}).json()
    assert body["valid"] is False and [p["field"] for p in body["problems"]] == [None]
    body = _preview(acct, {"type": "array"}).json()
    assert body["problems"] == [{"field": None, "problem": "not an object schema"}]


def test_preview_attributes_a_broken_definition_to_the_field_that_uses_it() -> None:
    schema = {**_schema(a={"$ref": "#/$defs/x"}, b={"type": "string"}),
              "$defs": {"x": {"type": "string", "pattern": "(\\w*\\s?)*"}}}
    assert [p["field"] for p in field_problems(schema)] == ["a"]
    fine = {**_schema(a={"$ref": "#/$defs/x"}), "$defs": {"x": {"type": "string"}}}
    assert field_problems(fine) == []


def test_preview_against_a_document_uses_its_last_extraction_and_saves_nothing(client, register) -> None:
    acct = register()
    doc = _processed(acct)
    schema = _schema(
        customer_name={"type": ["string", "null"], "x-normalize": "upper"},
        invoice_number={"type": ["string", "null"], "pattern": "^F-"},
        fecha={"type": ["string", "null"]},
    )
    with SessionLocal() as db:
        runs_before = db.scalar(select(func.count()).select_from(ExtractionRun))
        versions_before = db.scalar(select(func.count()).select_from(ExtractionSchemaVersion))
    response = _preview(acct, schema, doc)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["valid"] is True
    document = body["document"]
    assert document["document_id"] == doc and document["run_id"]
    rows = {row["name"]: row for row in document["fields"]}
    assert rows["customer_name"]["value"] == "Juan Pérez"
    assert rows["customer_name"]["normalized_value"] == "JUAN PÉREZ"
    assert rows["customer_name"]["normalization"] == "upper"
    assert [i["rule"] for i in rows["invoice_number"]["issues"]] == ["schema"]
    assert {i["rule"] for i in rows["total_amount"]["issues"]} >= {"unexpected_field", "low_confidence"}
    assert rows["customer_name"]["review_threshold"] == pytest.approx(0.70)
    assert document["missing"] == ["fecha"]
    assert document["requires_review"] is True
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ExtractionRun)) == runs_before
        assert db.scalar(select(func.count()).select_from(ExtractionSchemaVersion)) == versions_before
        assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "schema.preview")) >= 1
    # The stored extraction is untouched.
    stored = client.get(f"/api/v1/documents/{doc}/extraction?organization_id={acct.org}", headers=acct.headers).json()
    assert {f["name"]: f["value"] for f in stored["fields"]}["customer_name"] == "Juan Pérez"


def test_an_invalid_schema_is_never_run_against_the_document(client, register) -> None:
    acct = register()
    doc = _processed(acct)
    body = _preview(acct, _schema(a={"type": "nope"}), doc).json()
    assert body["valid"] is False and body["document"] is None


def test_preview_of_a_document_without_a_completed_extraction(client, register) -> None:
    acct = register()
    upload = acct.upload(acct.project()).json()  # queued, never processed
    response = _preview(acct, GOOD, upload["document_id"])
    assert response.status_code == 404 and response.json()["detail"] == "EXTRACTION_NOT_FOUND"


def test_preview_is_rate_limited(client, register, monkeypatch) -> None:
    from app.routers import schemas as schemas_router

    buckets: list[str] = []
    monkeypatch.setattr(schemas_router, "enforce", lambda request, bucket, limit: buckets.append(bucket))
    acct = register()
    assert _preview(acct, GOOD).status_code == 200
    assert buckets == ["schema_preview"]


# ---------------------------------------------------------------------------- isolation

def test_another_organization_cannot_preview_against_a_foreign_document(client, register) -> None:
    a, b = register("org-a"), register("org-b")
    doc = _processed(a)
    # B under its own organization: the document does not exist for it.
    response = _preview(b, GOOD, doc)
    assert response.status_code == 404 and response.json()["detail"] == "DOCUMENT_NOT_FOUND"
    # B naming A's organization: not a member.
    response = client.post(f"/api/v1/schemas/preview?organization_id={a.org}&document_id={doc}",
                           json=GOOD, headers=b.headers)
    assert response.status_code == 403
    # A foreign id answers exactly like a missing one.
    missing = _preview(b, GOOD, "00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404 and missing.json() == {"detail": "DOCUMENT_NOT_FOUND"}
    # Even with an invalid schema the document is checked first, so nothing tells B it exists.
    response = _preview(b, _schema(a={"type": "nope"}), doc)
    assert response.status_code == 404


def test_a_deleted_document_cannot_be_previewed(client, register) -> None:
    acct = register()
    doc = _processed(acct)
    assert client.delete(f"/api/v1/documents/{doc}?organization_id={acct.org}", headers=acct.headers).status_code == 204
    response = _preview(acct, GOOD, doc)
    assert response.status_code == 404 and response.json()["detail"] == "DOCUMENT_NOT_FOUND"


def test_an_api_key_needs_documents_read_to_preview_against_a_document(client, register) -> None:
    acct = register()
    doc = _processed(acct)
    key = client.post(f"/api/v1/api-keys?organization_id={acct.org}&name=schemas-only", json=["schemas:read"],
                      headers=acct.headers).json()
    key_headers = {"Authorization": f"Bearer {key['key']}"}
    assert _preview(acct, GOOD, headers=key_headers).status_code == 200
    response = _preview(acct, GOOD, doc, headers=key_headers)
    assert response.status_code == 403 and response.json()["detail"] == "INSUFFICIENT_SCOPE"
    other = register("other")
    response = client.post(f"/api/v1/schemas/preview?organization_id={other.org}", json=GOOD, headers=key_headers)
    assert response.status_code == 403
