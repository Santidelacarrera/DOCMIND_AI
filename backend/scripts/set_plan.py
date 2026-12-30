"""Activate, renew or end an organization's plan after a direct sale (bank transfer, purchase order).

    cd backend && python scripts/set_plan.py (--organization-id <uuid> | --owner-email <email>) --plan STARTER
        [--cycle monthly|annual] [--until YYYY-MM-DD] [--reference <ref> --amount <n> [--currency CLP|USD|UF]]
        [--custom-limits '{"max_users": 50}'] [--yes]
    cd backend && python scripts/set_plan.py --list-due [days]

Nobody can change plan from the application without a payment, so this is how the operator does it. Without
``--yes`` it only shows what it would do and writes nothing. ``--until`` is the last day paid; left out, it is
a month (or a year) from today, or from the end of the current period when the same manual plan is renewed
before it ends. ``--plan FREE`` ends the service.

``--reference`` and ``--amount`` record the sale (a ``manual_sale`` transaction). The reference identifies it
within the organization: repeating the same command writes nothing, and reusing a reference with other data is
refused. Amounts are plain numbers without thousands separators: whole pesos in CLP, up to two decimals in USD
and UF. No tax document is issued here. Every change leaves a ``billing.plan.set_by_operator`` audit entry.

``--list-due`` lists the organizations with a plan whose period ends within that many days (30 by default) or
has already ended. It only reports: nobody loses the service until the operator says so.

It reads every organization through the system database session (no row-level security), so it is for an
operator to run by hand, with the operation DATABASE_URL, never from the API or a scheduled job. Requires
DATABASE_URL. Prints one JSON object. Exit code 2, with nothing written, when the request cannot be done.
"""

import argparse
import json
import re
import sys
import uuid
from dataclasses import fields
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import plans
from app.db import SystemSessionLocal as SessionLocal  # the operator works on any organization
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

MAX_AMOUNT = 2_147_483_647  # billing_transactions.amount_cents is a 32-bit integer column
MAX_REFERENCE = 100
CHILE = ZoneInfo("America/Santiago")  # the last day paid is a Chilean calendar day
GATEWAYS = ("stripe", "mercadopago", "transbank")


class OperatorError(ValueError):
    """The request cannot be done as asked; nothing is written."""

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.details = details


def parse_amount(raw: str, currency: str) -> int:
    """The amount in the currency's minor unit: pesos in CLP, hundredths in USD and UF. "290.000" is refused
    rather than read as 290 pesos."""
    pattern = r"\d+" if currency == "CLP" else r"\d+(\.\d{1,2})?"
    if not re.fullmatch(pattern, raw, flags=re.ASCII):
        rule = "pesos enteros" if currency == "CLP" else "un número con hasta dos decimales, con punto"
        raise OperatorError(f"Monto no válido: en {currency} va {rule}, sin separador de miles.")
    amount = int(Decimal(raw) * (1 if currency == "CLP" else 100))
    if not 0 < amount <= MAX_AMOUNT:
        raise OperatorError("Monto fuera de rango.")
    return amount


def parse_custom_limits(raw: str) -> dict[str, Any] | None:
    """The limits agreed in an ENTERPRISE contract, checked before they reach the quota code. ``{}`` clears them."""
    try:
        data = json.loads(raw)
    except ValueError:
        raise OperatorError("--custom-limits no es JSON válido.") from None
    if not isinstance(data, dict):
        raise OperatorError("--custom-limits debe ser un objeto JSON.")
    valid = {f.name for f in fields(plans.PlanSpec)} - {"code"}
    unknown = sorted(set(data) - valid)
    if unknown:
        raise OperatorError(f"Límites desconocidos: {', '.join(unknown)}.", valid_keys=sorted(valid))
    for key, value in data.items():
        number = isinstance(value, int) and not isinstance(value, bool)
        if key == "features":
            ok = isinstance(value, list) and all(isinstance(x, str) for x in value)
            if ok and (missing := sorted(set(value) - plans.FEATURES.keys())):  # a typo would sell nothing
                raise OperatorError(f"Funciones desconocidas: {', '.join(missing)}.", valid_features=list(plans.FEATURES))
        elif key in ("display_name", "description"):
            ok = isinstance(value, str)
        elif key.endswith("_price_usd"):
            ok = value is None or ((number or isinstance(value, float)) and 0 <= value < float("inf"))
        elif key == "max_upload_bytes":  # the only limit that cannot be "unlimited"
            ok = number and value > 0
        else:
            ok = value is None or (number and value >= 0)
        if not ok:
            raise OperatorError(f"Valor no válido para {key}.")
    return data or None


