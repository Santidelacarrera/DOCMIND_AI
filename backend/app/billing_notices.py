"""What a provider's native notice may do here, once the adapter has verified it and read it from the API.

A real notice is worth what the provider's API answers, but that answer still has to match what this organization
contracted, and it can arrive repeated, late or out of order. ``settle`` decides; the webhook endpoint applies.
"""

import logging
import uuid
from dataclasses import replace
from datetime import datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import plans
from app.billing_providers import NormalizedWebhookEvent
from app.models import (
    BillingTransaction,
    BillingWebhookEvent,
    OrganizationSubscription,
    as_aware_utc,
    utcnow,
)

logger = logging.getLogger("docmind.billing")

# apply: change the subscription. record: keep the movement, change nothing. ignored: nothing to do.
# review: it does not match what was contracted, so a person decides.
Outcome = Literal["apply", "record", "ignored", "review"]
Settled = tuple[Outcome, str | None, NormalizedWebhookEvent]

PAYMENT_KINDS = ("payment_succeeded", "subscription_created", "subscription_renewed")


def _payments(db: Session, org_id: uuid.UUID, provider: str) -> list[BillingTransaction]:
    """Payments recorded from native notices, the latest charge first."""
    rows = db.scalars(
        select(BillingTransaction).where(
            BillingTransaction.organization_id == org_id,
            BillingTransaction.provider == provider,
            BillingTransaction.kind.in_(PAYMENT_KINDS),
        )
    )
    return sorted((t for t in rows if t.metadata_.get("subscription_id")), key=charged_at, reverse=True)


def charged_at(tx: BillingTransaction) -> datetime:
    raw = tx.metadata_.get("charged_at")
    return datetime.fromisoformat(raw) if raw else as_aware_utc(tx.created_at)


def _checkout(db: Session, org_id: uuid.UUID, provider: str, subscription_id: str | None) -> BillingTransaction | None:
    return db.scalar(
        select(BillingTransaction).where(
            BillingTransaction.organization_id == org_id,
            BillingTransaction.provider == provider,
            BillingTransaction.kind == "checkout",
            BillingTransaction.external_tx_id == subscription_id,
        )
    )


def _mismatch(evt: NormalizedWebhookEvent, checkout: BillingTransaction) -> str | None:
    if evt.plan_code != checkout.plan_code:
        return "PLAN_MISMATCH"
    if evt.billing_cycle != checkout.billing_cycle:
        return "BILLING_CYCLE_MISMATCH"
    if evt.currency != checkout.currency:
        return "CURRENCY_MISMATCH"
    return "AMOUNT_MISMATCH" if evt.amount_cents != checkout.amount_cents else None


def settle(db: Session, sub: OrganizationSubscription, evt: NormalizedWebhookEvent) -> Settled:
    """Call it with the organization's row locked."""
    org_id = sub.organization_id
    if evt.review_code:
        return "review", evt.review_code, evt
    payments = _payments(db, org_id, evt.provider)
    if evt.event_type == "payment.refunded":
        return _refund(db, sub, evt, payments)
    if evt.event_type == "payment.succeeded":
        return _payment(db, sub, evt, payments)
    return _bad_news(sub, evt, payments)


def _payment(
    db: Session, sub: OrganizationSubscription, evt: NormalizedWebhookEvent, payments: list[BillingTransaction]
) -> Settled:
    org_id = sub.organization_id
    checkout = _checkout(db, org_id, evt.provider, evt.external_subscription_id)
    if checkout is None:
        return "review", "CHECKOUT_NOT_FOUND", evt
    mismatch = _mismatch(evt, checkout)
    if mismatch:
        return "review", mismatch, evt
    returned = db.scalar(
        select(BillingWebhookEvent.id).where(
            BillingWebhookEvent.organization_id == org_id,
            BillingWebhookEvent.provider == evt.provider,
            BillingWebhookEvent.event_id == f"payment:{evt.external_tx_id}:refunded",
        )
    )
    if returned:  # the notice of the refund won the race
        return "ignored", "PAYMENT_ALREADY_RETURNED", evt

    renewal = any(t.metadata_["subscription_id"] == evt.external_subscription_id for t in payments)
    evt = replace(evt, event_type="subscription.renewed" if renewal else "subscription.created")
    if (
        evt.metadata.get("subscription_canceled")
        and sub.status == "canceled"
        and sub.external_subscription_id == evt.external_subscription_id
    ):
        return "review", "PAID_AFTER_CANCELLATION", evt
    if payments:
        last = payments[0]
        last_subscription = last.metadata_["subscription_id"]
        if last_subscription != evt.external_subscription_id:
            # Two subscriptions of one organization: the one contracted last rules while it is alive.
            alive = plans.has_service(sub) and not sub.cancel_at_period_end and sub.payment_provider == evt.provider
            current = _checkout(db, org_id, evt.provider, last_subscription)
            if alive and current is not None and as_aware_utc(checkout.created_at) < as_aware_utc(current.created_at):
                return "review", "REPLACED_SUBSCRIPTION_CHARGED", evt
            if alive:  # changing plan contracts another subscription: nobody has canceled this one
                logger.warning("subscription %s of organization %s was replaced and still charges", last_subscription, org_id)
        if evt.occurred_at is not None and evt.occurred_at < charged_at(last):
            return "record", None, evt  # an older charge: the period in force is a later one
    return "apply", None, evt


