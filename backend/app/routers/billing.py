"""SaaS commercial plans, payment gateway integration, webhooks, metering and statements."""

import hashlib
import logging
import uuid
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_support, billing_notices, billing_providers, plans, rls
from app.api_support import audit
from app.core import settings
from app.db import get_db
from app.models import (
    BillingTransaction,
    BillingWebhookEvent,
    Organization,
    OrganizationSubscription,
    Role,
    User,
    as_aware_utc,
    utcnow,
)
from app.security import ApiPrincipal, current_user, membership, require_user

router = APIRouter()
logger = logging.getLogger("docmind.billing")

# A repeated checkout request (double click, reload, retry) within this time returns the session already open.
CHECKOUT_REPLAY_WINDOW = timedelta(minutes=5)
_PAYMENT_EVENTS = ("payment.succeeded", "subscription.created", "subscription.renewed")


def _online_payments_enabled() -> bool:
    cfg = settings()
    return bool(cfg.billing_live_enabled and cfg.billing_provider != "sandbox")


@router.get("/api/v1/plans")
def public_plans() -> list[dict[str, Any]]:
    """Public configurable SaaS plan catalog."""
    return plans.all_plans()


@router.get("/api/v1/billing/providers")
def list_payment_providers(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Supported payment gateway adapters, Chile capabilities and active configuration."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="usage:read")
    cfg = settings()
    return {
        "configured_provider": cfg.billing_provider,
        "live_charges_enabled": bool(cfg.billing_live_enabled),
        # Changing plan without a payment is for development and tests only.
        "self_service_plan_changes": not cfg.is_production,
        "online_payments_enabled": _online_payments_enabled(),
        "providers": billing_providers.provider_catalog(),
    }


@router.get("/api/v1/billing/plans")
def org_plans(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, scope="usage:read")
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")
    active, sub = plans.effective_plan(db, org)
    return {
        "current_plan": active.code,
        "subscription_status": plans.effective_status(sub) if sub is not None else "active",
        "plans": plans.all_plans(),
        # False: every organization has every feature, so the plans differ only in their limits.
        "features_enforced": settings().plan_features_enforced,
    }


def _subscription_dict(
    org: Organization, spec: plans.PlanSpec, sub: OrganizationSubscription | None
) -> dict[str, Any]:
    _, start, end = plans.billing_period()
    return {
        "organization_id": str(org.id),
        "plan": spec.to_dict(),
        "configured_plan": sub.plan if sub is not None else plans.canonical_plan(org.plan),
        "status": plans.effective_status(sub) if sub is not None else "active",
        "billing_cycle": sub.billing_cycle if sub is not None else "monthly",
        "payment_provider": sub.payment_provider if sub is not None else settings().billing_provider,
        "external_customer_id": sub.external_customer_id if sub is not None else None,
        "external_subscription_id": sub.external_subscription_id if sub is not None else None,
        "alert_threshold_pct": sub.alert_threshold_pct if sub is not None else 80,
        "failed_payment_count": sub.failed_payment_count if sub is not None else 0,
        "cancel_at_period_end": bool(sub.cancel_at_period_end) if sub is not None else False,
        "current_period_start": (sub.current_period_start if sub is not None else start),
        "current_period_end": (
            sub.current_period_end if sub is not None and sub.current_period_end else end
        ),
    }


@router.get("/api/v1/billing/subscription")
def get_subscription(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin, scope="usage:read")
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")
    spec, sub = plans.effective_plan(db, org)
    return _subscription_dict(org, spec, sub)


class SubscriptionUpdateInput(BaseModel):
    plan: Literal["FREE", "STARTER", "PRO", "PROFESSIONAL", "BUSINESS", "ENTERPRISE"] | None = None
    billing_cycle: Literal["monthly", "annual"] | None = None
    alert_threshold_pct: int | None = Field(default=None, ge=50, le=99)


def _ensure_subscription(db: Session, org: Organization) -> OrganizationSubscription:
    sub = plans.get_or_build_subscription(db, org)
    _, start, end = plans.billing_period()
    if sub is None:
        sub = OrganizationSubscription(
            organization_id=org.id,
            plan=plans.canonical_plan(org.plan),
            status="active",
            billing_cycle="monthly",
            payment_provider=settings().billing_provider,
            current_period_start=start,
            current_period_end=end,
        )
        db.add(sub)
        db.flush()
    return sub


def _set_plan(org: Organization, sub: OrganizationSubscription, code: str) -> None:
    canonical = plans.canonical_plan(code)
    if canonical != sub.plan:
        sub.custom_limits = None  # agreed for the previous plan, not for this one
    sub.plan = canonical
    org.plan = plans.db_plan_enum(canonical)


@router.patch("/api/v1/billing/subscription")
def update_subscription(
    organization_id: str,
    payload: SubscriptionUpdateInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Update the alert threshold and, only in development and tests, the plan or its cycle (no charge is made).

    Anywhere else a plan changes with a payment (signed webhook) or by the operator (scripts/set_plan.py)."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.owner)
    if settings().is_production and (payload.plan is not None or payload.billing_cycle is not None):
        raise HTTPException(403, "PLAN_CHANGE_NOT_SELF_SERVICE")
    org = db.scalar(select(Organization).where(Organization.id == org_id).with_for_update())
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")

    sub = _ensure_subscription(db, org)
    if payload.plan is not None:
        _set_plan(org, sub, payload.plan)
        sub.status = "active"
        sub.failed_payment_count = 0
        sub.cancel_at_period_end = False
    if payload.billing_cycle is not None:
        sub.billing_cycle = payload.billing_cycle
    if payload.alert_threshold_pct is not None:
        sub.alert_threshold_pct = payload.alert_threshold_pct

    audit(db, "billing.subscription.update", "organization", str(org.id), user, org.id)
    db.commit()
    spec, _ = plans.effective_plan(db, org)
    return _subscription_dict(org, spec, sub)


class CheckoutSessionInput(BaseModel):
    target_plan: Literal["FREE", "STARTER", "PRO", "PROFESSIONAL", "BUSINESS", "ENTERPRISE"]
    billing_cycle: Literal["monthly", "annual"] = "monthly"
    provider: Literal["sandbox", "stripe", "mercadopago", "transbank"] | None = None
    currency: Literal["USD", "CLP", "UF"] = "USD"
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=120)


def _plan_amount_cents(spec: plans.PlanSpec, cycle: str, currency: str) -> int:
    price = spec.annual_price_usd if cycle == "annual" else spec.monthly_price_usd
    usd = float(price or 0)
    if currency == "CLP":
        return int(usd * 950)
    if currency == "UF":
        return max(1, round(usd / 40)) if usd > 0 else 0
    return int(usd * 100)


def _open_checkout(db: Session, org_id: uuid.UUID, base_key: str, amount_cents: int) -> BillingTransaction | None:
    """The session a repeated request (same plan, cycle, provider and currency) should get back: still pending,
    recent, at today's price and not closed by a later payment or cancellation."""
    latest = db.scalar(
        select(BillingTransaction)
        .where(
            BillingTransaction.organization_id == org_id,
            BillingTransaction.kind == "checkout",
            BillingTransaction.idempotency_key.startswith(f"{base_key}:", autoescape=True),
        )
        .order_by(BillingTransaction.created_at.desc())
        .limit(1)
    )
    if (
        latest is None
        or latest.status != "pending"
        or latest.amount_cents != amount_cents
        or latest.metadata_.get("closed")
        or as_aware_utc(latest.created_at) < utcnow() - CHECKOUT_REPLAY_WINDOW
    ):
        return None
    return latest


def _paid_until_later(sub: OrganizationSubscription) -> bool:
    end = sub.current_period_end
    return plans.has_service(sub) and end is not None and as_aware_utc(end) > utcnow()


def _close_checkouts(db: Session, org_id: uuid.UUID) -> None:
    """After a payment or a cancellation, contracting again opens a new session instead of returning the old one."""
    recent = db.scalars(
        select(BillingTransaction).where(
            BillingTransaction.organization_id == org_id,
            BillingTransaction.kind == "checkout",
            BillingTransaction.status == "pending",
            BillingTransaction.created_at >= utcnow() - CHECKOUT_REPLAY_WINDOW,
        )
    )
    for tx in recent:
        tx.metadata_ = {**tx.metadata_, "closed": True}


@router.post("/api/v1/billing/checkout")
def create_checkout_session(
    organization_id: str,
    payload: CheckoutSessionInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a provider customer and hosted checkout session with idempotency protection.

    With an ``idempotency_key`` of the caller, the same key always returns the same session. Without one, a
    repeated request returns the open session for ``CHECKOUT_REPLAY_WINDOW`` and a later one opens another. A
    failed attempt is never returned as an answer: it is tried again."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.owner)
    provider_name = payload.provider or settings().billing_provider
    if settings().is_production:
        if not _online_payments_enabled():
            raise HTTPException(409, "ONLINE_PAYMENTS_DISABLED")
        if provider_name != settings().billing_provider:
            raise HTTPException(422, "PAYMENT_PROVIDER_NOT_AVAILABLE")
    spec = plans.plan_spec(payload.target_plan)
    if not (spec.annual_price_usd if payload.billing_cycle == "annual" else spec.monthly_price_usd):
        raise HTTPException(422, "PLAN_NOT_PURCHASABLE_ONLINE")
    org = db.scalar(select(Organization).where(Organization.id == org_id).with_for_update())
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")

    amount_cents = _plan_amount_cents(spec, payload.billing_cycle, payload.currency)
    existing: BillingTransaction | None
    if payload.idempotency_key:
        idem = payload.idempotency_key
        existing = db.scalar(
            select(BillingTransaction).where(
                BillingTransaction.organization_id == org.id,
                BillingTransaction.idempotency_key == idem,
            )
        )
        if existing is not None and existing.kind != "checkout":
            raise HTTPException(409, "IDEMPOTENCY_KEY_CONFLICT")
    else:
        # The organization row is locked above, so two simultaneous requests cannot both miss the open session.
        base_key = f"chk:{org.id}:{spec.code}:{payload.billing_cycle}:{provider_name}:{payload.currency}"
        idem = f"{base_key}:{uuid.uuid4().hex[:12]}"
        existing = _open_checkout(db, org.id, base_key, amount_cents)
    if existing is not None and existing.status != "failed":
        return {
            "transaction_id": str(existing.id),
            "provider": existing.provider,
            "external_tx_id": existing.external_tx_id,
            "idempotency_key": existing.idempotency_key,
            "target_plan": existing.plan_code,
            "billing_cycle": existing.billing_cycle,
            "amount_cents": existing.amount_cents,
            "currency": existing.currency,
            "status": existing.status,
            "checkout_url": existing.metadata_.get("checkout_url", ""),
            "idempotent_replay": True,
            "live_charges_enabled": bool(settings().billing_live_enabled and existing.provider != "sandbox"),
        }

    try:
        adapter = billing_providers.get_payment_adapter(provider_name)
        sub = _ensure_subscription(db, org)
        customer_id = sub.external_customer_id
        if not customer_id or sub.payment_provider != adapter.name:
            customer_id = adapter.create_customer(str(org.id), user.email, org.name).customer_id
            # A plan activated by the operator stays so until the gateway confirms a payment (webhook).
            if sub.payment_provider != plans.MANUAL_PROVIDER:
                sub.external_customer_id = customer_id
                sub.payment_provider = adapter.name
        base_url = settings().frontend_base_url.rstrip("/")
        chk = adapter.create_checkout(
            organization_id=str(org.id),
            customer_id=customer_id,
            plan_code=spec.code,
            billing_cycle=payload.billing_cycle,
            amount_cents=amount_cents,
            currency=payload.currency,
            idempotency_key=idem,
            success_url=f"{base_url}/billing?checkout=success",
            cancel_url=f"{base_url}/billing?checkout=canceled",
            payer_email=user.email,
        )
    except billing_providers.PaymentProviderError as exc:
        failed = existing or BillingTransaction(organization_id=org.id, idempotency_key=idem, kind="checkout")
        failed.provider = provider_name
        failed.external_tx_id = f"err_{uuid.uuid4().hex[:16]}"
        failed.plan_code = spec.code
        failed.billing_cycle = payload.billing_cycle
        failed.amount_cents = 0
        failed.currency = payload.currency
        failed.status = "failed"
        failed.error_code = exc.code
        failed.metadata_ = {"retryable": exc.retryable}
        db.add(failed)
        db.commit()
        raise HTTPException(503 if exc.retryable else 422, exc.code) from None

    if (
        chk.subscription_id
        and not sub.external_subscription_id
        and sub.payment_provider != plans.MANUAL_PROVIDER
    ):
        sub.external_subscription_id = chk.subscription_id

    # A failed attempt with the caller's key left its row behind: the retry completes that same row.
    tx = existing or BillingTransaction(organization_id=org.id, idempotency_key=idem, kind="checkout")
    tx.provider = chk.provider
    tx.external_tx_id = chk.session_id
    tx.plan_code = spec.code
    tx.billing_cycle = payload.billing_cycle
    tx.amount_cents = chk.amount_cents
    tx.currency = chk.currency
    tx.status = chk.status
    tx.error_code = None
    tx.metadata_ = {
        "checkout_url": chk.checkout_url,
        "customer_id": chk.customer_id,
        "subscription_id": chk.subscription_id,
    }
    db.add(tx)
    audit(db, "billing.checkout.create", "organization", str(org.id), user, org.id)
    db.commit()
    return {
        "transaction_id": str(tx.id),
        "provider": tx.provider,
        "external_tx_id": tx.external_tx_id,
        "idempotency_key": tx.idempotency_key,
        "target_plan": tx.plan_code,
        "billing_cycle": tx.billing_cycle,
        "amount_cents": tx.amount_cents,
        "currency": tx.currency,
        "status": tx.status,
        "checkout_url": chk.checkout_url,
        "idempotent_replay": False,
        "live_charges_enabled": chk.live_mode,
    }


class CancelSubscriptionInput(BaseModel):
    immediate: bool = False
    reason: str | None = Field(default=None, max_length=200)


@router.post("/api/v1/billing/subscription/cancel")
def cancel_subscription(
    organization_id: str,
    payload: CancelSubscriptionInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.owner)
    org = db.scalar(select(Organization).where(Organization.id == org_id).with_for_update())
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")
    sub = _ensure_subscription(db, org)
    cancel_at_period_end = not payload.immediate
    if sub.payment_provider != plans.MANUAL_PROVIDER:  # a manual sale has no gateway to notify
        try:
            adapter = billing_providers.get_payment_adapter(
                sub.payment_provider if sub.payment_provider != "none" else "sandbox"
            )
            res = adapter.cancel_subscription(
                subscription_id=sub.external_subscription_id or f"sub_local_{org.id}",
                immediate=payload.immediate,
            )
        except billing_providers.PaymentProviderError as exc:
            raise HTTPException(503 if exc.retryable else 422, exc.code) from None
        cancel_at_period_end = res.cancel_at_period_end

    if payload.immediate:
        sub.status = "canceled"
        sub.cancel_at_period_end = False
        org.plan = plans.db_plan_enum("FREE")
    else:
        sub.cancel_at_period_end = cancel_at_period_end
        if sub.current_period_end is None:
            sub.current_period_end = plans.billing_period()[2]
    _close_checkouts(db, org.id)
    audit(db, "billing.subscription.cancel", "organization", str(org.id), user, org.id)
    db.commit()
    spec, _ = plans.effective_plan(db, org)
    return _subscription_dict(org, spec, sub)


class RefundInput(BaseModel):
    transaction_id: uuid.UUID
    amount_cents: int | None = Field(default=None, ge=1)
    reason: str = Field(default="requested_by_customer", max_length=120)


@router.post("/api/v1/billing/refund")
def refund_transaction(
    organization_id: str,
    payload: RefundInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Refund a transaction (development and tests). Elsewhere whoever sells decides it, in the gateway's panel."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.owner)
    if settings().is_production:
        raise HTTPException(403, "REFUND_REQUIRES_OPERATOR")
    tx = db.scalar(
        select(BillingTransaction)
        .where(
            BillingTransaction.id == payload.transaction_id,
            BillingTransaction.organization_id == org_id,
        )
        .with_for_update()
    )
    if tx is None:
        raise HTTPException(404, "TRANSACTION_NOT_FOUND")
    if tx.provider == plans.MANUAL_PROVIDER:  # the money was not charged here: it cannot be returned from here
        raise HTTPException(403, "REFUND_REQUIRES_OPERATOR")
    if tx.status != "succeeded":
        raise HTTPException(409, "TRANSACTION_NOT_REFUNDABLE")

    refund_amount = payload.amount_cents or tx.amount_cents
    if refund_amount > tx.amount_cents:
        raise HTTPException(422, "REFUND_EXCEEDS_TRANSACTION")

    adapter = billing_providers.get_payment_adapter(tx.provider)
    try:
        ref = adapter.refund(
            external_tx_id=tx.external_tx_id,
            amount_cents=refund_amount,
            currency=tx.currency,
            reason=payload.reason,
        )
    except billing_providers.PaymentProviderError as exc:
        raise HTTPException(503 if exc.retryable else 422, exc.code) from None

    tx.status = "refunded"
    refund_tx = BillingTransaction(
        organization_id=org_id,
        provider=tx.provider,
        external_tx_id=ref.refund_id,
        idempotency_key=f"refund:{tx.id}",
        kind="refund",
        plan_code=tx.plan_code,
        billing_cycle=tx.billing_cycle,
        amount_cents=ref.amount_cents,
        currency=ref.currency,
        status="refunded",
        metadata_={"original_tx_id": str(tx.id), "reason": payload.reason},
    )
    db.add(refund_tx)
    audit(db, "billing.refund", "billing_transaction", str(tx.id), user, org_id)
    db.commit()
    return {
        "refund_transaction_id": str(refund_tx.id),
        "original_transaction_id": str(tx.id),
        "external_refund_id": ref.refund_id,
        "amount_cents": ref.amount_cents,
        "currency": ref.currency,
        "status": ref.status,
    }


@router.get("/api/v1/billing/transactions")
def list_transactions(
    organization_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin, scope="usage:read")
    txs = db.scalars(
        select(BillingTransaction)
        .where(BillingTransaction.organization_id == org_id)
        .order_by(BillingTransaction.created_at.desc())
        .limit(limit)
    ).all()
    events = db.scalars(
        select(BillingWebhookEvent)
        .where(BillingWebhookEvent.organization_id == org_id)
        .order_by(BillingWebhookEvent.created_at.desc())
        .limit(limit)
    ).all()
    return {
        "transactions": [
            {
                "id": str(t.id),
                "provider": t.provider,
                "external_tx_id": t.external_tx_id,
                "kind": t.kind,
                "plan_code": t.plan_code,
                "billing_cycle": t.billing_cycle,
                "amount_cents": t.amount_cents,
                "currency": t.currency,
                "status": t.status,
                "error_code": t.error_code,
                "created_at": t.created_at,
            }
            for t in txs
        ],
        "webhook_events": [
            {
                "id": str(e.id),
                "provider": e.provider,
                "event_id": e.event_id,
                "event_type": e.event_type,
                "status": e.status,
                "created_at": e.created_at,
            }
            for e in events
        ],
    }


@router.post("/api/v1/billing/reconcile")
def reconcile_billing(
    organization_id: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Reconcile subscription state, organization plan enum and transaction history."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.owner)
    org = db.scalar(select(Organization).where(Organization.id == org_id).with_for_update())
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")
    sub = _ensure_subscription(db, org)
    expected_enum = plans.db_plan_enum(sub.plan if plans.has_service(sub) else "FREE")
    repaired = False
    if org.plan != expected_enum:
        org.plan = expected_enum
        repaired = True
    audit(db, "billing.reconcile", "organization", str(org.id), user, org.id)
    db.commit()
    spec, _ = plans.effective_plan(db, org)
    return {
        "organization_id": str(org.id),
        "repaired": repaired,
        "status": plans.effective_status(sub),
        "effective_plan": spec.code,
        "configured_plan": sub.plan,
    }


@router.post("/api/v1/billing/webhooks/{provider}")
async def receive_billing_webhook(
    provider: Literal["sandbox", "stripe", "mercadopago", "transbank"],
    request: Request,
    x_billing_signature: str | None = Header(default=None),
    stripe_signature: str | None = Header(default=None),
    x_signature: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Verify HMAC signature + replay window, deduplicate event_id, and apply subscription state transitions.

    With live charges on, Mercado Pago's own notices are read instead (``read_notice``): any answer other than
    2xx makes it send the notice again, so a failure to read its API is an error and nothing is marked as done."""
    raw = await request.body()
    sig = x_billing_signature or stripe_signature or x_signature or ""
    adapter = billing_providers.get_payment_adapter(provider)
    native = adapter.reads_native_notices
    evt: billing_providers.NormalizedWebhookEvent | None
    try:
        if isinstance(adapter, billing_providers.MercadoPagoAdapter) and native:
            query = request.query_params
            evt = await run_in_threadpool(  # it calls the provider's API: not on the event loop
                adapter.read_notice,
                raw,
                topic=query.get("type") or query.get("topic"),
                data_ids=query.getlist("data.id"),
                signature_header=x_signature or "",
                request_id=request.headers.get("x-request-id"),
            )
        else:
            evt = adapter.verify_and_parse_webhook(raw, sig)
    except billing_providers.WebhookSignatureError as exc:
        raise HTTPException(400, str(exc)) from None
    except billing_providers.PaymentProviderError as exc:
        raise HTTPException((503 if exc.retryable else 502) if native else 400, exc.code) from None
    if evt is None:
        return {"received": True, "ignored": True}

    org_id = uuid.UUID(evt.organization_id)
    rls.set_context(db, org_id)
    org = db.scalar(select(Organization).where(Organization.id == org_id).with_for_update())
    if org is None:
        if native:  # sending it again would not make it exist
            logger.warning("%s notice %s names an unknown organization", evt.provider, evt.event_id)
            return {"received": True, "ignored": True}
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")

    existing_evt = db.scalar(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider == evt.provider,
            BillingWebhookEvent.event_id == evt.event_id,
        )
    )
    # What a native notice left for review, or without effect, is looked at again if it is sent again.
    if existing_evt is not None and (not native or existing_evt.status == "processed"):
        return {
            "received": True,
            "duplicate": True,
            "event_id": evt.event_id,
            "status": existing_evt.status,
        }

    sub = _ensure_subscription(db, org)
    outcome: billing_notices.Outcome = "apply"
    reason: str | None = None
    if native:
        outcome, reason, evt = billing_notices.settle(db, sub, evt)
    webhook_row = existing_evt or BillingWebhookEvent(
        organization_id=org.id, provider=evt.provider, event_id=evt.event_id
    )
    webhook_row.event_type = evt.event_type
    webhook_row.status = outcome if outcome in ("ignored", "review") else "processed"
    webhook_row.error_message = reason
    webhook_row.payload_hash = hashlib.sha256(raw).hexdigest()
    db.add(webhook_row)
    if outcome in ("ignored", "review"):
        if outcome == "review":
            logger.warning("%s event %s of organization %s needs review: %s", evt.provider, evt.event_id, org.id, reason)
        db.commit()
        return {"received": True, "duplicate": False, "event_id": evt.event_id, "status": outcome}

    paid = evt.event_type in _PAYMENT_EVENTS
    # An event of a gateway the organization left for a manual sale is recorded, but only a payment takes over.
    applies = outcome == "apply" and (paid or sub.payment_provider != plans.MANUAL_PROVIDER)
    if applies:
        sub.payment_provider = evt.provider
        if evt.external_customer_id:
            sub.external_customer_id = evt.external_customer_id
        if evt.external_subscription_id:
            sub.external_subscription_id = evt.external_subscription_id
        if evt.billing_cycle in ("monthly", "annual"):
            sub.billing_cycle = evt.billing_cycle

    tx_kind = evt.event_type.replace(".", "_")
    tx_status = {"payment.failed": "failed", "payment.refunded": "refunded"}.get(evt.event_type, "succeeded")

    if paid and applies:
        if evt.plan_code:
            _set_plan(org, sub, evt.plan_code)
        sub.status = evt.metadata.get("normalized_status") or "active"
        sub.failed_payment_count = 0
        sub.cancel_at_period_end = evt.ends_at_period_end
        sub.current_period_start = min(evt.occurred_at or utcnow(), utcnow())
        sub.current_period_end = plans.paid_period_end(sub.billing_cycle, sub.current_period_start)
        org.plan = plans.db_plan_enum(sub.plan)
        _close_checkouts(db, org.id)
    elif not applies:
        pass
    elif evt.event_type == "subscription.plan_changed":
        if evt.plan_code:
            _set_plan(org, sub, evt.plan_code)
        sub.status = "active"
    elif evt.event_type == "payment.failed":
        sub.failed_payment_count = (sub.failed_payment_count or 0) + 1
        if sub.failed_payment_count >= 3:
            sub.status = "unpaid"
            org.plan = plans.db_plan_enum("FREE")
        else:
            sub.status = "past_due"
    elif evt.event_type == "subscription.canceled" and evt.ends_at_period_end and _paid_until_later(sub):
        sub.cancel_at_period_end = True
        _close_checkouts(db, org.id)
    elif evt.event_type == "subscription.canceled":
        sub.status = "canceled"
        sub.cancel_at_period_end = False
        org.plan = plans.db_plan_enum("FREE")
        _close_checkouts(db, org.id)
    elif evt.event_type == "payment_method.updated" and sub.status in ("past_due", "incomplete"):
        sub.status = "active"
        sub.failed_payment_count = 0

    idem = f"wh:{evt.provider}:{evt.event_id}"
    if not db.scalar(
        select(BillingTransaction.id).where(
            BillingTransaction.organization_id == org.id,
            BillingTransaction.idempotency_key == idem,
        )
    ):
        db.add(
            BillingTransaction(
                organization_id=org.id,
                provider=evt.provider,
                external_tx_id=evt.external_tx_id or f"tx_{evt.event_id[:24]}",
                idempotency_key=idem,
                kind=tx_kind[:32],
                plan_code=(native and evt.plan_code) or sub.plan,
                billing_cycle=(native and evt.billing_cycle) or sub.billing_cycle,
                amount_cents=evt.amount_cents,
                currency=evt.currency,
                status=tx_status,
                metadata_={
                    "event_id": evt.event_id,
                    "updated_at": utcnow().isoformat(),
                    **(billing_notices.movement_metadata(evt) if native else {}),
                },
            )
        )

    db.commit()
    return {
        "received": True,
        "duplicate": False,
        "event_id": evt.event_id,
        "event_type": evt.event_type,
        "subscription_status": sub.status,
        "plan": sub.plan,
        "failed_payment_count": sub.failed_payment_count,
    }


@router.get("/api/v1/billing/usage")
def billing_usage(
    organization_id: str,
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin, scope="usage:read")
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")
    return plans.usage_snapshot(db, org)


@router.get("/api/v1/billing/statements")
def billing_statements(
    organization_id: str,
    months: int = Query(default=6, ge=1, le=24),
    user: User | ApiPrincipal = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.admin, scope="usage:read")
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(404, "ORGANIZATION_NOT_FOUND")
    return plans.monthly_statements(db, org, months=months)


class CheckoutPreviewInput(BaseModel):
    target_plan: Literal["FREE", "STARTER", "PRO", "PROFESSIONAL", "BUSINESS", "ENTERPRISE"]
    billing_cycle: Literal["monthly", "annual"] = "monthly"


@router.post("/api/v1/billing/checkout-preview")
def checkout_preview(
    organization_id: str,
    payload: CheckoutPreviewInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Payment-provider-ready checkout summary without storing card data or triggering live charges."""
    org_id = api_support.organization_id(organization_id)
    membership(org_id, user, db, Role.owner)
    spec = plans.plan_spec(payload.target_plan)
    amount = spec.annual_price_usd if payload.billing_cycle == "annual" else spec.monthly_price_usd
    return {
        "organization_id": str(org_id),
        "target_plan": spec.code,
        "display_name": spec.display_name,
        "billing_cycle": payload.billing_cycle,
        "estimated_amount_usd": amount,
        "live_charges_enabled": bool(settings().billing_live_enabled),
        "provider_status": "live" if settings().billing_live_enabled else "sandbox_configuration_only",
        "limits": spec.to_dict(),
    }
