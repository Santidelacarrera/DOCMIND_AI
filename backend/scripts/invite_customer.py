"""Create a customer's organization and invite its owner by email.

    cd backend && python scripts/invite_customer.py --organization "Estudio Ejemplo" --email duena@example.com
        --operator-email operador@example.com [--print-link] [--yes]

For a deployment with REGISTRATION_MODE=invitation, where nobody can create an organization from the
app (docs/PILOT.md). Without ``--yes`` it only prints what it would do and writes nothing. With it, the
organization is created, the owner invitation is emailed (SMTP_* settings) and both are audited. The
person opens the link, creates their account and enters that organization as its owner.

``--operator-email`` is an existing, active account: every invitation records who sent it, and the email
names them. ``--print-link`` also prints the link, to hand it over through another channel; whoever has
it and the invited address can use it, so treat it as a password.

Running it again for the same organization name and address, while nobody has joined that organization,
does not create a second one: it cancels the earlier invitation and sends a new link (an invitation
expires after INVITATION_EXPIRY_HOURS).

It writes through the system database session (no row-level security), so it is for an operator to run by
hand, never from the API or a scheduled job. Requires DATABASE_URL. Prints one JSON line; exits with 1 if
the email could not be sent (the invitation exists: run it again, or use ``--print-link``).
"""

import argparse
import json
import sys
import uuid
from typing import Any

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select

from app import invitations, notifications
from app.api_support import audit
from app.db import SystemSessionLocal as SessionLocal  # no organization context exists yet
from app.models import (
    Invitation,
    InvitationStatus,
    Organization,
    OrganizationMember,
    Role,
    User,
)


class OperatorNotFound(Exception):
    pass


def _email(value: str) -> str:
    try:
        return str(TypeAdapter(EmailStr).validate_python(value.strip())).lower()
    except ValidationError:
        raise argparse.ArgumentTypeError("not a valid email address") from None


def _organization_name(value: str) -> str:
    name = value.strip()
    if not 1 <= len(name) <= 160 or not name.isprintable():
        raise argparse.ArgumentTypeError("must be 1 to 160 printable characters")
    return name


def _send(email: str, subject: str, body: str) -> str:
    try:
        notifications.email_provider.send(email, subject, body)
    except Exception as exc:
        print(f"the email could not be sent: {type(exc).__name__}", file=sys.stderr)
        return "failed"
    # Without SMTP_HOST (development only) the message is logged, not delivered.
    return "logged" if isinstance(notifications.email_provider, notifications.ConsoleEmailProvider) else "sent"


def invite(*, organization: str, email: str, operator_email: str, apply: bool, print_link: bool) -> dict[str, Any]:
    with SessionLocal() as db:
        operator = db.scalar(select(User).where(User.email == operator_email, User.is_active.is_(True)))
        if operator is None:
            raise OperatorNotFound(operator_email)
        joined = select(OrganizationMember.id).where(OrganizationMember.organization_id == Organization.id)
        earlier = db.scalar(
            select(Invitation)
            .join(Organization, Organization.id == Invitation.organization_id)
            .where(
                Organization.name == organization,
                Invitation.email == email,
                Invitation.role == Role.owner,
                Invitation.status == InvitationStatus.pending,
                ~joined.exists(),
            )
            .order_by(Invitation.created_at.desc())
            .limit(1)
        )
        report: dict[str, Any] = {
            "applied": apply,
            "action": "renew_invitation" if earlier else "create_organization",
            "organization": organization,
            "organization_id": str(earlier.organization_id) if earlier else None,
            "email": email,
            "invited_by": operator.email,
        }
        if not apply:
            return report
        if earlier:
            org_id = earlier.organization_id
            earlier.status = InvitationStatus.revoked
            audit(db, "invitation.revoke", "invitation", str(earlier.id), operator, org_id)
        else:
            org_id = uuid.uuid4()
            db.add(Organization(id=org_id, name=organization))
            db.flush()
            audit(db, "organization.create", "organization", str(org_id), operator, org_id)
        invitation, link = invitations.issue(db, org_id, email, Role.owner, operator)
        subject, body = notifications.invitation_email(organization, operator.email, Role.owner.value, link)
        db.commit()
        report |= {
            "organization_id": str(org_id),
            "invitation_id": str(invitation.id),
            "expires_at": invitation.expires_at.isoformat(),
            "delivery": _send(email, subject, body),
        }
        if print_link:
            report["link"] = link
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--organization", type=_organization_name, required=True, help="the customer's name")
    parser.add_argument("--email", type=_email, required=True, help="address of the person who will own it")
    parser.add_argument("--operator-email", type=_email, required=True, help="existing account that sends the invitation")
    parser.add_argument("--print-link", action="store_true", help="also print the invitation link (with --yes)")
    parser.add_argument("--yes", action="store_true", help="do it; without this nothing is written or sent")
    args = parser.parse_args(argv)
    try:
        report = invite(organization=args.organization, email=args.email, operator_email=args.operator_email,
                        apply=args.yes, print_link=args.print_link)
    except OperatorNotFound:
        parser.error("--operator-email is not an active account")
    print(json.dumps(report, ensure_ascii=False))
    return 1 if report.get("delivery") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