def _bad_news(
    sub: OrganizationSubscription, evt: NormalizedWebhookEvent, payments: list[BillingTransaction]
) -> Settled:
    """A rejected charge, or a subscription that will not charge again."""
    own = [t for t in payments if t.metadata_["subscription_id"] == evt.external_subscription_id]
    if not own or sub.external_subscription_id != evt.external_subscription_id:
        # Never activated here, or already replaced: an abandoned checkout takes nothing away.
        return "ignored", "NOT_THE_CURRENT_SUBSCRIPTION", evt
    final = evt.raw_status == "cancelled"  # it cannot be undone, so it is never old news
    if not final and evt.occurred_at is not None and evt.occurred_at < charged_at(own[0]):
        return "ignored", "OLDER_THAN_LAST_PAYMENT", evt
    if evt.event_type == "payment.failed":
        if any(t.metadata_.get("charge_id") == evt.metadata["charge_id"] for t in own):
            return "ignored", "CHARGE_ALREADY_PAID", evt
        if plans.effective_status(sub) in ("canceled", "expired"):
            return "ignored", "SUBSCRIPTION_ALREADY_CANCELED", evt
    elif own[0].status == "refunded":
        return "apply", None, replace(evt, ends_at_period_end=False)  # the period in force was paid back
    return "apply", None, evt


def _refund(
    db: Session, sub: OrganizationSubscription, evt: NormalizedWebhookEvent, payments: list[BillingTransaction]
) -> Settled:
    """Money that went back. On its own it does not change the plan (whoever refunds decides that by canceling);
    with a cancellation under way, a full refund of the period in force ends the service now."""
    original = next((t for t in payments if t.external_tx_id == evt.external_tx_id), None)
    if original is None:  # e.g. the small charge that validates a card, which is always returned
        return "ignored", "PAYMENT_NOT_FOUND", evt
    if evt.currency != original.currency or evt.amount_cents > original.amount_cents:
        return "review", "REFUND_MISMATCH", evt
    earlier = db.scalars(
        select(BillingTransaction).where(
            BillingTransaction.organization_id == sub.organization_id,
            BillingTransaction.kind.in_(("refund", "payment_refunded")),
        )
    )
    # The API gives the total returned so far; the movement is only what is new.
    amount = evt.amount_cents - sum(
        t.amount_cents for t in earlier if t.metadata_.get("original_tx_id") == str(original.id)
    )
    if amount <= 0:
        return "ignored", "REFUND_ALREADY_RECORDED", evt
    evt = replace(
        evt,
        amount_cents=amount,
        plan_code=original.plan_code,
        billing_cycle=original.billing_cycle,
        metadata={**evt.metadata, "original_tx_id": str(original.id)},
    )
    if not evt.metadata["full_refund"]:
        return "record", None, evt
    original.status = "refunded"
    if original is payments[0] and sub.cancel_at_period_end and sub.payment_provider == evt.provider:
        sub.current_period_end = min(utcnow(), as_aware_utc(sub.current_period_end or utcnow()))
    return "record", None, evt


def movement_metadata(evt: NormalizedWebhookEvent) -> dict[str, str]:
    """What ``settle`` needs to remember of a movement."""
    data = {
        "subscription_id": evt.external_subscription_id,
        "charge_id": evt.metadata.get("charge_id"),
        "original_tx_id": evt.metadata.get("original_tx_id"),
        "provider_status": evt.raw_status,
        "charged_at": min(evt.occurred_at or utcnow(), utcnow()).isoformat(),
    }
    return {key: value for key, value in data.items() if value}
