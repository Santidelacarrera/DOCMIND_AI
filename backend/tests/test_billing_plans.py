"""Who can change a plan and how a checkout behaves: in development the sandbox changes plans freely; anywhere
else a plan changes with a confirmed payment or through the operator. Datos sintéticos."""

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app import billing_providers, plans
from app.core import settings
from app.db import SessionLocal
from app.models import (
    BillingTransaction,
    Organization,
    OrganizationSubscription,
    Plan,
    as_aware_utc,
    utcnow,
)


def _call(acct: Any, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return acct.client.request(
        method, f"/api/v1/billing/{path}?organization_id={acct.org}", json=body, headers=acct.headers
    )


def _checkout(acct: Any, **over: Any) -> Any:
    return _call(acct, "POST", "checkout", {"target_plan": "STARTER", "currency": "CLP", **over})


def _event(acct: Any, event_type: str, provider: str = "sandbox", **data: Any) -> Any:
    raw = json.dumps({
        "event_id": f"evt_{uuid.uuid4().hex}", "event_type": event_type, "organization_id": acct.org, "data": data,
    }).encode()
    response = acct.client.post(
        f"/api/v1/billing/webhooks/{provider}", content=raw,
        headers={"Content-Type": "application/json",
                 "X-Billing-Signature": billing_providers.sign_webhook_payload(provider, raw)},
    )
    assert response.status_code == 200, response.text
    return response


def _update_subscription(acct: Any, **values: Any) -> None:
    with SessionLocal() as db:
        sub = db.scalars(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == uuid.UUID(acct.org))).one()
        for name, value in values.items():
            setattr(sub, name, value)
        db.commit()


def _transactions(acct: Any, kind: str = "checkout") -> list[BillingTransaction]:
    with SessionLocal() as db:
        return list(db.scalars(select(BillingTransaction).where(
            BillingTransaction.organization_id == uuid.UUID(acct.org), BillingTransaction.kind == kind)))


def _manual_subscription(acct: Any, plan: str = "BUSINESS") -> None:
    assert _call(acct, "PATCH", "subscription", {"plan": plan}).status_code == 200
    _update_subscription(acct, payment_provider="manual", current_period_end=utcnow() + timedelta(days=20))


@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings(), "environment", "production")


