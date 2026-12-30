"""Billing webhook verification and the provider HTTP helper (mejora 35): every way a signature
header or a signed body can be wrong ends as a WebhookSignatureError (a 400), never a crash, and the
helper retries what is worth retrying and nothing else. No request leaves the test."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app import billing_providers as bp
from app.core import settings

ORG = str(uuid.uuid4())


def _event(**over: Any) -> bytes:
    body: dict[str, Any] = {"event_id": "evt_1", "event_type": "payment.succeeded", "organization_id": ORG,
                            "data": {"status": "active", "amount_cents": 1500, "currency": "clp"}}
    body.update(over)
    return json.dumps(body).encode()


def _parse(payload: bytes, provider: str = "sandbox") -> bp.NormalizedWebhookEvent:
    return bp.get_payment_adapter(provider).verify_and_parse_webhook(payload, bp.sign_webhook_payload(provider, payload))


# ------------------------------------------------------------------ signature header
def test_a_correctly_signed_event_is_normalized() -> None:
    evt = _parse(_event())
    assert (evt.event_id, evt.event_type, evt.organization_id) == ("evt_1", "payment.succeeded", ORG)
    assert evt.amount_cents == 1500 and evt.currency == "CLP"
    assert evt.metadata["normalized_status"] == "active"
    assert evt.external_tx_id == "tx_evt_1"  # no transaction id: derived from the event id


def test_the_mercadopago_ts_form_is_accepted() -> None:
    payload = _event()
    header = bp.sign_webhook_payload("mercadopago", payload).replace("t=", "ts=", 1)
    assert bp.verify_hmac_signature("mercadopago", payload, header) > 0


@pytest.mark.parametrize(("header", "code"), [
    ("", "MISSING_OR_MALFORMED_SIGNATURE"),
    ("t=1," + "v1=" + "a" * 600, "MISSING_OR_MALFORMED_SIGNATURE"),  # too long to be a signature
    ("v1=abc", "INVALID_SIGNATURE_FORMAT"),
    ("t=123", "INVALID_SIGNATURE_FORMAT"),
    ("garbage-without-equals", "INVALID_SIGNATURE_FORMAT"),
    ("t=yesterday,v1=abc", "INVALID_SIGNATURE_TIMESTAMP"),
])
def test_a_malformed_header_is_refused(header, code) -> None:
    with pytest.raises(bp.WebhookSignatureError, match=code):
        bp.verify_hmac_signature("sandbox", _event(), header)


def test_an_old_or_future_timestamp_is_refused_even_when_signed() -> None:
    payload = _event()
    for skew in (-301, 301):
        header = bp.sign_webhook_payload("sandbox", payload, timestamp=int(time.time()) + skew)
        with pytest.raises(bp.WebhookSignatureError, match="WEBHOOK_TIMESTAMP_OUT_OF_RANGE"):
            bp.verify_hmac_signature("sandbox", payload, header, tolerance_seconds=300)


def test_a_changed_body_or_another_providers_secret_does_not_verify(monkeypatch) -> None:
    payload = _event()
    header = bp.sign_webhook_payload("sandbox", payload)
    with pytest.raises(bp.WebhookSignatureError, match="SIGNATURE_MISMATCH"):
        bp.verify_hmac_signature("sandbox", payload.replace(b"1500", b"9500"), header)
    with pytest.raises(bp.WebhookSignatureError, match="SIGNATURE_MISMATCH"):
        bp.verify_hmac_signature("stripe", payload, header)  # sandbox secrets differ per provider


def test_production_without_a_webhook_secret_verifies_nothing(monkeypatch) -> None:
    cfg = settings()
    monkeypatch.setattr(cfg, "billing_webhook_secret", None)
    monkeypatch.setattr(cfg, "environment", "production")
    with pytest.raises(bp.WebhookSignatureError, match="BILLING_WEBHOOK_SECRET_NOT_CONFIGURED"):
        bp.sign_webhook_payload("stripe", b"{}")
    monkeypatch.setattr(cfg, "billing_webhook_secret", SecretStr("whsec_test_value_0123456789"))
    payload = _event()
    assert bp.verify_hmac_signature("stripe", payload, bp.sign_webhook_payload("stripe", payload)) > 0


# ------------------------------------------------------------------ signed body
@pytest.mark.parametrize(("payload", "code"), [
    (b"\xff\xfe not utf-8", "INVALID_WEBHOOK_JSON"),
    (b"{not json", "INVALID_WEBHOOK_JSON"),
    (b"[1, 2]", "INVALID_WEBHOOK_PAYLOAD"),
    (_event(event_id="", id=""), "MISSING_EVENT_ID"),
    (_event(event_id="e" * 129), "MISSING_EVENT_ID"),
    (_event(event_type="invoice.created"), "UNSUPPORTED_WEBHOOK_EVENT"),
    (_event(organization_id="not-a-uuid"), "INVALID_ORGANIZATION_ID"),
    # Signed but malformed: these crashed with a 500 before.
    (_event(organization_id=None, data=["a", "list"]), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(data={"metadata": ["a", "list"]}), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(data={"amount_cents": "a lot"}), "INVALID_WEBHOOK_PAYLOAD"),
    # Mejora 46 (security and QA on #175): refused, never coerced.
    (_event(data={"amount_cents": True}), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(data={"amount_cents": 15.9}), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(data={"amount_cents": 1500.0}), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(data={"amount_cents": "1500"}), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(data={"amount_cents": -1500}), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(event_type="payment.refunded", data={"amount_cents": -1500}), "INVALID_WEBHOOK_PAYLOAD"),
    (_event(data={"amount_cents": 2_147_483_648}), "INVALID_WEBHOOK_PAYLOAD"),
])
def test_a_signed_body_that_is_not_a_valid_event_is_refused(payload, code) -> None:
    with pytest.raises(bp.WebhookSignatureError, match=code):
        _parse(payload)


def test_the_organization_can_come_inside_data_and_unknown_statuses_are_kept_raw() -> None:
    evt = _parse(_event(organization_id=None, data={"organization_id": ORG, "status": "weird", "transaction_id": "tx9"}))
    assert evt.organization_id == ORG and evt.raw_status == "weird"
    assert "normalized_status" not in evt.metadata and evt.external_tx_id == "tx9"


def test_each_provider_normalizes_its_own_statuses() -> None:
    assert bp.get_payment_adapter("mercadopago").normalize_status("authorized") == "active"
    assert bp.get_payment_adapter("transbank").normalize_status("NULLIFIED") == "canceled"
    assert bp.get_payment_adapter("stripe").normalize_status("incomplete_expired") == "expired"
    assert bp.get_payment_adapter("stripe").normalize_status("something new") == "incomplete"
    with pytest.raises(bp.PaymentProviderError, match="Unsupported payment provider"):
        bp.get_payment_adapter("paypal")


# ------------------------------------------------------------------ provider HTTP helper
class _Adapter(bp._BaseAdapter):
    name = "stripe"


def _adapter(responses: list[Any]) -> tuple[_Adapter, list[str]]:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        answer = responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return httpx.Response(status, json=body)

    adapter = _Adapter()
    adapter.http_transport = httpx.MockTransport(handle)
    return adapter, seen


def _call(adapter: _Adapter, **kw: Any) -> dict[str, Any]:
    return adapter._request_json("POST", "https://api.provider.example/x", headers={}, **kw)


def test_a_busy_provider_is_retried_and_the_answer_returned() -> None:
    adapter, seen = _adapter([(429, {}), (503, {}), (200, {"id": "cus_1"})])
    assert _call(adapter) == {"id": "cus_1"}
    assert len(seen) == 3


def test_a_provider_that_stays_down_is_unavailable_and_retryable() -> None:
    adapter, seen = _adapter([(500, {}), (502, {}), (504, {})])
    with pytest.raises(bp.PaymentProviderError) as exc:
        _call(adapter)
    assert exc.value.code == "PAYMENT_PROVIDER_UNAVAILABLE" and exc.value.retryable and len(seen) == 3


def test_a_rejected_request_is_not_retried() -> None:
    adapter, seen = _adapter([(402, {"error": "card_declined"}), (200, {})])
    with pytest.raises(bp.PaymentProviderError) as exc:
        _call(adapter)
    assert exc.value.code == "PAYMENT_PROVIDER_REJECTED" and not exc.value.retryable and len(seen) == 1


def test_network_errors_are_retried_then_reported_without_the_url() -> None:
    adapter, seen = _adapter([httpx.ConnectError("boom")] * 3)
    with pytest.raises(bp.PaymentProviderError) as exc:
        _call(adapter, max_retries=2)
    assert exc.value.code == "PAYMENT_PROVIDER_UNAVAILABLE" and len(seen) == 3
    assert "ConnectError" in str(exc.value) and "api.provider.example" not in str(exc.value)


def test_an_answer_that_is_not_an_object_reads_as_empty() -> None:
    adapter, _ = _adapter([(200, ["not", "an", "object"])])
    assert _call(adapter) == {}


def test_a_simulated_outage_sends_nothing() -> None:
    adapter, seen = _adapter([(200, {})])
    adapter.outage_simulated = True
    with pytest.raises(bp.PaymentProviderError, match="temporarily unreachable"):
        _call(adapter)
    assert seen == []


def test_an_absent_or_zero_amount_is_zero_and_a_refund_keeps_its_positive_amount() -> None:
    assert _parse(_event(data={"status": "active"})).amount_cents == 0
    assert _parse(_event(data={"amount_cents": None})).amount_cents == 0
    assert _parse(_event(data={"amount_cents": 0})).amount_cents == 0
    assert _parse(_event(event_type="payment.refunded", data={"amount_cents": 1500})).amount_cents == 1500
    assert _parse(_event(data={"amount_cents": 2_147_483_647})).amount_cents == 2_147_483_647


# ------------------------------------------------------------------ real provider formats (mejora 49)
@pytest.mark.parametrize(("provider", "body"), [
    # Stripe: its own event types, the amount inside data.object, CLP without decimals.
    ("stripe", {"id": "evt_1", "type": "invoice.paid", "data": {"object": {"amount_paid": 15000, "currency": "clp"}}}),
    # Mercado Pago: only the payment id. Its notices are read with live charges on (test_billing_mercadopago.py).
    ("mercadopago", {"id": 123, "type": "payment", "action": "payment.created", "data": {"id": "999"}}),
])
def test_a_real_provider_event_is_refused_until_it_is_translated(provider, body) -> None:
    """With live charges off the endpoint reads only DOCMIND's own event format. A provider's native event
    fails closed, even with a valid signature, so no amount is guessed; docs/BILLING_INTEGRATION.md lists what each provider needs."""
    with pytest.raises(bp.WebhookSignatureError, match="UNSUPPORTED_WEBHOOK_EVENT"):
        _parse(json.dumps(body).encode(), provider)
