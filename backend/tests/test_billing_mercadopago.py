"""Mercado Pago's own notices with live charges on: signature, reading the resource from the API, matching it with
what the organization contracted, repeated and out-of-order notices. The API is a fake one in memory: no request
leaves the test. Datos sintéticos."""

import hashlib
import hmac
import json
import re
import time
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app import billing_providers, plans
from app.core import Settings, settings
from app.db import SessionLocal
from app.models import (
    BillingTransaction,
    BillingWebhookEvent,
    OrganizationSubscription,
    as_aware_utc,
    utcnow,
)

SECRET = "mp-secret-de-prueba-0123456789"
STARTER_CLP = 46_550  # 49 USD * 950, what the checkout asks for
CHARGE, PAYMENT = "6114264375", "19951521071"


class FakeMercadoPago:
    """The three resources a notice can name, plus creating and cancelling a subscription."""

    def __init__(self) -> None:
        self.preapproval: dict[str, dict[str, Any]] = {}
        self.authorized_payments: dict[str, dict[str, Any]] = {}
        self.payments: dict[str, dict[str, Any]] = {}
        self.requests: list[httpx.Request] = []
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host == "api.mercadopago.com"
        assert request.headers["authorization"] == "Bearer APP_USR-prueba"
        if self.down:
            return httpx.Response(503, json={})
        parts = request.url.path.strip("/").split("/")
        if request.method == "POST" and parts == ["preapproval"]:
            new = {**json.loads(request.content), "id": uuid.uuid4().hex, "version": 0}
            new["init_point"] = f"https://www.mercadopago.cl/subscriptions/checkout?preapproval_id={new['id']}"
            self.preapproval[new["id"]] = new
            return httpx.Response(201, json=new)
        store = {"preapproval": self.preapproval, "authorized_payments": self.authorized_payments,
                 "v1/payments": self.payments}["/".join(parts[:-1])]
        found = store.get(parts[-1])
        if found is None:
            return httpx.Response(404, json={"message": "not found"})
        if request.method == "PUT":
            if found["status"] == "cancelled":
                return httpx.Response(400, json={"message": "You can not modify a cancelled preapproval."})
            self.change(found, **json.loads(request.content))
        return httpx.Response(200, json=found)

    @staticmethod
    def change(subscription: dict[str, Any], **values: Any) -> None:
        subscription.update(values, version=subscription["version"] + 1, last_modified=utcnow().isoformat())

    def charge(self, subscription_id: str, *, charge: str = CHARGE, payment: str = PAYMENT, status: str = "approved",
               when: datetime | None = None, **over: Any) -> str:
        subscription = self.preapproval[subscription_id]
        self.authorized_payments[charge] = {
            "id": int(charge), "type": "scheduled", "preapproval_id": subscription_id, "status": "processed",
            "external_reference": subscription["external_reference"], "currency_id": "CLP",
            "transaction_amount": subscription["auto_recurring"]["transaction_amount"],
            "debit_date": (when or utcnow()).isoformat(timespec="milliseconds"),
            "payment": {"id": int(payment), "status": status}, **over,
        }
        self.payments[payment] = {
            "id": int(payment), "status": status, "currency_id": "CLP", "transaction_amount_refunded": 0,
            "transaction_amount": subscription["auto_recurring"]["transaction_amount"],
            "external_reference": subscription["external_reference"],
        }
        return charge


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeMercadoPago]:
    fake = FakeMercadoPago()
    cfg = settings()
    monkeypatch.setattr(cfg, "environment", "production")
    monkeypatch.setattr(cfg, "billing_live_enabled", True)
    monkeypatch.setattr(cfg, "billing_provider", "mercadopago")
    monkeypatch.setattr(cfg, "mercadopago_access_token", SecretStr("APP_USR-prueba"))
    monkeypatch.setattr(cfg, "mercadopago_webhook_secret", SecretStr(SECRET))
    monkeypatch.setattr(billing_providers.get_payment_adapter("mercadopago"), "http_transport", httpx.MockTransport(fake))
    yield fake


