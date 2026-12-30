"""scripts/set_plan.py: the operator activates, renews and ends plans sold by bank transfer. Datos sintéticos."""

import importlib.util
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app import plans
from app.core import settings
from app.db import SessionLocal
from app.models import (
    AuditLog,
    BillingTransaction,
    Organization,
    OrganizationMember,
    OrganizationSubscription,
    Role,
    User,
    as_aware_utc,
    utcnow,
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "set_plan.py"


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("set_plan", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(capsys: Any, *args: str, code: int = 0) -> dict[str, Any]:
    capsys.readouterr()
    assert _script().main(list(args)) == code
    return json.loads(capsys.readouterr().out)


def _state(org: str) -> tuple[OrganizationSubscription | None, list[BillingTransaction], list[AuditLog]]:
    org_id = uuid.UUID(org)
    with SessionLocal() as db:
        return (
            db.scalars(select(OrganizationSubscription).where(
                OrganizationSubscription.organization_id == org_id)).one_or_none(),
            list(db.scalars(select(BillingTransaction).where(BillingTransaction.organization_id == org_id))),
            list(db.scalars(select(AuditLog).where(
                AuditLog.organization_id == org_id, AuditLog.action == "billing.plan.set_by_operator"))),
        )


def _subscription(org: str) -> OrganizationSubscription:
    sub = _state(org)[0]
    assert sub is not None
    return sub


def _period_end(org: str) -> datetime:
    end = _subscription(org).current_period_end
    assert end is not None
    return as_aware_utc(end)


def _last_day(org: str) -> datetime:
    return _period_end(org).astimezone(ZoneInfo("America/Santiago"))


def _day(days: int) -> str:
    return (utcnow() + timedelta(days=days)).date().isoformat()


SALE = ("--plan", "professional", "--reference", "TRF-0001", "--amount", "141550")


def test_without_yes_it_only_shows_the_change(register: Any, capsys: Any) -> None:
    acct = register()
    report = _run(capsys, "--organization-id", acct.org, *SALE)
    assert report["written"] is False
    assert (report["before"]["plan"], report["after"]["plan"]) == ("FREE", "PROFESSIONAL")
    assert report["sale"] == {"reference": "TRF-0001", "amount": "141550", "currency": "CLP"}
    assert _state(acct.org) == (None, [], [])


def test_a_sale_activates_the_plan_and_the_customer_sees_it(
    register: Any, client: Any, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    acct = register()
    other = register("other")
    monkeypatch.setattr(settings(), "environment", "production")
    until = _day(200)
    report = _run(capsys, "--owner-email", acct.email.upper(), *SALE, "--cycle", "annual", "--until", until, "--yes")
    assert report["written"] is True

    sub, sales, audits = _state(acct.org)
    assert sub is not None
    assert (sub.plan, sub.status, sub.billing_cycle, sub.payment_provider) == (
        "PROFESSIONAL", "active", "annual", "manual")
    assert _last_day(acct.org).strftime("%Y-%m-%d %H:%M:%S") == f"{until} 23:59:59"  # the whole day in Chile
    assert [(t.provider, t.kind, t.external_tx_id, t.amount_cents, t.currency, t.status) for t in sales] == [
        ("manual", "manual_sale", "TRF-0001", 141550, "CLP", "succeeded")]
    assert [(a.actor_id, a.metadata_["previous_plan"], a.metadata_["plan"], a.metadata_["reference"])
            for a in audits] == [(None, "FREE", "PROFESSIONAL", "TRF-0001")]
    with SessionLocal() as db:
        org = db.get(Organization, uuid.UUID(acct.org))
        assert org is not None and plans.canonical_plan(org.plan) == "PROFESSIONAL"

    view = client.get(f"/api/v1/billing/subscription?organization_id={acct.org}", headers=acct.headers).json()
    assert (view["plan"]["code"], view["payment_provider"]) == ("PROFESSIONAL", "manual")
    listed = client.get(f"/api/v1/billing/transactions?organization_id={acct.org}", headers=acct.headers).json()
    assert [t["kind"] for t in listed["transactions"]] == ["manual_sale"]
    assert _state(other.org) == (None, [], [])


def test_the_reference_records_a_sale_once(register: Any, capsys: Any) -> None:
    acct = register()
    command = ("--organization-id", acct.org, *SALE, "--yes")
    _run(capsys, *command)
    end = _period_end(acct.org)
    again = _run(capsys, *command)
    assert (again["already_recorded"], again["written"]) == (True, False)
    for changed in (
        ("--plan", "BUSINESS", "--reference", "trf-0001", "--amount", "141550"),
        ("--plan", "PROFESSIONAL", "--reference", "TRF-0001", "--amount", "1"),
        (*SALE, "--until", _day(300)),
    ):
        assert "referencia" in _run(capsys, "--organization-id", acct.org, *changed, "--yes", code=2)["error"]
    _, sales, audits = _state(acct.org)
    assert (len(sales), len(audits)) == (1, 1)
    assert _subscription(acct.org).plan == "PROFESSIONAL" and _period_end(acct.org) == end


def test_renewing_before_the_end_keeps_the_days_already_paid(register: Any, capsys: Any) -> None:
    acct = register()
    first_end = utcnow() + timedelta(days=10)
    _run(capsys, "--organization-id", acct.org, "--plan", "STARTER", "--until", first_end.date().isoformat(), "--yes")
    _run(capsys, "--organization-id", acct.org, "--plan", "STARTER",
         "--reference", "TRF-0002", "--amount", "46550", "--yes")
    expected = plans.paid_period_end("monthly", datetime(*first_end.timetuple()[:3], tzinfo=UTC)).date()
    assert _last_day(acct.org).date() == expected


def test_a_manual_sale_clears_a_previous_cancellation(register: Any, client: Any, capsys: Any) -> None:
    acct = register()
    _run(capsys, "--organization-id", acct.org, "--plan", "STARTER", "--yes")
    assert client.post(
        f"/api/v1/billing/subscription/cancel?organization_id={acct.org}", json={"immediate": True},
        headers=acct.headers,
    ).json()["plan"]["code"] == "FREE"
    _run(capsys, "--organization-id", acct.org, "--plan", "STARTER", "--yes")
    sub = _subscription(acct.org)
    assert (sub.status, sub.cancel_at_period_end) == ("active", False)


def test_free_ends_the_service(register: Any, capsys: Any) -> None:
    acct = register()
    _run(capsys, "--organization-id", acct.org, "--plan", "BUSINESS", "--yes")
    _run(capsys, "--organization-id", acct.org, "--plan", "FREE", "--yes")
    sub = _subscription(acct.org)
    assert (sub.plan, sub.status, sub.payment_provider) == ("FREE", "active", "none")
    assert "FREE" in _run(capsys, "--organization-id", acct.org, "--plan", "FREE", "--until", _day(5), code=2)["error"]


def test_an_owner_of_several_organizations_has_to_choose(register: Any, capsys: Any) -> None:
    acct = register("first")
    second = register("second")
    with SessionLocal() as db:
        user_id = db.scalars(select(User.id).where(User.email == acct.email)).one()
        db.add(OrganizationMember(organization_id=uuid.UUID(second.org), user_id=user_id, role=Role.owner))
        db.commit()
    report = _run(capsys, "--owner-email", acct.email, "--plan", "STARTER", "--yes", code=2)
    assert {o["organization_id"] for o in report["organizations"]} == {acct.org, second.org}
    assert _state(acct.org)[0] is None and _state(second.org)[0] is None
    # A member who is not the owner does not count.
    assert _run(capsys, "--owner-email", second.email, "--plan", "STARTER")["organization_id"] == second.org
    assert "error" in _run(capsys, "--owner-email", "nobody@example.com", "--plan", "STARTER", code=2)
    assert "error" in _run(capsys, "--organization-id", str(uuid.uuid4()), "--plan", "STARTER", code=2)


def test_agreed_enterprise_limits(register: Any, client: Any, capsys: Any) -> None:
    acct = register()
    target = ("--organization-id", acct.org, "--plan")
    _run(capsys, *target, "ENTERPRISE", "--custom-limits", '{"max_users": 250, "max_documents": null}', "--yes")
    view = client.get(f"/api/v1/billing/subscription?organization_id={acct.org}", headers=acct.headers).json()
    assert (view["plan"]["max_users"], view["plan"]["max_documents"]) == (250, None)
    _run(capsys, *target, "ENTERPRISE", "--yes")  # a renewal keeps what was agreed
    assert _subscription(acct.org).custom_limits == {"max_users": 250, "max_documents": None}
    _run(capsys, *target, "BUSINESS", "--yes")
    assert _subscription(acct.org).custom_limits is None


@pytest.mark.parametrize("raw", [
    "no json", "[1]", '{"max_usuarios": 5}', '{"code": "FREE"}', '{"max_users": "5"}', '{"max_users": true}',
    '{"max_users": -1}', '{"max_upload_bytes": null}', '{"features": "all"}', '{"features": ["webhook"]}', '{"monthly_price_usd": Infinity}',
])
def test_invalid_limits_write_nothing(register: Any, capsys: Any, raw: str) -> None:
    acct = register()
    target = ("--organization-id", acct.org, "--custom-limits", raw, "--yes", "--plan")
    assert "error" in _run(capsys, *target, "ENTERPRISE", code=2)
    assert _state(acct.org)[0] is None


def test_limits_are_only_for_enterprise(register: Any, capsys: Any) -> None:
    acct = register()
    assert "ENTERPRISE" in _run(capsys, "--organization-id", acct.org, "--plan", "STARTER",
                                "--custom-limits", '{"max_users": 5}', code=2)["error"]


@pytest.mark.parametrize(("amount", "currency", "stored"), [
    ("290000", "CLP", 290000), ("149", "USD", 14900), ("149.5", "USD", 14950), ("3.75", "UF", 375),
    ("290.000", "CLP", None), ("290,000", "CLP", None), ("1.500", "USD", None), ("0", "CLP", None),
    ("-5", "CLP", None), ("99999999999", "CLP", None), ("1e3", "USD", None),
])
def test_amounts_are_stored_in_the_minor_unit_or_refused(amount: str, currency: str, stored: int | None) -> None:
    script = _script()
    if stored is None:
        with pytest.raises(script.OperatorError):
            script.parse_amount(amount, currency)
    else:
        assert script.parse_amount(amount, currency) == stored


@pytest.mark.parametrize("args", [
    ("--reference", "TRF-9"), ("--amount", "1000"), ("--until", "2020-01-31"),
    ("--reference", "x" * 101, "--amount", "1000"),
])
def test_an_incomplete_or_past_request_is_refused(register: Any, capsys: Any, args: tuple[str, ...]) -> None:
    acct = register()
    assert "error" in _run(capsys, "--organization-id", acct.org, "--plan", "STARTER", *args, "--yes", code=2)
    assert _state(acct.org)[0] is None


def test_it_warns_when_a_gateway_subscription_is_left_behind(register: Any, capsys: Any) -> None:
    acct = register()
    with SessionLocal() as db:
        db.add(OrganizationSubscription(organization_id=uuid.UUID(acct.org), plan="STARTER",
                                        payment_provider="stripe", external_subscription_id="sub_1"))
        db.commit()
    report = _run(capsys, "--organization-id", acct.org, "--plan", "STARTER", "--yes")
    assert len(report["warnings"]) == 1 and "stripe" in report["warnings"][0]


def test_list_due_reports_and_cuts_nobody(register: Any, client: Any, capsys: Any) -> None:
    soon, later, ended, gone = (register(name) for name in ("soon", "later", "ended", "gone"))
    for acct, days in ((soon, 5), (later, 60), (ended, 5), (gone, 5)):
        _run(capsys, "--organization-id", acct.org, "--plan", "STARTER", "--until", _day(days), "--yes")
    with SessionLocal() as db:
        for acct in (ended, gone):
            sub = db.scalars(select(OrganizationSubscription).where(
                OrganizationSubscription.organization_id == uuid.UUID(acct.org))).one()
            sub.current_period_end = utcnow() - timedelta(days=2)
            sub.cancel_at_period_end = acct is gone  # already without service: nothing left to decide
        db.commit()
    register("free")

    due = _run(capsys, "--list-due", "10")["due"]
    assert [(d["organization_id"], d["ended"]) for d in due] == [(ended.org, True), (soon.org, False)]
    assert ended.email not in json.dumps(due)
    assert len(_run(capsys, "--list-due")["due"]) == 2
    assert len(_run(capsys, "--list-due", "90")["due"]) == 3
    view = client.get(f"/api/v1/billing/subscription?organization_id={ended.org}", headers=ended.headers).json()
    assert (view["status"], view["plan"]["code"]) == ("active", "STARTER")