@pytest.fixture
def live_stripe(production: None, monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/customers"):
            return httpx.Response(200, json={"id": "cus_test_1"})
        return httpx.Response(200, json={"id": "cs_test_1", "url": "https://checkout.stripe.com/c/pay/cs_test_1"})

    monkeypatch.setattr(settings(), "billing_live_enabled", True)
    monkeypatch.setattr(settings(), "billing_provider", "stripe")
    monkeypatch.setattr(settings(), "stripe_secret_key", SecretStr("sk_test_mock"))
    monkeypatch.setattr(billing_providers.get_payment_adapter("stripe"), "http_transport", httpx.MockTransport(answer))


# ------------------------------------------------------------------ changing plan
def test_outside_development_the_plan_does_not_change_from_the_application(register: Any, production: None) -> None:
    acct = register()
    for body in ({"plan": "BUSINESS"}, {"billing_cycle": "annual"}, {"plan": "FREE", "alert_threshold_pct": 70}):
        refused = _call(acct, "PATCH", "subscription", body)
        assert (refused.status_code, refused.json()["detail"]) == (403, "PLAN_CHANGE_NOT_SELF_SERVICE")
    threshold = _call(acct, "PATCH", "subscription", {"alert_threshold_pct": 90})
    assert threshold.status_code == 200
    assert (threshold.json()["alert_threshold_pct"], threshold.json()["plan"]["code"]) == (90, "FREE")


def test_the_catalog_says_what_the_person_can_do_here(register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register()

    def flags() -> tuple[bool, bool]:
        body = _call(acct, "GET", "providers").json()
        return body["self_service_plan_changes"], body["online_payments_enabled"]

    assert flags() == (True, False)
    monkeypatch.setattr(settings(), "environment", "staging")
    assert flags() == (False, False)
    monkeypatch.setattr(settings(), "billing_live_enabled", True)
    assert flags() == (False, False)  # the sandbox never charges
    monkeypatch.setattr(settings(), "billing_provider", "stripe")
    assert flags() == (False, True)


# ------------------------------------------------------------------ checkout
def test_outside_development_checkout_needs_online_payments(register: Any, production: None) -> None:
    acct = register()
    for body in ({}, {"provider": "sandbox"}, {"provider": "stripe"}):
        refused = _checkout(acct, **body)
        assert (refused.status_code, refused.json()["detail"]) == (409, "ONLINE_PAYMENTS_DISABLED")
    assert _transactions(acct) == []


def test_with_online_payments_only_the_configured_gateway_is_accepted(register: Any, live_stripe: None) -> None:
    acct = register()
    for provider in ("sandbox", "mercadopago", "transbank"):
        refused = _checkout(acct, provider=provider)
        assert (refused.status_code, refused.json()["detail"]) == (422, "PAYMENT_PROVIDER_NOT_AVAILABLE")
    accepted = _checkout(acct)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["checkout_url"].startswith("https://checkout.stripe.com/")
    assert accepted.json()["live_charges_enabled"] is True


@pytest.mark.parametrize("plan", ["FREE", "ENTERPRISE"])
@pytest.mark.parametrize("cycle", ["monthly", "annual"])
def test_a_plan_without_a_price_has_no_checkout(register: Any, plan: str, cycle: str) -> None:
    refused = _checkout(register(), target_plan=plan, billing_cycle=cycle)
    assert (refused.status_code, refused.json()["detail"]) == (422, "PLAN_NOT_PURCHASABLE_ONLINE")


def test_a_failed_checkout_is_tried_again(register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register()
    adapter = billing_providers.get_payment_adapter("sandbox")
    for body in ({}, {"idempotency_key": "caller-key-01"}):
        monkeypatch.setattr(adapter, "outage_simulated", True)
        for _ in range(2):  # still down: it says so again instead of answering with the failed attempt
            down = _checkout(acct, **body)
            assert (down.status_code, down.json()["detail"]) == (503, "PAYMENT_PROVIDER_UNAVAILABLE")
        monkeypatch.setattr(adapter, "outage_simulated", False)
        first, second = _checkout(acct, **body), _checkout(acct, **body)
        assert first.status_code == second.status_code == 200, first.text
        assert (first.json()["status"], first.json()["idempotent_replay"]) == ("pending", False)
        assert first.json()["checkout_url"].startswith("https://")
        assert second.json()["idempotent_replay"] is True
        assert second.json()["transaction_id"] == first.json()["transaction_id"]
    # The caller's key is unique per organization: its failed row became the session's.
    own_key = [t for t in _transactions(acct) if t.idempotency_key == "caller-key-01"]
    assert [(t.status, t.error_code) for t in own_key] == [("pending", None)]


def test_a_repeated_checkout_returns_the_open_session_only_for_a_while(register: Any) -> None:
    acct = register()
    first = _checkout(acct).json()
    assert _checkout(acct).json()["transaction_id"] == first["transaction_id"]
    # Another currency, plan or cycle is another purchase.
    other = {_checkout(acct, **body).json()["transaction_id"]
             for body in ({"currency": "USD"}, {"target_plan": "BUSINESS"}, {"billing_cycle": "annual"})}
    assert len(other | {first["transaction_id"]}) == 4
    with SessionLocal() as db:
        tx = db.get(BillingTransaction, uuid.UUID(first["transaction_id"]))
        assert tx is not None
        tx.created_at = utcnow() - timedelta(minutes=6)
        db.commit()
    later = _checkout(acct).json()
    assert later["idempotent_replay"] is False and later["external_tx_id"] != first["external_tx_id"]


@pytest.mark.parametrize("closed_by", ["cancel", "payment", "gateway_cancel"])
def test_contracting_again_after_a_payment_or_cancellation_opens_a_new_session(register: Any, closed_by: str) -> None:
    acct = register()
    first = _checkout(acct).json()
    if closed_by == "cancel":
        assert _call(acct, "POST", "subscription/cancel", {"immediate": True}).status_code == 200
    else:
        _event(acct, "payment.succeeded" if closed_by == "payment" else "subscription.canceled", plan_code="STARTER")
    again = _checkout(acct).json()
    assert again["idempotent_replay"] is False and again["external_tx_id"] != first["external_tx_id"]
    assert _checkout(acct).json()["transaction_id"] == again["transaction_id"]  # and that one is still idempotent


def test_a_key_of_another_movement_is_not_a_checkout(register: Any) -> None:
    acct = register()
    _event(acct, "payment.failed")
    movement = _transactions(acct, "payment_failed")[0]
    refused = _checkout(acct, idempotency_key=movement.idempotency_key)
    assert (refused.status_code, refused.json()["detail"]) == (409, "IDEMPOTENCY_KEY_CONFLICT")
    assert _transactions(acct, "payment_failed")[0].external_tx_id == movement.external_tx_id


# ------------------------------------------------------------------ refunds
def test_outside_development_a_refund_is_the_operators(register: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    acct = register()
    _event(acct, "payment.succeeded", plan_code="STARTER", amount_cents=46550, currency="CLP")
    paid = _transactions(acct, "payment_succeeded")[0]
    monkeypatch.setattr(settings(), "environment", "production")
    refused = _call(acct, "POST", "refund", {"transaction_id": str(paid.id)})
    assert (refused.status_code, refused.json()["detail"]) == (403, "REFUND_REQUIRES_OPERATOR")
    assert _transactions(acct, "payment_succeeded")[0].status == "succeeded"


# ------------------------------------------------------------------ cancellation at period end
def test_a_cancellation_at_period_end_applies_when_the_period_ends(register: Any) -> None:
    acct = register()
    assert _call(acct, "PATCH", "subscription", {"plan": "PROFESSIONAL"}).status_code == 200
    _update_subscription(acct, current_period_end=utcnow() + timedelta(days=3))
    canceled = _call(acct, "POST", "subscription/cancel", {"immediate": False}).json()
    assert (canceled["status"], canceled["plan"]["code"], canceled["cancel_at_period_end"]) == (
        "active", "PROFESSIONAL", True)

    _update_subscription(acct, current_period_end=utcnow() - timedelta(minutes=1))
    view = _call(acct, "GET", "subscription").json()
    assert (view["status"], view["plan"]["code"], view["configured_plan"]) == ("canceled", "FREE", "PROFESSIONAL")
    catalog = _call(acct, "GET", "plans").json()
    assert (catalog["current_plan"], catalog["subscription_status"]) == ("FREE", "canceled")
    usage = _call(acct, "GET", "usage").json()
    assert (usage["plan"]["code"], usage["subscription_status"]) == ("FREE", "canceled")
    assert any(a.get("detail") == "subscription_canceled" for a in usage["alerts"])

    reconciled = _call(acct, "POST", "reconcile").json()
    assert (reconciled["repaired"], reconciled["status"], reconciled["effective_plan"]) == (True, "canceled", "FREE")
    with SessionLocal() as db:
        org = db.get(Organization, uuid.UUID(acct.org))
        assert org is not None and org.plan == Plan.free

    _event(acct, "subscription.renewed", plan_code="PROFESSIONAL")
    renewed = _call(acct, "GET", "subscription").json()
    assert (renewed["status"], renewed["plan"]["code"]) == ("active", "PROFESSIONAL")


def test_an_ended_period_without_a_cancellation_cuts_nobody(register: Any) -> None:
    acct = register()
    assert _call(acct, "PATCH", "subscription", {"plan": "STARTER"}).status_code == 200
    _update_subscription(acct, current_period_end=utcnow() - timedelta(days=40))
    view = _call(acct, "GET", "subscription").json()
    assert (view["status"], view["plan"]["code"]) == ("active", "STARTER")


@pytest.mark.parametrize(("cycle", "days"), [("monthly", (28, 31)), ("annual", (365, 366))])
def test_a_payment_covers_its_whole_cycle(register: Any, cycle: str, days: tuple[int, int]) -> None:
    """A cancellation at period end right after paying keeps everything that was paid."""
    acct = register()
    _event(acct, "payment.succeeded", plan_code="STARTER", billing_cycle=cycle)
    view = _call(acct, "POST", "subscription/cancel", {"immediate": False}).json()
    assert view["plan"]["code"] == "STARTER"
    left = as_aware_utc(datetime.fromisoformat(view["current_period_end"])) - utcnow()
    assert timedelta(days=days[0] - 1) < left <= timedelta(days=days[1])


def test_the_paid_period_ends_on_the_same_day_or_the_last_of_a_shorter_month() -> None:
    def end(cycle: str, day: str) -> str:
        return plans.paid_period_end(cycle, datetime.fromisoformat(f"{day}T10:30:00+00:00")).isoformat()

    assert end("monthly", "2027-01-15") == "2027-02-15T10:30:00+00:00"
    assert end("monthly", "2027-01-31") == "2027-02-28T10:30:00+00:00"
    assert end("monthly", "2026-12-31") == "2027-01-31T10:30:00+00:00"
    assert end("annual", "2028-02-29") == "2029-02-28T10:30:00+00:00"
    assert end("annual", "2026-12-01") == "2027-12-01T10:30:00+00:00"


# ------------------------------------------------------------------ plans activated by the operator
@pytest.mark.parametrize("immediate", [True, False])
def test_a_manual_subscription_is_canceled_without_a_gateway(register: Any, immediate: bool) -> None:
    acct = register()
    _manual_subscription(acct)
    canceled = _call(acct, "POST", "subscription/cancel", {"immediate": immediate})
    assert canceled.status_code == 200, canceled.text
    body = canceled.json()
    assert body["payment_provider"] == "manual"
    expected = ("canceled", "FREE", False) if immediate else ("active", "BUSINESS", True)
    assert (body["status"], body["plan"]["code"], body["cancel_at_period_end"]) == expected


def test_a_manual_sale_is_not_refunded_from_the_application(register: Any) -> None:
    acct = register()
    with SessionLocal() as db:
        sale = BillingTransaction(
            organization_id=uuid.UUID(acct.org), provider="manual", external_tx_id="TRF-1",
            idempotency_key="manual:trf-1", kind="manual_sale", plan_code="STARTER", amount_cents=46550,
            currency="CLP", status="succeeded",
        )
        db.add(sale)
        db.commit()
        sale_id = str(sale.id)
    refused = _call(acct, "POST", "refund", {"transaction_id": sale_id})
    assert (refused.status_code, refused.json()["detail"]) == (403, "REFUND_REQUIRES_OPERATOR")


def test_only_a_confirmed_payment_replaces_a_manual_subscription(register: Any) -> None:
    acct = register()
    _manual_subscription(acct)
    assert _checkout(acct).status_code == 200  # an unpaid session changes nothing
    for event in ("subscription.canceled", "payment.failed", "subscription.plan_changed"):
        _event(acct, event, "stripe", plan_code="STARTER", subscription_id="sub_old")
    view = _call(acct, "GET", "subscription").json()
    assert (view["payment_provider"], view["status"], view["plan"]["code"], view["failed_payment_count"]) == (
        "manual", "active", "BUSINESS", 0)
    assert view["external_subscription_id"] is None
    assert _transactions(acct, "payment_failed")[0].status == "failed"  # still on record

    _event(acct, "payment.succeeded", "stripe", plan_code="STARTER", subscription_id="sub_new")
    view = _call(acct, "GET", "subscription").json()
    assert (view["payment_provider"], view["plan"]["code"], view["external_subscription_id"]) == (
        "stripe", "STARTER", "sub_new")


def test_agreed_limits_do_not_follow_to_another_plan(register: Any) -> None:
    acct = register()
    _manual_subscription(acct, "ENTERPRISE")
    _update_subscription(acct, custom_limits={"max_users": 700})
    assert _call(acct, "GET", "subscription").json()["plan"]["max_users"] == 700
    _event(acct, "payment.succeeded", plan_code="STARTER")
    assert _call(acct, "GET", "subscription").json()["plan"]["max_users"] == 10