def _end_of_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=CHILE).astimezone(UTC)


def _cycle(sub: OrganizationSubscription) -> str:
    return "annual" if sub.billing_cycle == "annual" else "monthly"


def _find_organization(db: Session, organization_id: uuid.UUID | None, owner_email: str | None) -> Organization:
    query = select(Organization)
    if organization_id is not None:
        query = query.where(Organization.id == organization_id)
    else:
        query = (
            query.join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(User.email == (owner_email or "").strip().lower(), OrganizationMember.role == Role.owner)
        )
    found = db.scalars(query.order_by(Organization.created_at)).all()
    if not found:
        raise OperatorError("No hay ninguna organización con esos datos.")
    if len(found) > 1:
        raise OperatorError(
            "Esa persona es dueña de más de una organización: repite con --organization-id.",
            organizations=[{"organization_id": str(o.id), "name": o.name, "plan": o.plan.value} for o in found],
        )
    # Same lock the API takes, so a payment event and this change never interleave.
    org = db.scalar(select(Organization).where(Organization.id == found[0].id).with_for_update())
    if org is None:
        raise OperatorError("La organización ya no existe.")
    return org


def _summary(db: Session, org: Organization) -> dict[str, Any]:
    spec, sub = plans.effective_plan(db, org)
    end = sub.current_period_end if sub is not None else None
    return {
        "plan": spec.code,
        "status": plans.effective_status(sub) if sub is not None else "active",
        "billing_cycle": _cycle(sub) if sub is not None else "monthly",
        "payment_provider": sub.payment_provider if sub is not None else "none",
        "period_end": as_aware_utc(end).isoformat() if end is not None else None,
    }


