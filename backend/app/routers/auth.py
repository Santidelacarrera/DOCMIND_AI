"""Registration, login, logout, current user and organizations."""

import hashlib
import logging
import uuid
from datetime import timedelta
from secrets import token_urlsafe

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
)
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import invitations, mfa, rls, sso
from app.api_support import Name, audit
from app.core import settings
from app.db import get_db
from app.models import (
    AuditLog,
    Invitation,
    Organization,
    OrganizationMember,
    PasswordResetToken,
    Role,
    User,
    as_aware_utc,
    utcnow,
)
from app.notifications import email_provider, password_reset_email
from app.rate_limit import enforce
from app.security import (
    create_access_token,
    hash_password,
    require_user,
    verify_login_password,
    verify_password,
)

logger = logging.getLogger("docmind")
_config = settings()
_production = _config.is_production

router = APIRouter()


class RegistrationInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=256)
    # Required unless a valid invitation says which organization the person joins.
    organization_name: str = Field(default="", max_length=160)
    invitation_token: str | None = Field(default=None, max_length=256)
    accepted_terms_version: str | None = Field(default=None, max_length=64)


def password_problem(password: str, email: str) -> str | None:
    """Cheap guard against the worst choices; length is the main control."""
    lowered = password.lower()
    local = email.split("@", 1)[0].lower()
    if len(set(password)) < 5:
        return "PASSWORD_TOO_SIMPLE"
    if len(local) >= 4 and local in lowered:
        return "PASSWORD_CONTAINS_EMAIL"
    if lowered in COMMON_PASSWORDS:
        return "PASSWORD_TOO_COMMON"
    return None


COMMON_PASSWORDS = frozenset(
    {
        "passwordpassword",
        "123456789012",
        "qwertyuiopas",
        "password1234",
        "administrator",
        "letmein123456",
        "iloveyou1234",
        "welcome12345",
    }
)


class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=12)


class PasswordResetRequestInput(BaseModel):
    email: EmailStr


class PasswordResetConfirmInput(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class ChangePasswordInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class MfaCodeInput(BaseModel):
    totp_code: str = Field(min_length=6, max_length=12)


class MfaDisableInput(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    totp_code: str = Field(min_length=6, max_length=12)



def set_session_cookies(response: Response, token: str) -> str:
    config = settings()
    csrf = token_urlsafe(32)
    response.set_cookie(
        "access_token",
        token,
        httponly=True,
        secure=config.effective_cookie_secure,
        samesite=config.cookie_samesite,
        max_age=config.access_token_minutes * 60,
        path="/",
    )
    response.set_cookie(
        "csrf_token",
        csrf,
        httponly=False,
        secure=config.effective_cookie_secure,
        samesite=config.cookie_samesite,
        max_age=config.access_token_minutes * 60,
        path="/",
    )
    return csrf


@router.get("/api/v1/public/config")
def public_config() -> dict[str, object]:
    """What the web app shows before anyone signs in: support contact, terms and registration mode."""
    config = settings()
    return {
        "support_email": config.support_email,
        "terms": {
            "version": config.terms_version,
            "terms_url": config.terms_url,
            "privacy_url": config.privacy_url,
        }
        if config.terms_version
        else None,
        "registration_mode": config.registration_mode,
    }


def _registration_invitation(db: Session, token: str | None, email: str) -> Invitation | None:
    """The invitation a registration uses, if any. By invitation only, every reason to refuse looks the same."""
    invitation_only = settings().registration_mode == "invitation"
    if not token:
        if invitation_only:
            raise HTTPException(403, "REGISTRATION_BY_INVITATION_ONLY")
        return None
    try:
        return invitations.find_pending(db, token, email)
    except HTTPException:
        if invitation_only:
            raise HTTPException(403, "REGISTRATION_BY_INVITATION_ONLY") from None
        raise


@router.post("/api/v1/auth/register", status_code=201)
def register(
    payload: RegistrationInput, request: Request, response: Response, db: Session = Depends(get_db)
) -> dict[str, object]:
    """Create an account. With ``invitation_token`` the person joins the inviting organization with the
    invited role; without it, they own a new organization (refused when REGISTRATION_MODE=invitation)."""
    config = settings()
    enforce(request, "register", config.rate_limit_register)
    email = payload.email.lower()
    problem = password_problem(payload.password, email)
    if problem:
        raise HTTPException(422, problem)
    if config.terms_version and payload.accepted_terms_version != config.terms_version:
        raise HTTPException(422, "TERMS_NOT_ACCEPTED")
    # Before looking the address up: a refused invitation answers the same whether or not it has an account.
    invitation = _registration_invitation(db, payload.invitation_token, email)
    org_name = payload.organization_name.strip()
    if invitation is None and not org_name:
        raise HTTPException(422, "Organization name is required")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "EMAIL_EXISTS")
    user = User(id=uuid.uuid4(), email=email, password_hash=hash_password(payload.password))
    org_id = invitation.organization_id if invitation else uuid.uuid4()
    rls.set_context(db, org_id)  # the organization's rows are written in its own context
    rls.set_user(db, user.id)
    db.add(user)
    if invitation is None:
        db.add(Organization(id=org_id, name=org_name))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "EMAIL_EXISTS") from None
    if invitation is None:
        db.add(OrganizationMember(organization_id=org_id, user_id=user.id, role=Role.owner))
    else:
        invitations.accept(db, invitation, user)
    audit(db, "register", "user", str(user.id), user, org_id)
    if config.terms_version:
        db.add(
            AuditLog(
                organization_id=org_id,
                actor_id=user.id,
                action="terms.accept",
                target_type="user",
                target_id=str(user.id),
                metadata_={"version": config.terms_version, "accepted_at": utcnow().isoformat()},
            )
        )
    db.commit()
    token = create_access_token(user)
    csrf = set_session_cookies(response, token)
    return {
        "access_token": token,
        "token_type": "bearer",
        "organization_id": str(org_id),
        "csrf_token": csrf,
    }


