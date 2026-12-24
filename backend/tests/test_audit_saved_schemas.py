"""scripts/audit_saved_schemas.py lists saved schema versions that the save checks would refuse now
(mejora 73, QA note on #199), without printing the schemas or changing anything."""

import importlib.util
import json
import uuid
from pathlib import Path

from app.db import SessionLocal
from app.models import ExtractionSchemaVersion

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "audit_saved_schemas.py"
GOOD = {"type": "object", "properties": {"invoice_number": {"type": "string"}}}


def _script():
    spec = importlib.util.spec_from_file_location("audit_saved_schemas", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _saved_bad_version(schema_id: str, json_schema: dict) -> None:
    # Written straight to the database, as a version saved before the API checked schemas would be.
    with SessionLocal() as db:
        db.add(ExtractionSchemaVersion(schema_id=uuid.UUID(schema_id), version=2, json_schema=json_schema))
        db.commit()


def test_it_lists_refused_versions_and_nothing_else(client, register, capsys) -> None:
    acct = register()
    good = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=good", json=GOOD, headers=acct.headers)
    bad = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=bad", json=GOOD, headers=acct.headers)
    assert good.status_code == bad.status_code == 201
    secret = "do-not-print-me"
    _saved_bad_version(bad.json()["id"], {"type": "object", "properties": {
        secret: {"type": "string", "pattern": "("}, "x": {"$ref": "https://example.com/s.json"}}})

    assert _script().main() == 1
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    mine = [line for line in lines if line.get("organization_id") == acct.org]
    assert len(mine) == 1
    assert mine[0]["schema_id"] == bad.json()["id"] and mine[0]["version"] == 2
    assert mine[0]["latest"] is True and mine[0]["active"] is True
    assert mine[0]["reason"] == "has a reference outside the schema"
    assert lines[-1]["refused_versions"] >= 1
    assert secret not in json.dumps(lines)


def test_a_reason_never_quotes_the_schema(client, register, capsys) -> None:
    # A broken pattern and an enum entry that fail check_schema: jsonschema's own message would quote them.
    acct = register()
    saved = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=bad", json=GOOD, headers=acct.headers)
    secret = "secret-pattern-text"
    _saved_bad_version(saved.json()["id"], {"type": "object", "properties": {
        "a": {"type": "string", "pattern": f"({secret}"}}})

    assert _script().main() == 1
    out = capsys.readouterr().out
    mine = [json.loads(line) for line in out.splitlines() if acct.org in line]
    assert len(mine) == 1 and mine[0]["reason"] == "not valid JSON Schema (format check failed)"
    assert secret not in out


def test_a_clean_database_exits_zero(client, register, capsys, monkeypatch) -> None:
    module = _script()
    monkeypatch.setattr(module, "schema_problem", lambda _schema: None)
    assert module.main() == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {"refused_versions": 0, "refused_latest_active": 0}
