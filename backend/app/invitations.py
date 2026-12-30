"""Workspace invitations: issue one, find it by its token and accept it.

Shared by the members endpoints, the registration of an invited person (``app.routers.auth``) and
``scripts/invite_customer.py``, so an invitation means the same thing everywhere.
"""

import hashlib
import uuid
from datetime import timedelta
from secrets import token_urlsafe

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import rls
from app.api_support import audit
from app.core import settings
from app.models import (
    Invitation,
    InvitationStatus,
    OrganizationMember,
    Role,
    User,
    as_aware_utc,
    utcnow,
)


def issue(
    db: Session, organization_id: uuid.UUID, email: str, role: Role, invited_by: User
) -> tuple[Invitation, str]:
    """Add a pending invitation and its audit row; returns it with the link to accept it.

    The link carries the raw token, which exists only here: the row keeps its hash. Does not commit.
    """
    token = token_urlsafe(32)
    invitation = Invitation(
        organization_id=organization_id,
        email=email,
        role=role,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        invited_by=invited_by.id,
        expires_at=utcnow() + timedelta(hours=settings().invitation_expiry_hours),
    )
    db.add(invitation)
    db.flush()
    audit(db, "invitation.create", "invitation", str(invitation.id), invited_by, organization_id)
    return invitation, f"{settings().frontend_base_url}/invitations/accept?token={token}"


def find_pending(db: Session, token: str, email: str) -> Invitation:
    """The invitation behind ``token`` if ``email`` may still accept it, or a stable error code.

    Scopes the session to the invitation's organization. The row is locked, so the same link used
    twice at once, or revoked meanwhile, is settled in order.
    """
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    org = rls.organization_of(db, "docmind_invitation_org", token_hash)
    if org:
        rls.set_context(db, org)
    invitation = db.scalar(
        select(Invitation).where(Invitation.token_hash == token_hash).with_for_update()
    )
    if not invitation or invitation.status != InvitationStatus.pending:
        raise HTTPException(404, "INVITATION_NOT_FOUND")
    if as_aware_utc(invitation.expires_at) < utcnow():
        raise HTTPException(410, "INVITATION_EXPIRED")
    if invitation.email != email:
        raise HTTPException(403, "INVITATION_EMAIL_MISMATCH")
    return invitation


def accept(db: Session, invitation: Invitation, user: User) -> None:
    """Make ``user`` a member with the invited role and close the invitation. Does not commit.

    The seat was counted when the invitation was created (``plans.check_user_seat_quota``)."""
    existing = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == invitation.organization_id,
            OrganizationMember.user_id == user.id,
        )
    )
    if not existing:
        db.add(
            OrganizationMember(
                organization_id=invitation.organization_id, user_id=user.id, role=invitation.role
            )
        )
    invitation.status = InvitationStatus.accepted
    invitation.accepted_at = utcnow()
    audit(
        db, "invitation.accept", "invitation", str(invitation.id), user, invitation.organization_id
    )