def _signature(resource_id: str | None, request_id: str | None, ts: str, secret: str = SECRET) -> str:
    text = (f"id:{resource_id.lower()};" if resource_id else "") + (f"request-id:{request_id};" if request_id else "")
    return f"ts={ts},v1={hmac.new(secret.encode(), f'{text}ts:{ts};'.encode(), hashlib.sha256).hexdigest()}"


def _notify(client: Any, topic: str, resource_id: str, **over: Any) -> httpx.Response:
    """One delivery, signed as Mercado Pago does. Each one has its own request id, also when it is a repetition."""
    request_id = over.get("request_id", str(uuid.uuid4()))
    ts = over.get("ts") or str(int(time.time() * 1000))
    headers = {"x-signature": over.get("signature") or _signature(resource_id, request_id, ts, over.get("secret", SECRET))}
    if request_id:
        headers["x-request-id"] = request_id
    body = over.get("body", {"type": topic, "action": "updated", "data": {"id": resource_id}, "live_mode": False})
    return client.post(
        "/api/v1/billing/webhooks/mercadopago", params={"data.id": over.get("url_id", resource_id), "type": topic},
        json=body, headers=headers,
    )


def _ok(response: httpx.Response, status: str | None = None) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    if status:
        assert response.json().get("status") == status, response.text
    return response.json()


def _paid(client: Any, charge: str = CHARGE) -> dict[str, Any]:
    return _ok(_notify(client, "subscription_authorized_payment", charge))


def _contract(acct: Any, plan: str = "STARTER", cycle: str = "monthly") -> str:
    response = acct.client.post(
        f"/api/v1/billing/checkout?organization_id={acct.org}", headers=acct.headers,
        json={"target_plan": plan, "billing_cycle": cycle, "currency": "CLP"},
    )
    assert response.status_code == 200, response.text
    return response.json()["external_tx_id"]


def _cancel(acct: Any, immediate: bool = False) -> httpx.Response:
    return acct.client.post(f"/api/v1/billing/subscription/cancel?organization_id={acct.org}", headers=acct.headers,
                            json={"immediate": immediate})


def _view(acct: Any) -> dict[str, Any]:
    data = acct.client.get(f"/api/v1/billing/subscription?organization_id={acct.org}", headers=acct.headers).json()
    return {"plan": data["plan"]["code"], "status": data["status"], "ends": data["cancel_at_period_end"]}


def _sub(acct: Any) -> OrganizationSubscription:
    with SessionLocal() as db:
        return db.scalars(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == uuid.UUID(acct.org))).one()


def _movements(acct: Any) -> list[tuple[str, str, int]]:
    """Everything but the checkouts, oldest first."""
    with SessionLocal() as db:
        rows = db.scalars(select(BillingTransaction).where(
            BillingTransaction.organization_id == uuid.UUID(acct.org), BillingTransaction.kind != "checkout",
        ).order_by(BillingTransaction.created_at))
        return [(t.kind, t.status, t.amount_cents) for t in rows]


def _events() -> list[tuple[str, str, str | None]]:
    with SessionLocal() as db:
        rows = db.scalars(select(BillingWebhookEvent).order_by(BillingWebhookEvent.created_at))
        return [(e.event_id, e.status, e.error_message) for e in rows]


ACTIVE = {"plan": "STARTER", "status": "active", "ends": False}
FREE = {"plan": "FREE", "status": "active", "ends": False}
CANCELED = {"plan": "FREE", "status": "canceled", "ends": False}


@pytest.fixture
def active(register: Any, api: FakeMercadoPago) -> tuple[Any, str]:
    """An organization with its first month paid ten days ago."""
    acct = register("mp")
    subscription = _contract(acct)
    api.change(api.preapproval[subscription], status="authorized")
    api.charge(subscription, when=utcnow() - timedelta(days=10))
    _paid(acct.client)
    assert _view(acct) == ACTIVE
    return acct, subscription


# ------------------------------------------------------------------ contracting and activating
def test_the_checkout_says_who_pays_and_which_organization(register: Any, api: FakeMercadoPago) -> None:
    acct = register("mp")
    sent = api.preapproval[_contract(acct)]
    assert sent["external_reference"] == acct.org and sent["payer_email"] == acct.email
    assert sent["reason"] == "DocMind AI STARTER" and sent["status"] == "pending"
    assert sent["auto_recurring"] == {
        "frequency": 1, "frequency_type": "months", "transaction_amount": STARTER_CLP, "currency_id": "CLP"}


