"""Malformed JSON Schemas: refused when saved, and reported (not crashing the job) when an old one is used."""
from __future__ import annotations

import pytest

from app.validation import _schema_issues

BAD = [
    {"type": "object", "properties": {"a": {"type": "nope"}}},
    {"type": "object", "properties": {"a": {"type": "string", "pattern": "("}}},
    {"type": "object", "properties": {"a": {"type": "string", "minLength": "x"}}},
]


@pytest.mark.parametrize("schema", BAD)
def test_a_malformed_schema_is_refused_when_created(client, register, schema) -> None:
    acct = register()
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=bad", json=schema,
                           headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


def test_a_malformed_schema_is_refused_as_a_new_version(client, register) -> None:
    acct = register()
    created = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=ok",
                          json={"type": "object", "properties": {"a": {"type": "string"}}}, headers=acct.headers)
    assert created.status_code == 201
    schema_id = created.json()["id"]
    response = client.post(f"/api/v1/schemas/{schema_id}/versions?organization_id={acct.org}",
                           json=BAD[0], headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


@pytest.mark.parametrize("schema", BAD)
def test_a_malformed_saved_schema_is_an_issue_not_a_crash(schema) -> None:
    assert _schema_issues(schema, {"a": "x"}) == [
        {"field": None, "rule": "schema", "message": "SCHEMA_DEFINITION_INVALID"}]


def test_a_valid_schema_still_reports_field_errors() -> None:
    issues = _schema_issues({"type": "object", "properties": {"a": {"type": "integer"}}}, {"a": "x"})
    assert [i["field"] for i in issues] == ["a"]