def set_plan(
    *,
    plan: str,
    organization_id: uuid.UUID | None = None,
    owner_email: str | None = None,
    cycle: str = "monthly",
    until: date | None = None,
    reference: str | None = None,
    amount: str | None = None,
    currency: str = "CLP",
    custom_limits: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    reference = (reference or "").strip() or None
    if (reference is None) != (amount is None):
        raise OperatorError("--reference y --amount van juntos: identifican y registran la venta.")
    if reference is not None and len(reference) > MAX_REFERENCE:
        raise OperatorError(f"--reference admite hasta {MAX_REFERENCE} caracteres.")
    if plan == "FREE" and (reference is not None or until is not None):
        raise OperatorError("FREE da de baja el plan: no lleva venta ni fecha de término.")
    if custom_limits is not None and plan != "ENTERPRISE":
        raise OperatorError("--custom-limits solo se usa con ENTERPRISE.")
    limits = parse_custom_limits(custom_limits) if custom_limits is not None else None
    amount_cents = parse_amount(amount, currency) if amount is not None else None
    now = utcnow()
    if until is not None and _end_of_day(until) <= now:
        raise OperatorError("--until ya pasó: debe ser el último día pagado.")

    with SessionLocal() as db:
        org = _find_organization(db, organization_id, owner_email)
        before = _summary(db, org)
        report: dict[str, Any] = {
            "organization_id": str(org.id), "organization": org.name, "before": before, "written": False,
        }
        key = f"manual:{reference.lower()}" if reference is not None else None
        if key is not None:
            sale = db.scalar(select(BillingTransaction).where(
                BillingTransaction.organization_id == org.id, BillingTransaction.idempotency_key == key,
            ))
            if sale is not None:
                same = (
                    (sale.kind, sale.plan_code, sale.billing_cycle, sale.amount_cents, sale.currency)
                    == ("manual_sale", plan, cycle, amount_cents, currency)
                    and (until is None or sale.metadata_.get("period_end") == _end_of_day(until).isoformat())
                )
                if not same:
                    raise OperatorError("Esa referencia ya está registrada en esta organización con otros datos.")
                return {**report, "already_recorded": True}

        sub = plans.get_or_build_subscription(db, org)
        if sub is None:
            sub = OrganizationSubscription(organization_id=org.id, plan=plans.canonical_plan(org.plan))
            db.add(sub)
        warnings: list[str] = []
        if sub.payment_provider in GATEWAYS and sub.external_subscription_id:
            warnings.append(
                f"Había una suscripción en {sub.payment_provider}: cancélala en su panel para que no siga cobrando."
            )
        if plan == "FREE":
            period_end = plans.billing_period(now)[2]
        elif until is not None:
            period_end = _end_of_day(until)
        else:
            start = now
            if (sub.plan, sub.payment_provider) == (plan, plans.MANUAL_PROVIDER) and plans.has_service(sub):
                start = max(now, as_aware_utc(sub.current_period_end or now))
            period_end = _end_of_day(plans.paid_period_end(cycle, start.astimezone(CHILE)).date())
        if custom_limits is not None or sub.plan != plan:
            sub.custom_limits = limits
        sub.plan = plan
        sub.status = "active"
        sub.billing_cycle = cycle
        sub.payment_provider = "none" if plan == "FREE" else plans.MANUAL_PROVIDER
        sub.failed_payment_count = 0
        sub.cancel_at_period_end = False
        sub.current_period_start = now
        sub.current_period_end = period_end
        org.plan = plans.db_plan_enum(plan)
        report["after"] = {
            "plan": plan, "status": "active", "billing_cycle": cycle, "payment_provider": sub.payment_provider,
            "period_end": period_end.isoformat(), "custom_limits": sub.custom_limits,
        }
        report["sale"] = None
        if key is not None and reference is not None and amount_cents is not None:
            db.add(BillingTransaction(
                organization_id=org.id, provider=plans.MANUAL_PROVIDER, external_tx_id=reference,
                idempotency_key=key, kind="manual_sale", plan_code=plan, billing_cycle=cycle,
                amount_cents=amount_cents, currency=currency, status="succeeded",
                metadata_={"period_end": period_end.isoformat()},
            ))
            report["sale"] = {"reference": reference, "amount": amount, "currency": currency}
        report["warnings"] = warnings
        if not confirm:
            db.rollback()
            return report
        db.add(AuditLog(
            organization_id=org.id, actor_id=None, action="billing.plan.set_by_operator",
            target_type="organization", target_id=str(org.id),
            metadata_={
                "previous_plan": before["plan"], "plan": plan, "billing_cycle": cycle,
                "period_end": period_end.isoformat(), "reference": reference,
            },
        ))
        db.commit()
        return {**report, "written": True}


def list_due(days: int) -> dict[str, Any]:
    now = utcnow()
    due = []
    with SessionLocal() as db:
        rows = db.execute(
            select(OrganizationSubscription, Organization)
            .join(Organization, Organization.id == OrganizationSubscription.organization_id)
            .where(
                OrganizationSubscription.plan != "FREE",
                OrganizationSubscription.current_period_end <= now + timedelta(days=days),
            )
            .order_by(OrganizationSubscription.current_period_end)
        ).all()
        for sub, org in rows:
            if sub.current_period_end is None or not plans.has_service(sub):
                continue
            end = as_aware_utc(sub.current_period_end)
            due.append({
                "organization_id": str(org.id),
                "organization": org.name,
                "plan": sub.plan,
                "billing_cycle": _cycle(sub),
                "payment_provider": sub.payment_provider,
                "period_end": end.isoformat(),
                "ended": end <= now,
                "customer_canceled": sub.cancel_at_period_end,
            })
    return {"days": days, "due": due}


def _days(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 3650:
        raise argparse.ArgumentTypeError("entre 0 y 3650")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--organization-id", type=uuid.UUID, help="organización a cambiar")
    target.add_argument("--owner-email", help="correo de quien es dueño de la organización")
    target.add_argument("--list-due", type=_days, nargs="?", const=30, metavar="DÍAS",
                        help="listar los planes que terminan en esos días (30) o ya terminaron")
    parser.add_argument("--plan", type=str.upper, choices=plans.PLAN_ORDER)
    parser.add_argument("--cycle", choices=("monthly", "annual"), default="monthly")
    parser.add_argument("--until", type=date.fromisoformat, help="último día pagado, AAAA-MM-DD")
    parser.add_argument("--reference", help="referencia del pago (número de transferencia o de factura)")
    parser.add_argument("--amount", help="monto recibido, sin separador de miles")
    parser.add_argument("--currency", type=str.upper, choices=("CLP", "USD", "UF"), default="CLP")
    parser.add_argument("--custom-limits", help="límites pactados en ENTERPRISE, en JSON")
    parser.add_argument("--yes", action="store_true", help="escribir el cambio (sin esto solo se muestra)")
    args = parser.parse_args(argv)
    if args.list_due is None and args.plan is None:
        parser.error("falta --plan")
    try:
        if args.list_due is not None:
            report = list_due(args.list_due)
        else:
            report = set_plan(
                plan=args.plan, organization_id=args.organization_id, owner_email=args.owner_email,
                cycle=args.cycle, until=args.until, reference=args.reference, amount=args.amount,
                currency=args.currency, custom_limits=args.custom_limits, confirm=args.yes,
            )
    except OperatorError as exc:
        print(json.dumps({"error": str(exc), **exc.details}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