@router.post("/api/v1/auth/login")
def login(
    payload: LoginInput, request: Request, response: Response, db: Session = Depends(get_db)
) -> dict[str, object]:
    email = payload.email.lower()
    enforce(request, "login", settings().rate_limit_login)
    # Per-account bucket slows credential stuffing that rotates source addresses.
    enforce(request, "login-account", settings().rate_limit_login, subject=email)
    user = db.scalar(select(User).where(User.email == email))
    if not verify_login_password(user, payload.password) or user is None:
        # Hash the address so the log is useful for spotting stuffing without storing PII.
        logger.warning(
            "login failed account=%s ip=%s",
            hashlib.sha256(email.encode()).hexdigest()[:12],
            request.client.host if request.client else "unknown",
        )
        raise HTTPException(401, "INVALID_CREDENTIALS")
    if user.mfa_enabled:
        if not payload.totp_code or not payload.totp_code.strip():
            raise HTTPException(401, "MFA_REQUIRED")
        if not user.mfa_secret_encrypted:
            raise HTTPException(401, "INVALID_MFA_CODE")
        try:
            secret = mfa.open_mfa_secret(user.id, user.mfa_secret_encrypted)
        except mfa.MfaIntegrityError:
            raise HTTPException(401, "INVALID_MFA_CODE") from None
        if not mfa.verify_totp(secret, payload.totp_code):
            raise HTTPException(401, "INVALID_MFA_CODE")
    rls.set_user(db, user.id)  # the login audit row is the user's own (no organization)
    audit(db, "login", "user", str(user.id), user)
    db.commit()
    token = create_access_token(user)
    csrf = set_session_cookies(response, token)
    return {"access_token": token, "token_type": "bearer", "csrf_token": csrf}


@router.post("/api/v1/auth/logout", status_code=204)
def logout(user: User = Depends(require_user), db: Session = Depends(get_db)) -> Response:
    user.session_version += 1
    rls.set_user(db, user.id)
    audit(db, "logout", "user", str(user.id), user)
    db.commit()
    config = settings()
    response = Response(status_code=204)
    for name, http_only in (("access_token", True), ("csrf_token", False)):
        response.delete_cookie(
            name,
            httponly=http_only,
            secure=config.effective_cookie_secure,
            samesite=config.cookie_samesite,
            path="/",
        )
    return response


@router.post("/api/v1/auth/sessions/revoke-all", status_code=204)
def revoke_all_sessions(user: User = Depends(require_user), db: Session = Depends(get_db)) -> Response:
    """Invalidate every active JWT across all devices for this account."""
    user.session_version += 1
    rls.set_user(db, user.id)
    audit(db, "sessions.revoke_all", "user", str(user.id), user)
    db.commit()
    config = settings()
    response = Response(status_code=204)
    for name, http_only in (("access_token", True), ("csrf_token", False)):
        response.delete_cookie(
            name,
            httponly=http_only,
            secure=config.effective_cookie_secure,
            samesite=config.cookie_samesite,
            path="/",
        )
    return response