def test_only_the_first_approved_charge_activates_the_plan(register: Any, api: FakeMercadoPago) -> None:
    acct = register("mp")
    subscription = _contract(acct)
    api.change(api.preapproval[subscription], status="authorized")  # a card was accepted, nothing was charged
    assert _ok(_notify(acct.client, "subscription_preapproval", subscription)) == {"received": True, "ignored": True}
    for status in ("pending", "in_process", "authorized"):
        api.charge(subscription, status=status)
        assert _paid(acct.client) == {"received": True, "ignored": True}
    assert _view(acct) == FREE and _movements(acct) == []

    charged = utcnow() - timedelta(hours=3)
    api.charge(subscription, when=charged)
    _paid(acct.client)
    assert _view(acct) == ACTIVE
    assert _movements(acct) == [("subscription_created", "succeeded", STARTER_CLP)]
    sub = _sub(acct)
    assert (sub.payment_provider, sub.external_subscription_id) == ("mercadopago", subscription)
    start, end = as_aware_utc(sub.current_period_start), as_aware_utc(sub.current_period_end)
    assert abs(start - charged) < timedelta(seconds=1) and end == plans.paid_period_end("monthly", start)


def test_the_annual_cycle_is_recognized(register: Any, api: FakeMercadoPago) -> None:
    acct = register("mp")
    api.charge(_contract(acct, "PROFESSIONAL", "annual"))
    _paid(acct.client)
    assert _view(acct)["plan"] == "PROFESSIONAL"
    sub = _sub(acct)
    assert sub.billing_cycle == "annual" and (sub.current_period_end - sub.current_period_start).days >= 365


def test_a_renewal_extends_the_period_and_a_late_older_charge_does_not_take_it_back(
    active: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, subscription = active
    api.charge(subscription, charge="7000000002", payment="8000000002")
    _paid(acct.client, "7000000002")
    end = _sub(acct).current_period_end
    api.charge(subscription, charge="7000000001", payment="8000000001", when=utcnow() - timedelta(days=5))
    _paid(acct.client, "7000000001")
    assert _sub(acct).current_period_end == end
    assert [m[0] for m in _movements(acct)] == ["subscription_created", "subscription_renewed", "subscription_renewed"]


def test_an_organization_does_not_see_another_ones_movements(active: tuple[Any, str], register: Any) -> None:
    other = register("otra")
    assert _view(other) == FREE and _movements(other) == []
    listed = other.client.get(f"/api/v1/billing/transactions?organization_id={other.org}", headers=other.headers).json()
    assert listed == {"transactions": [], "webhook_events": []}


# ------------------------------------------------------------------ signature
@pytest.fixture
def pending(register: Any, api: FakeMercadoPago) -> tuple[Any, str]:
    acct = register("mp")
    api.charge(_contract(acct))
    api.requests.clear()
    return acct, CHARGE


@pytest.mark.parametrize(("over", "code"), [
    ({"secret": "otra-clave"}, "SIGNATURE_MISMATCH"),
    ({"url_id": "6114264376"}, "SIGNATURE_MISMATCH"),  # signed for another id
    ({"url_id": "../v1/payments/1"}, "INVALID_WEBHOOK_PAYLOAD"),
    ({"url_id": "1;request-id:x"}, "INVALID_WEBHOOK_PAYLOAD"),
    ({"url_id": ["6114264375", "6114264376"]}, "INVALID_WEBHOOK_PAYLOAD"),
    ({"request_id": "a;ts:1"}, "INVALID_WEBHOOK_PAYLOAD"),
    ({"request_id": "x" * 129}, "INVALID_WEBHOOK_PAYLOAD"),
    ({"ts": str(int((time.time() - 4000) * 1000))}, "WEBHOOK_TIMESTAMP_OUT_OF_RANGE"),
    ({"ts": str(int((time.time() + 4000) * 1000))}, "WEBHOOK_TIMESTAMP_OUT_OF_RANGE"),
    ({"signature": "garbage"}, "MISSING_OR_MALFORMED_SIGNATURE"),
    ({"signature": "ts=1742505638683,v1=" + "z" * 64}, "MISSING_OR_MALFORMED_SIGNATURE"),
    ({"signature": "ts=1742505638683,v1=" + "a" * 600}, "MISSING_OR_MALFORMED_SIGNATURE"),
])
def test_a_notice_that_does_not_verify_asks_nothing_to_the_api(
    pending: tuple[Any, str], api: FakeMercadoPago, over: dict[str, Any], code: str
) -> None:
    acct, charge = pending
    response = _notify(acct.client, "subscription_authorized_payment", charge, **over)
    assert (response.status_code, response.json()["detail"]) == (400, code)
    assert api.requests == [] and _view(acct) == FREE and _events() == []


def test_seconds_and_a_missing_request_id_are_read_too(pending: tuple[Any, str]) -> None:
    acct, charge = pending
    _ok(_notify(acct.client, "subscription_authorized_payment", charge, ts=str(int(time.time())), request_id=None))
    assert _view(acct) == ACTIVE


def test_the_id_is_signed_in_lowercase() -> None:
    header = _signature("ord01m28p", "r-1", ts := str(int(time.time() * 1000)))
    adapter = billing_providers.MercadoPagoAdapter()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings(), "mercadopago_webhook_secret", SecretStr(SECRET))
        assert adapter._verify_notice(header, "r-1", ["ORD01M28P"]) == "ord01m28p"
        assert adapter._verify_notice(_signature(None, "r-1", ts), "r-1", []) == ""


