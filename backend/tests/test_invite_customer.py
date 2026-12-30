"""scripts/invite_customer.py: an operator creates a customer's organization and invites its owner.
Datos sintéticos."""

import importlib.util
import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app import notifications
from app.core import settings
from app.db import SessionLocal
from app.models import AuditLog, Invitation, Organization
from app.notifications import ConsoleEmailProvider
from tests.conftest import PASSWORD

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "invite_customer.py"
CUSTOMER, OWNER = "Estudio Ejemplo", "duena@example.com"


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("invite_customer", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(capsys: Any, operator: str, *extra: str, code: int = 0) -> dict[str, Any]:
    args = ["--organization", CUSTOMER, "--email", OWNER, "--operator-email", operator, *extra]
    assert _script().main(args) == code
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _customers() -> list[str]:
    with SessionLocal() as db:
        return [str(i) for i in db.scalars(select(Organization.id).where(Organization.name == CUSTOMER))]


def _token(link: str) -> str:
    return link.split("token=", 1)[1]


def test_without_yes_it_only_says_what_it_would_do(client: Any, register: Any, capsys: Any) -> None:
    operator = register("operator")
    report = _run(capsys, operator.email, "--print-link")
    assert report == {
        "applied": False, "action": "create_organization", "organization": CUSTOMER, "organization_id": None,
        "email": OWNER, "invited_by": operator.email,
    }
    assert _customers() == [] and ConsoleEmailProvider.sent == []


def test_the_invited_owner_registers_into_the_new_organization(
    client: Any, register: Any, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    operator = register("operator")
    monkeypatch.setattr(settings(), "registration_mode", "invitation")
    report = _run(capsys, operator.email, "--yes")
    assert report["applied"] is True and report["delivery"] == "logged" and "link" not in report
    assert _customers() == [report["organization_id"]]
    to, subject, body = ConsoleEmailProvider.sent[-1]
    assert to == OWNER and CUSTOMER in subject and operator.email in body
    match = re.search(r"token=([\w-]+)", body)
    assert match is not None

    created = client.post("/api/v1/auth/register", json={
        "email": OWNER, "password": PASSWORD, "invitation_token": match.group(1),
    })
    client.cookies.clear()
    assert created.status_code == 201, created.text
    mine = client.get(
        "/api/v1/organizations", headers={"Authorization": f"Bearer {created.json()['access_token']}"}
    ).json()
    assert mine == [{"id": report["organization_id"], "name": CUSTOMER, "role": "OWNER"}]
    with SessionLocal() as db:
        actions = set(db.scalars(
            select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(report["organization_id"]))
        ))
    assert {"organization.create", "invitation.create", "invitation.accept"} <= actions


def test_running_it_again_renews_the_link_instead_of_repeating_the_organization(
    client: Any, register: Any, capsys: Any
) -> None:
    operator = register("operator")
    first = _run(capsys, operator.email, "--yes", "--print-link")
    second = _run(capsys, operator.email, "--yes", "--print-link")
    assert second["action"] == "renew_invitation" and second["organization_id"] == first["organization_id"]
    assert _customers() == [first["organization_id"]]
    with SessionLocal() as db:
        statuses = {str(i.id): i.status.value for i in db.scalars(select(Invitation).where(Invitation.email == OWNER))}
    assert statuses == {first["invitation_id"]: "REVOKED", second["invitation_id"]: "PENDING"}

    def register_with(link: str) -> int:
        response = client.post("/api/v1/auth/register", json={
            "email": OWNER, "password": PASSWORD, "invitation_token": _token(link),
        })
        client.cookies.clear()
        return int(response.status_code)

    assert register_with(first["link"]) == 404
    assert register_with(second["link"]) == 201
    # Someone joined: the same name is now another customer's organization.
    assert _run(capsys, operator.email)["action"] == "create_organization"


def test_a_failed_email_is_reported_and_keeps_the_invitation(
    client: Any, register: Any, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken:
        def send(self, to: str, subject: str, body: str) -> None:
            raise OSError("no route to the mail server")

    operator = register("operator")
    monkeypatch.setattr(notifications, "email_provider", Broken())
    report = _run(capsys, operator.email, "--yes", "--print-link", code=1)
    assert report["delivery"] == "failed" and "invitations/accept?token=" in report["link"]
    assert _customers() == [report["organization_id"]]


@pytest.mark.parametrize(("option", "value"), [
    ("--operator-email", "nadie@example.com"),
    ("--email", "no-es-un-correo"),
    ("--organization", "  "),
])
def test_bad_arguments_change_nothing(client: Any, register: Any, option: str, value: str) -> None:
    operator = register("operator")
    values = {"--organization": CUSTOMER, "--email": OWNER, "--operator-email": operator.email, option: value}
    with pytest.raises(SystemExit) as exc:
        _script().main([part for pair in values.items() for part in pair] + ["--yes"])
    assert exc.value.code == 2
    assert _customers() == [] and ConsoleEmailProvider.sent == []