@router.post("/api/v1/auth/password-reset/request", status_code=202)
def request_password_reset(
    payload: PasswordResetRequestInput,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Send a single-use password reset link if the email exists; never reveals account existence."""
    email = payload.email.lower()
    enforce(request, "password_reset_request", settings().rate_limit_login)
    enforce(request, "password_reset_account", settings().rate_limit_login, subject=email)
    user = db.scalar(select(User).where(User.email == email))
    if user is not None and user.is_active:
        raw_token = token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        expires = utcnow() + timedelta(minutes=settings().password_reset_expiry_minutes)
        db.add(PasswordResetToken(user_id=user.id, token_hash=token_hash, expires_at=expires))
        rls.set_user(db, user.id)
        audit(db, "password.reset.request", "user", str(user.id), user)
        db.commit()
        reset_url = f"{settings().frontend_base_url}/forgot-password?token={raw_token}"
        subject, body = password_reset_email(reset_url)
        try:
            email_provider.send(email, subject, body)
        except Exception:
            logger.warning("password reset email delivery failed user_id=%s", user.id)
    return {"status": "accepted"}


@router.post("/api/v1/auth/password-reset/confirm")
def confirm_password_reset(
    payload: PasswordResetConfirmInput,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Verify single-use reset token, update password and revoke all active sessions."""
    enforce(request, "password_reset_confirm", settings().rate_limit_login)
    token_hash = hashlib.sha256(payload.token.encode()).hexdigest()
    reset_row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash))
    if (
        reset_row is None
        or reset_row.used_at is not None
        or as_aware_utc(reset_row.expires_at) < utcnow()
    ):
        raise HTTPException(400, "INVALID_OR_EXPIRED_RESET_TOKEN")
    user = db.get(User, reset_row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(400, "INVALID_OR_EXPIRED_RESET_TOKEN")
    problem = password_problem(payload.new_password, user.email)
    if problem:
        raise HTTPException(422, problem)
    user.password_hash = hash_password(payload.new_password)
    user.session_version += 1
    reset_row.used_at = utcnow()
    rls.set_user(db, user.id)
    audit(db, "password.reset.confirm", "user", str(user.id), user)
    db.commit()
    return {"status": "password_updated"}


@router.post("/api/v1/auth/change-password")
def change_password(
    payload: ChangePasswordInput,
    request: Request,
    response: Response,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Change password for authenticated user, revoking prior sessions and refreshing current session."""
    enforce(request, "change_password", settings().rate_limit_login)
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(401, "INVALID_CREDENTIALS")
    problem = password_problem(payload.new_password, user.email)
    if problem:
        raise HTTPException(422, problem)
    user.password_hash = hash_password(payload.new_password)
    user.session_version += 1
    rls.set_user(db, user.id)
    audit(db, "password.change", "user", str(user.id), user)
    db.commit()
    token = create_access_token(user)
    csrf = set_session_cookies(response, token)
    return {"status": "password_updated", "access_token": token, "token_type": "bearer", "csrf_token": csrf}


@router.post("/api/v1/auth/mfa/setup")
def mfa_setup(user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict[str, str]:
    """Generate a new sealed TOTP secret for authenticator enrollment (not active until verified)."""
    secret = mfa.generate_secret()
    user.mfa_secret_encrypted = mfa.seal_mfa_secret(user.id, secret)
    rls.set_user(db, user.id)
    audit(db, "mfa.setup", "user", str(user.id), user)
    db.commit()
    return {"secret": secret, "otpauth_uri": mfa.provisioning_uri(secret, user.email)}


@router.post("/api/v1/auth/mfa/enable")
def mfa_enable(
    payload: MfaCodeInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """Verify a TOTP code from the authenticator app and activate MFA for this user."""
    if not user.mfa_secret_encrypted:
        raise HTTPException(400, "MFA_NOT_INITIALIZED")
    try:
        secret = mfa.open_mfa_secret(user.id, user.mfa_secret_encrypted)
    except mfa.MfaIntegrityError:
        raise HTTPException(400, "MFA_NOT_INITIALIZED") from None
    if not mfa.verify_totp(secret, payload.totp_code):
        raise HTTPException(400, "INVALID_MFA_CODE")
    user.mfa_enabled = True
    rls.set_user(db, user.id)
    audit(db, "mfa.enable", "user", str(user.id), user)
    db.commit()
    return {"mfa_enabled": True}


@router.post("/api/v1/auth/mfa/disable")
def mfa_disable(
    payload: MfaDisableInput,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """Disable TOTP MFA after verifying both password and active TOTP code."""
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "INVALID_CREDENTIALS")
    if user.mfa_enabled:
        if not user.mfa_secret_encrypted:
            raise HTTPException(401, "INVALID_MFA_CODE")
        try:
            secret = mfa.open_mfa_secret(user.id, user.mfa_secret_encrypted)
        except mfa.MfaIntegrityError:
            raise HTTPException(401, "INVALID_MFA_CODE") from None
        if not mfa.verify_totp(secret, payload.totp_code):
            raise HTTPException(401, "INVALID_MFA_CODE")
    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    rls.set_user(db, user.id)
    audit(db, "mfa.disable", "user", str(user.id), user)
    db.commit()
    return {"mfa_enabled": False}


@router.get("/api/v1/auth/me")
def me(request: Request, user: User = Depends(require_user)) -> dict[str, object]:
    csrf = request.cookies.get("csrf_token")
    out: dict[str, object] = {"id": str(user.id), "email": user.email, "mfa_enabled": bool(user.mfa_enabled)}
    if csrf:
        out["csrf_token"] = csrf
    return out


@router.post("/api/v1/organizations", status_code=201)
def create_organization(
    name: str = Name, user: User = Depends(require_user), db: Session = Depends(get_db)
) -> dict[str, str]:
    if settings().registration_mode == "invitation":
        raise HTTPException(403, "ORGANIZATION_CREATION_DISABLED")
    org = Organization(id=uuid.uuid4(), name=name.strip())
    if not org.name:
        raise HTTPException(422, "Organization name is required")
    rls.set_context(db, org.id)
    db.add(org)
    db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=Role.owner))
    audit(db, "organization.create", "organization", str(org.id), user, org.id)
    db.commit()
    return {"id": str(org.id), "name": org.name}


@router.get("/api/v1/organizations")
def organizations(
    user: User = Depends(require_user), db: Session = Depends(get_db)
) -> list[dict[str, str]]:
    return [
        {"id": str(o.id), "name": o.name, "role": m.role.value}
        for o, m in db.execute(
            select(Organization, OrganizationMember)
            .join(OrganizationMember)
            .where(OrganizationMember.user_id == user.id)
        ).all()
    ]


@router.get("/api/v1/auth/sso/providers")
def sso_providers() -> dict[str, object]:
    """Report whether enterprise OIDC SSO is enabled for login UI discovery."""
    enabled = sso.oidc_configured()
    return {
        "oidc_enabled": enabled,
        "oidc_login_url": "/api/v1/auth/sso/oidc/start" if enabled else None,
    }


@router.get("/api/v1/auth/sso/oidc/start")
def oidc_start(request: Request) -> RedirectResponse:
    """Start Authorization Code + PKCE OIDC flow with signed HttpOnly state cookie."""
    enforce(request, "login", settings().rate_limit_login)
    if not sso.oidc_configured():
        raise HTTPException(503, "SSO_OIDC_DISABLED")
    cfg = settings()
    discovery = sso.fetch_oidc_discovery()
    state = token_urlsafe(24)
    verifier, challenge = sso.generate_pkce_pair()
    auth_url = sso.build_authorization_url(discovery, state=state, challenge=challenge)
    sealed = sso.seal_oidc_state(state, verifier, cfg.effective_jwt_secret)
    resp = RedirectResponse(url=auth_url, status_code=302)
    resp.set_cookie(
        sso.OIDC_STATE_COOKIE,
        sealed,
        httponly=True,
        secure=cfg.effective_cookie_secure,
        samesite="lax",
        max_age=600,
        path="/",
    )
    return resp


@router.get("/api/v1/auth/sso/oidc/callback")
def oidc_callback(
    code: str,
    state: str,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Complete OIDC PKCE callback, enforce verified email/domain, and issue session cookies."""
    enforce(request, "login", settings().rate_limit_login)
    if not sso.oidc_configured():
        raise HTTPException(503, "SSO_OIDC_DISABLED")
    cfg = settings()
    verifier = sso.open_oidc_state(
        request.cookies.get(sso.OIDC_STATE_COOKIE),
        state,
        cfg.effective_jwt_secret,
    )
    discovery = sso.fetch_oidc_discovery()
    email = sso.exchange_code_and_get_email(discovery, code=code, verifier=verifier)

    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        if cfg.registration_mode == "invitation":
            # An invited person first registers with the link of their invitation; SSO works from then on.
            raise HTTPException(403, "REGISTRATION_BY_INVITATION_ONLY")
        user = User(
            id=uuid.uuid4(),
            email=email,
            password_hash=hash_password(token_urlsafe(32)),
        )
        org = Organization(id=uuid.uuid4(), name=email.split("@", 1)[1])
        rls.set_context(db, org.id)
        rls.set_user(db, user.id)
        db.add_all([user, org])
        db.flush()
        db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=Role.owner))
    else:
        if not user.is_active:
            raise HTTPException(403, "ACCOUNT_INACTIVE")
        rls.set_user(db, user.id)

    audit(db, "auth.sso.oidc_login", "user", str(user.id), user)
    db.commit()

    token = create_access_token(user)
    target = f"{cfg.frontend_base_url.rstrip('/')}/dashboard"
    resp = RedirectResponse(url=target, status_code=302)
    set_session_cookies(resp, token)
    resp.delete_cookie(sso.OIDC_STATE_COOKIE, path="/")
    return resp
