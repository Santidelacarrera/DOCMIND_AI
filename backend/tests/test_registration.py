"""Registration: terms by version, joining with an invitation, and the invitation-only mode."""

import re
import uuid
from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app import sso
from app.core import Settings, settings
from app.db import SessionLocal
from app.models import AuditLog, Invitation, Organization, User, utcnow
from app.notifications import ConsoleEmailProvider
from tests.conftest import PASSWORD
from tests.test_staging_settings import staging_settings

TERMS = {
    "terms_version": "2026-12",
    "terms_url": "https://example.com/terminos",
    "privacy_url": "https://example.com/privacidad",
}


@pytest.fixture
def configure(monkeypatch: pytest.MonkeyPatch) -> Any:
    def _configure(**values: object) -> None:
        for name, value in values.items():
            monkeypatch.setattr(settings(), name, value)

    return _configure


def _register(client: Any, email: str, **extra: object) -> Any:
    response = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD, **extra})
    client.cookies.clear()
    return response


def _invite(client: Any, owner: Any, email: str, role: str = "MEMBER") -> tuple[str, str]:
    created = client.post(
        f"/api/v1/invitations?organization_id={owner.org}", json={"email": email, "role": role}, headers=owner.headers
    )
    assert created.status_code == 201, created.text
    match = re.search(r"token=([\w-]+)", ConsoleEmailProvider.sent[-1][2])
    assert match is not None
    return created.json()["id"], match.group(1)


def _organizations(client: Any, token: str) -> list[dict[str, str]]:
    return client.get("/api/v1/organizations", headers={"Authorization": f"Bearer {token}"}).json()


def _user_exists(email: str) -> bool:
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == email)) is not None


def _organization_count() -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count()).select_from(Organization)) or 0)


# ---------------------------------------------------------------- public configuration
def test_public_config_needs_no_session_and_is_empty_by_default(client: Any) -> None:
    response = client.get("/api/v1/public/config")
    assert response.status_code == 200
    assert response.json() == {"support_email": None, "terms": None, "registration_mode": "open"}


def test_public_config_shows_support_terms_and_mode_only(client: Any, configure: Any) -> None:
    configure(support_email="soporte@example.com", registration_mode="invitation", **TERMS)
    assert client.get("/api/v1/public/config").json() == {
        "support_email": "soporte@example.com",
        "terms": {"version": "2026-12", "terms_url": TERMS["terms_url"], "privacy_url": TERMS["privacy_url"]},
        "registration_mode": "invitation",
    }


def test_blank_settings_mean_unset() -> None:
    config = Settings(_env_file=None, support_email=" ", terms_version="", terms_url="", privacy_url="")  # type: ignore[call-arg]
    assert (config.support_email, config.terms_version, config.terms_url, config.privacy_url) == (None,) * 4
    assert config.registration_mode == "open"


@pytest.mark.parametrize("values", [
    {"support_email": "no-es-un-correo"},
    {"registration_mode": "closed"},
    {"terms_version": "1"},
    {**TERMS, "privacy_url": ""},
    {**TERMS, "terms_url": "javascript:alert(1)"},
    {**TERMS, "terms_url": "/terminos"},
])
def test_invalid_registration_settings_are_refused(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)  # type: ignore[arg-type, call-arg]


def test_the_links_must_be_https_in_production() -> None:
    assert Settings(_env_file=None, **{**TERMS, "terms_url": "http://localhost:3000/t"}).terms_version  # type: ignore[arg-type, call-arg]
    assert staging_settings(**TERMS).terms_version == "2026-12"
    with pytest.raises(ValidationError, match="PRIVACY_URL"):
        staging_settings(**{**TERMS, "privacy_url": "http://example.com/privacidad"})


# ---------------------------------------------------------------- terms
@pytest.mark.parametrize("sent", [{}, {"accepted_terms_version": None}, {"accepted_terms_version": "2026-11"}])
def test_registration_needs_the_current_terms_version(client: Any, configure: Any, sent: dict[str, Any]) -> None:
    configure(**TERMS)
    refused = _register(client, "ana@example.com", organization_name="Ana", **sent)
    assert (refused.status_code, refused.json()["detail"]) == (422, "TERMS_NOT_ACCEPTED")
    assert not _user_exists("ana@example.com")


def test_accepting_the_terms_is_audited_with_version_and_date(client: Any, configure: Any) -> None:
    configure(**TERMS)
    created = _register(client, "ana@example.com", organization_name="Ana", accepted_terms_version="2026-12")
    assert created.status_code == 201, created.text
    with SessionLocal() as db:
        user = db.scalars(select(User).where(User.email == "ana@example.com")).one()
        row = db.scalars(select(AuditLog).where(AuditLog.action == "terms.accept")).one()
    assert row.actor_id == user.id and row.target_id == str(user.id)
    assert str(row.organization_id) == created.json()["organization_id"]
    assert row.metadata_["version"] == "2026-12" and row.metadata_["accepted_at"].startswith(str(utcnow().year))


def test_without_a_terms_version_nothing_is_asked_or_recorded(client: Any) -> None:
    assert _register(client, "ana@example.com", organization_name="Ana").status_code == 201
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "terms.accept")) is None