def test_the_body_decides_nothing(pending: tuple[Any, str], api: FakeMercadoPago) -> None:
    """The signature does not cover it: only the signed id is read, and the money comes from the API."""
    acct, charge = pending
    body = {"type": "payment", "data": {"id": "1", "plan_code": "BUSINESS", "status": "approved", "amount_cents": 1},
            "organization_id": str(uuid.uuid4()), "event_type": "payment.succeeded", "event_id": "evt_x"}
    _ok(_notify(acct.client, "subscription_authorized_payment", charge, body=body))
    assert _view(acct) == ACTIVE and _movements(acct) == [("subscription_created", "succeeded", STARTER_CLP)]
    assert [r.url.path.split("/")[1] for r in api.requests] == ["authorized_payments", "preapproval"]


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("route", ["mercadopago", "sandbox", "stripe", "transbank"])
def test_docminds_own_format_is_only_for_development(
    route: str, live: bool, pending: tuple[Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    acct, _ = pending
    monkeypatch.setattr(settings(), "billing_live_enabled", live)
    raw = json.dumps({"event_id": "evt_1", "event_type": "payment.succeeded", "organization_id": acct.org,
                      "data": {"plan_code": "BUSINESS"}}).encode()
    for secret in ("clave-del-formato-propio", SECRET):
        monkeypatch.setattr(settings(), "billing_webhook_secret", SecretStr(secret))
        response = acct.client.post(f"/api/v1/billing/webhooks/{route}", content=raw, headers={
            "X-Billing-Signature": billing_providers.sign_webhook_payload(route, raw)})
        assert response.status_code == 400 and _view(acct) == FREE and _events() == []


def test_each_key_has_its_own_use() -> None:
    with pytest.raises(ValueError, match="must be different"):
        Settings(_env_file=None, billing_webhook_secret="misma-clave", mercadopago_webhook_secret="misma-clave")
    Settings(_env_file=None, billing_webhook_secret="una", mercadopago_webhook_secret="otra")


# ------------------------------------------------------------------ switched off, or half configured
@pytest.mark.parametrize(("setting", "value", "status"), [
    ("billing_live_enabled", False, 400),
    ("mercadopago_webhook_secret", None, 400),
    ("mercadopago_webhook_secret", SecretStr(""), 400),
    ("mercadopago_access_token", None, 502),
])
def test_without_live_charges_or_a_credential_nothing_is_processed(
    pending: tuple[Any, str], api: FakeMercadoPago, monkeypatch: pytest.MonkeyPatch, setting: str, value: Any, status: int
) -> None:
    acct, charge = pending
    monkeypatch.setattr(settings(), setting, value)
    assert _notify(acct.client, "subscription_authorized_payment", charge).status_code == status
    assert api.requests == [] and _view(acct) == FREE and _events() == []


def test_in_development_the_derived_secret_is_not_enough_for_a_real_notice(
    pending: tuple[Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    acct, charge = pending
    monkeypatch.setattr(settings(), "environment", "development")
    monkeypatch.setattr(settings(), "mercadopago_webhook_secret", None)
    derived = billing_providers._webhook_secret("mercadopago")
    response = _notify(acct.client, "subscription_authorized_payment", charge, secret=derived)
    assert response.json()["detail"] == "MERCADOPAGO_WEBHOOK_SECRET_NOT_CONFIGURED"


# ------------------------------------------------------------------ the API's answer
def test_other_topics_are_acknowledged_without_effect(pending: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, _ = pending
    for topic in ("subscription_preapproval_plan", "topic_merchant_order_wh", "algo_nuevo"):
        assert _ok(_notify(acct.client, topic, "123")) == {"received": True, "ignored": True}
    assert _notify(acct.client, "subscription_authorized_payment", "abc").status_code == 400
    assert api.requests == [] and _events() == []


def test_while_the_api_is_down_the_notice_is_asked_again(pending: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, charge = pending
    api.down = True
    response = _notify(acct.client, "subscription_authorized_payment", charge)
    assert (response.status_code, response.json()["detail"]) == (503, "PAYMENT_PROVIDER_UNAVAILABLE")
    assert _events() == [] and _view(acct) == FREE
    api.down = False
    _paid(acct.client)
    assert _view(acct) == ACTIVE


def test_a_resource_that_does_not_exist_or_is_not_the_one_asked_is_an_error(
    pending: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, charge = pending
    assert _notify(acct.client, "subscription_authorized_payment", "123456").status_code == 502
    api.authorized_payments[charge]["id"] = 1
    assert _notify(acct.client, "subscription_authorized_payment", charge).status_code == 503
    assert _events() == []


def test_a_charge_of_another_product_or_an_unknown_organization_is_left_alone(
    pending: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, charge = pending
    subscription = api.preapproval[api.authorized_payments[charge]["preapproval_id"]]
    for reference in (None, "clase-de-yoga", str(uuid.uuid4())):
        subscription["external_reference"] = reference
        api.charge(subscription["id"])
        assert _paid(acct.client) == {"received": True, "ignored": True}
    assert _view(acct) == FREE and _events() == []


# ------------------------------------------------------------------ it has to match what was contracted
@pytest.mark.parametrize(("charge", "subscription", "code"), [
    ({"transaction_amount": 1}, {}, "AMOUNT_MISMATCH"),
    ({"transaction_amount": STARTER_CLP + 0.5}, {}, "AMOUNT_UNREADABLE"),  # CLP has no decimals
    ({"transaction_amount": True}, {}, "AMOUNT_UNREADABLE"),
    ({"transaction_amount": "NaN"}, {}, "AMOUNT_UNREADABLE"),
    ({"transaction_amount": -STARTER_CLP}, {}, "AMOUNT_UNREADABLE"),
    ({"currency_id": "ARS", "transaction_amount": STARTER_CLP / 100}, {}, "CURRENCY_MISMATCH"),
    ({"external_reference": "otra"}, {}, "ORGANIZATION_MISMATCH"),
    ({}, {"reason": "DocMind AI BUSINESS"}, "PLAN_MISMATCH"),
    ({}, {"auto_recurring": {"frequency": 12, "frequency_type": "months", "transaction_amount": STARTER_CLP}},
     "BILLING_CYCLE_MISMATCH"),
    ({}, {"auto_recurring": {"frequency": 1, "frequency_type": "days", "transaction_amount": STARTER_CLP}},
     "BILLING_CYCLE_MISMATCH"),
])
def test_what_does_not_match_the_checkout_waits_for_a_person(
    register: Any, api: FakeMercadoPago, charge: dict[str, Any], subscription: dict[str, Any], code: str
) -> None:
    acct = register("mp")
    contracted = _contract(acct)
    api.preapproval[contracted].update(subscription)
    api.charge(contracted, **charge)
    _ok(_notify(acct.client, "subscription_authorized_payment", CHARGE), "review")
    assert _view(acct) == FREE and _movements(acct) == []
    assert _events() == [(f"payment:{PAYMENT}:approved", "review", code)]


def test_another_organizations_subscription_does_not_activate_this_one(register: Any, api: FakeMercadoPago) -> None:
    """The organization comes from the API, and the checkout has to be its own."""
    payer, other = register("paga"), register("otra")
    subscription = _contract(payer)
    api.preapproval[subscription]["external_reference"] = other.org
    api.charge(subscription)
    _ok(_notify(payer.client, "subscription_authorized_payment", CHARGE), "review")
    assert _view(payer) == FREE and _view(other) == FREE
    assert _events() == [(f"payment:{PAYMENT}:approved", "review", "CHECKOUT_NOT_FOUND")]


def test_a_notice_under_review_is_looked_at_again_when_it_is_sent_again(register: Any, api: FakeMercadoPago) -> None:
    acct = register("mp")
    subscription = _contract(acct)
    api.charge(subscription, transaction_amount=1)
    _paid(acct.client)
    api.charge(subscription)
    _paid(acct.client)
    assert _view(acct) == ACTIVE and _events() == [(f"payment:{PAYMENT}:approved", "processed", None)]


@pytest.mark.parametrize(("raw", "currency", "expected"), [
    (15000, "CLP", 15000), ("15000.00", "CLP", 15000), (15000.0, "CLP", 15000), (15.9, "USD", 1590),
    ("49.00", "USD", 4900), (0, "CLP", 0), (15.905, "USD", None), (10**12, "CLP", None), (None, "CLP", None),
    ("1e999999999", "CLP", None), ("mil", "CLP", None), ([1], "CLP", None), (float("inf"), "USD", None),
])
def test_amounts_are_exact_or_refused(raw: Any, currency: str, expected: int | None) -> None:
    assert billing_providers._mp_minor_units(raw, currency) == expected


# ------------------------------------------------------------------ repeated and out of order
def test_the_same_news_applies_once_however_many_times_it_is_sent(active: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, subscription = active
    end = _sub(acct).current_period_end
    for _ in range(3):
        assert _paid(acct.client)["duplicate"] is True
    api.charge(subscription, charge="7000000001", payment="8000000001", status="rejected")
    for _ in range(3):
        _paid(acct.client, "7000000001")
    sub = _sub(acct)
    assert (sub.status, sub.failed_payment_count, sub.current_period_end) == ("past_due", 1, end)
    assert len(_movements(acct)) == 2


def test_rejected_attempts_leave_the_plan_without_service_and_a_payment_restores_it(
    active: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, subscription = active
    for attempt in range(1, 4):  # the same charge, tried again with another payment
        api.charge(subscription, charge="7000000001", payment=f"800000000{attempt}", status="rejected")
        _paid(acct.client, "7000000001")
        assert _view(acct)["status"] == ("past_due" if attempt < 3 else "unpaid")
    assert _view(acct)["plan"] == "FREE"
    api.charge(subscription, charge="7000000001", payment="8000000004")
    _paid(acct.client, "7000000001")
    assert _view(acct) == ACTIVE and _sub(acct).failed_payment_count == 0


def test_a_rejection_that_arrives_after_its_charge_was_paid_changes_nothing(
    active: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, subscription = active
    paid = api.authorized_payments[CHARGE]
    api.authorized_payments[CHARGE] = {**paid, "payment": {"id": 8000000009, "status": "rejected"}}
    _ok(_notify(acct.client, "subscription_authorized_payment", CHARGE), "ignored")
    api.charge(subscription, charge="7000000001", payment="8000000001", status="rejected",
               when=utcnow() - timedelta(days=40))
    _ok(_notify(acct.client, "subscription_authorized_payment", "7000000001"), "ignored")
    assert _view(acct) == ACTIVE and _sub(acct).failed_payment_count == 0


def test_a_first_charge_rejected_or_an_abandoned_checkout_takes_nothing_away(
    active: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, _ = active
    abandoned = _contract(acct, "BUSINESS")
    api.charge(abandoned, charge="7000000001", payment="8000000001", status="rejected")
    _ok(_notify(acct.client, "subscription_authorized_payment", "7000000001"), "ignored")
    api.change(api.preapproval[abandoned], status="cancelled")
    _ok(_notify(acct.client, "subscription_preapproval", abandoned), "ignored")
    assert _view(acct) == ACTIVE


# ------------------------------------------------------------------ cancellation, pause and change of plan
def test_canceling_here_stops_the_charges_and_keeps_the_paid_month(active: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, subscription = active
    assert _cancel(acct).status_code == 200
    assert api.preapproval[subscription]["status"] == "cancelled"
    assert _view(acct) == {**ACTIVE, "ends": True}
    for _ in range(2):  # its notice, twice
        _ok(_notify(acct.client, "subscription_preapproval", subscription))
    assert _view(acct) == {**ACTIVE, "ends": True}
    assert _cancel(acct).status_code == 200  # Mercado Pago refuses to change it again, and it is what was wanted
    with SessionLocal() as db:
        db.get(OrganizationSubscription, _sub(acct).id).current_period_end = utcnow() - timedelta(minutes=1)
        db.commit()
    assert _view(acct) == {"plan": "FREE", "status": "canceled", "ends": True}


def test_canceling_now_is_not_undone_by_notices_that_were_on_their_way(
    active: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, subscription = active
    assert _cancel(acct, immediate=True).status_code == 200
    _ok(_notify(acct.client, "subscription_preapproval", subscription))
    api.charge(subscription, charge="7000000001", payment="8000000001", status="rejected")
    _ok(_notify(acct.client, "subscription_authorized_payment", "7000000001"), "ignored")
    assert _view(acct) == CANCELED
    api.charge(subscription, charge="7000000002", payment="8000000002")
    _ok(_notify(acct.client, "subscription_authorized_payment", "7000000002"), "review")  # charged for no service
    assert _view(acct) == CANCELED and _events()[-1][2] == "PAID_AFTER_CANCELLATION"


def test_a_cancellation_that_does_not_reach_the_gateway_is_not_a_cancellation(
    active: tuple[Any, str], api: FakeMercadoPago
) -> None:
    acct, _ = active
    api.down = True
    assert _cancel(acct).status_code == 503
    assert _view(acct) == ACTIVE


@pytest.mark.parametrize("status", ["cancelled", "paused"])
def test_canceled_or_paused_at_mercado_pago_the_plan_lasts_what_was_paid(
    active: tuple[Any, str], api: FakeMercadoPago, status: str
) -> None:
    acct, subscription = active
    api.change(api.preapproval[subscription], status=status)
    _ok(_notify(acct.client, "subscription_preapproval", subscription))
    assert _view(acct) == {**ACTIVE, "ends": True}
    if status == "paused":  # resumed: the next charge puts it back
        api.change(api.preapproval[subscription], status="authorized")
        api.charge(subscription, charge="7000000001", payment="8000000001")
        _paid(acct.client, "7000000001")
        assert _view(acct) == ACTIVE


def test_canceled_without_a_paid_period_left_there_is_no_service(active: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, subscription = active
    with SessionLocal() as db:
        db.get(OrganizationSubscription, _sub(acct).id).current_period_end = utcnow() - timedelta(days=1)
        db.commit()
    api.change(api.preapproval[subscription], status="cancelled")
    _ok(_notify(acct.client, "subscription_preapproval", subscription))
    assert _view(acct) == CANCELED


def test_the_cancellation_can_arrive_before_the_first_payment(register: Any, api: FakeMercadoPago) -> None:
    acct = register("mp")
    subscription = _contract(acct)
    api.charge(subscription)
    api.change(api.preapproval[subscription], status="cancelled")
    _ok(_notify(acct.client, "subscription_preapproval", subscription), "ignored")
    _paid(acct.client)
    assert _view(acct) == {**ACTIVE, "ends": True}  # paid, so served, and with no more charges


def test_a_new_contract_rules_and_a_charge_of_the_old_one_is_reviewed(active: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, old = active
    api.charge(_contract(acct, "BUSINESS"), charge="7000000001", payment="8000000001")
    _paid(acct.client, "7000000001")
    assert _view(acct)["plan"] == "BUSINESS"
    api.charge(old, charge="7000000002", payment="8000000002")
    _ok(_notify(acct.client, "subscription_authorized_payment", "7000000002"), "review")
    api.change(api.preapproval[old], status="cancelled")
    _ok(_notify(acct.client, "subscription_preapproval", old), "ignored")
    assert _view(acct) == {**ACTIVE, "plan": "BUSINESS"}
    assert "REPLACED_SUBSCRIPTION_CHARGED" in [e[2] for e in _events()]


# ------------------------------------------------------------------ refunds
def _refund(api: FakeMercadoPago, amount: int, status: str = "refunded", payment: str = PAYMENT) -> None:
    api.payments[payment].update(status=status, transaction_amount_refunded=amount)


@pytest.mark.parametrize("status", ["refunded", "charged_back"])
def test_a_refund_is_recorded_once_and_does_not_change_the_plan_by_itself(
    active: tuple[Any, str], api: FakeMercadoPago, status: str
) -> None:
    acct, subscription = active
    assert _ok(_notify(acct.client, "payment", PAYMENT)) == {"received": True, "ignored": True}  # approved
    _refund(api, STARTER_CLP if status == "refunded" else 0, status)
    for _ in range(2):
        _ok(_notify(acct.client, "payment", PAYMENT))
    assert _movements(acct) == [
        ("subscription_created", "refunded", STARTER_CLP), ("payment_refunded", "refunded", STARTER_CLP)]
    assert _view(acct) == ACTIVE
    api.change(api.preapproval[subscription], status="cancelled")  # and then canceled: nothing paid is left
    _ok(_notify(acct.client, "subscription_preapproval", subscription))
    assert _view(acct) == CANCELED


def test_a_full_refund_after_canceling_ends_the_service(active: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, _ = active
    assert _cancel(acct).status_code == 200
    _refund(api, STARTER_CLP)
    _ok(_notify(acct.client, "payment", PAYMENT))
    view = _view(acct)
    assert (view["plan"], view["status"]) == ("FREE", "canceled")


def test_partial_refunds_add_up(active: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, _ = active
    for total in (10_000, 25_000):  # the API gives the total returned so far
        _refund(api, total, "approved")
        _ok(_notify(acct.client, "payment", PAYMENT))
    _refund(api, STARTER_CLP)
    _ok(_notify(acct.client, "payment", PAYMENT))
    assert [m[2] for m in _movements(acct)[1:]] == [10_000, 15_000, STARTER_CLP - 25_000]


def test_a_refund_that_does_not_fit_its_payment_is_reviewed(active: tuple[Any, str], api: FakeMercadoPago) -> None:
    acct, _ = active
    _refund(api, STARTER_CLP + 1)
    _ok(_notify(acct.client, "payment", PAYMENT), "review")
    assert len(_movements(acct)) == 1


def test_a_payment_returned_before_its_charge_is_read_activates_nothing(register: Any, api: FakeMercadoPago) -> None:
    acct = register("mp")
    api.charge(_contract(acct))
    _refund(api, STARTER_CLP)
    _ok(_notify(acct.client, "payment", PAYMENT), "ignored")
    _ok(_notify(acct.client, "subscription_authorized_payment", CHARGE), "ignored")  # read before the refund
    assert _view(acct) == FREE and _movements(acct) == []


def test_a_notice_leaves_nothing_personal_in_the_log(
    pending: tuple[Any, str], api: FakeMercadoPago, caplog: pytest.LogCaptureFixture
) -> None:
    acct, charge = pending
    api.authorized_payments[charge]["transaction_amount"] = 1
    _paid(acct.client)
    logged = " ".join(r.getMessage() for r in caplog.records if r.name == "docmind.billing")
    assert "AMOUNT_MISMATCH" in logged and not re.search(r"@|APP_USR|" + SECRET, logged)