# ---------------------------------------------------------------- joining with an invitation
@pytest.mark.parametrize("mode", ["open", "invitation"])
def test_an_invited_person_registers_straight_into_the_organization(
    client: Any, register: Any, configure: Any, mode: str
) -> None:
    owner = register("owner")
    invitation_id, token = _invite(client, owner, "nueva@example.com", "ADMIN")
    configure(registration_mode=mode, **TERMS)
    before = _organization_count()
    created = _register(client, "Nueva@example.com", invitation_token=token, accepted_terms_version="2026-12")
    assert created.status_code == 201, created.text
    assert created.json()["organization_id"] == owner.org
    mine = _organizations(client, created.json()["access_token"])
    assert [(o["id"], o["role"]) for o in mine] == [(owner.org, "ADMIN")]
    assert _organization_count() == before
    with SessionLocal() as db:
        invitation = db.get(Invitation, uuid.UUID(invitation_id))
        assert invitation is not None and invitation.status.value == "ACCEPTED" and invitation.accepted_at
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(owner.org))))
    assert {"invitation.accept", "terms.accept", "register"} <= actions
    # The link works once.
    again = _register(client, "nueva@example.com", invitation_token=token, accepted_terms_version="2026-12")
    assert again.status_code == (404 if mode == "open" else 403)


def test_a_bad_invitation_never_falls_back_to_a_new_organization(client: Any, register: Any) -> None:
    owner = register("owner")
    _, token = _invite(client, owner, "nueva@example.com")
    expired_id, expired = _invite(client, owner, "tarde@example.com")
    revoked_id, revoked = _invite(client, owner, "fuera@example.com")
    with SessionLocal() as db:
        late = db.get(Invitation, uuid.UUID(expired_id))
        assert late is not None
        late.expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    assert client.delete(
        f"/api/v1/invitations/{revoked_id}?organization_id={owner.org}", headers=owner.headers
    ).status_code == 204
    for email, used, expected in [
        ("nueva@example.com", "not-a-token", (404, "INVITATION_NOT_FOUND")),
        ("otra@example.com", token, (403, "INVITATION_EMAIL_MISMATCH")),
        # The address of an existing account gets the same answer as any other.
        (owner.email, token, (403, "INVITATION_EMAIL_MISMATCH")),
        ("tarde@example.com", expired, (410, "INVITATION_EXPIRED")),
        ("fuera@example.com", revoked, (404, "INVITATION_NOT_FOUND")),
    ]:
        refused = _register(client, email, organization_name="Propia", invitation_token=used)
        assert (refused.status_code, refused.json()["detail"]) == expected
        assert email == owner.email or not _user_exists(email)


def test_an_existing_account_is_told_to_sign_in_and_keeps_its_invitation(client: Any, register: Any) -> None:
    owner, person = register("owner"), register("person")
    _, token = _invite(client, owner, person.email)
    refused = _register(client, person.email, invitation_token=token)
    assert (refused.status_code, refused.json()["detail"]) == (409, "EMAIL_EXISTS")
    accepted = client.post("/api/v1/invitations/accept", json={"token": token}, headers=person.headers)
    assert accepted.status_code == 200


@pytest.mark.parametrize("extra", [{}, {"organization_name": ""}, {"organization_name": "   "}])
def test_a_new_organization_still_needs_a_name(client: Any, extra: dict[str, str]) -> None:
    assert _register(client, "ana@example.com", **extra).status_code == 422
    assert not _user_exists("ana@example.com")


# ---------------------------------------------------------------- by invitation only
def test_by_invitation_only_every_other_registration_gets_the_same_answer(
    client: Any, register: Any, configure: Any
) -> None:
    owner = register("owner")
    _, token = _invite(client, owner, "nueva@example.com")
    configure(registration_mode="invitation")
    for email, extra in [
        ("nadie@example.com", {}),
        (owner.email, {}),
        ("nadie@example.com", {"invitation_token": "not-a-token"}),
        ("nadie@example.com", {"invitation_token": token}),
        (owner.email, {"invitation_token": token}),
    ]:
        refused = _register(client, email, organization_name="Propia", **extra)
        assert (refused.status_code, refused.json()["detail"]) == (403, "REGISTRATION_BY_INVITATION_ONLY")
    assert not _user_exists("nadie@example.com")


def test_by_invitation_only_nobody_creates_organizations_from_the_app(
    client: Any, register: Any, configure: Any
) -> None:
    owner = register("owner")
    configure(registration_mode="invitation")
    refused = client.post("/api/v1/organizations?name=Otra", headers=owner.headers)
    assert (refused.status_code, refused.json()["detail"]) == (403, "ORGANIZATION_CREATION_DISABLED")
    configure(registration_mode="open")
    assert client.post("/api/v1/organizations?name=Otra", headers=owner.headers).status_code == 201


def test_by_invitation_only_sso_signs_in_known_accounts_and_creates_none(
    client: Any, register: Any, configure: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = register("person")
    emails = iter(["desconocida@example.com", person.email, "desconocida@example.com"])
    monkeypatch.setattr(sso, "oidc_configured", lambda: True)
    monkeypatch.setattr(sso, "open_oidc_state", lambda *_args: "verifier")
    monkeypatch.setattr(sso, "fetch_oidc_discovery", dict)
    monkeypatch.setattr(sso, "exchange_code_and_get_email", lambda *_args, **_kwargs: next(emails))
    configure(registration_mode="invitation")

    def callback() -> Any:
        response = client.get("/api/v1/auth/sso/oidc/callback?code=c&state=s", follow_redirects=False)
        client.cookies.clear()
        return response

    before = _organization_count()
    refused = callback()
    assert (refused.status_code, refused.json()["detail"]) == (403, "REGISTRATION_BY_INVITATION_ONLY")
    assert not _user_exists("desconocida@example.com") and _organization_count() == before
    assert callback().status_code == 302
    configure(registration_mode="open")
    assert callback().status_code == 302
    assert _user_exists("desconocida@example.com") and _organization_count() == before + 1
