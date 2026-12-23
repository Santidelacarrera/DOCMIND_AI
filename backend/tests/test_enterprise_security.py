"""Tests for enterprise identity & Zero Trust controls: password reset, session revocation, TOTP MFA, and migration 0015."""

from __future__ import annotations

import re
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import create_engine, inspect

from alembic import command
from app import mfa
from app.db import Base, SessionLocal
from app.models import PasswordResetToken, User, utcnow
from app.notifications import ConsoleEmailProvider
from tests.conftest import PASSWORD


def test_password_reset_no_enumeration_single_use_and_revokes_sessions(
    register: Any, client: Any
) -> None:
    ConsoleEmailProvider.sent.clear()
    acct = register()

    # Unknown email must return the exact same 202 response without leaking existence
    unknown_res = client.post(
        "/api/v1/auth/password-reset/request",
        json={"email": "nobody-registered@example.com"},
    )
    assert unknown_res.status_code == 202
    assert unknown_res.json() == {"status": "accepted"}
    assert ConsoleEmailProvider.sent == []

    # Known active email records token and dispatches email
    known_res = client.post(
        "/api/v1/auth/password-reset/request",
        json={"email": acct.email},
    )
    assert known_res.status_code == 202
    assert known_res.json() == {"status": "accepted"}
    assert len(ConsoleEmailProvider.sent) == 1
    _to, _subject, body = ConsoleEmailProvider.sent[-1]
    match = re.search(r"token=([A-Za-z0-9_-]+)", body)
    assert match is not None
    token = match.group(1)

    # Confirm reset with a new valid password
    new_pw = "CorrectHorse!BatteryStaple2026"
    confirm = client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": new_pw},
    )
    assert confirm.status_code == 200
    assert confirm.json()["status"] == "password_updated"

    # Prior JWT must be revoked because session_version incremented
    stale = client.get("/api/v1/auth/me", headers=acct.headers)
    assert stale.status_code == 401

    # Reusing the same token must fail
    reuse = client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "AnotherValidPassword!2026"},
    )
    assert reuse.status_code == 400

    # Login with new password succeeds
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": acct.email, "password": new_pw},
    )
    assert login_res.status_code == 200


def test_expired_password_reset_token_is_rejected(register: Any, client: Any) -> None:
    ConsoleEmailProvider.sent.clear()
    acct = register()
    client.post("/api/v1/auth/password-reset/request", json={"email": acct.email})
    _to, _sub, body = ConsoleEmailProvider.sent[-1]
    token = re.search(r"token=([A-Za-z0-9_-]+)", body).group(1)  # type: ignore[union-attr]

    with SessionLocal.begin() as db:
        row = db.query(PasswordResetToken).first()
        assert row is not None
        row.expires_at = utcnow() - timedelta(minutes=1)

    res = client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": "ExpiredTokenCheck!2026"},
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "INVALID_OR_EXPIRED_RESET_TOKEN"


def test_change_password_and_revoke_all_sessions(register: Any, client: Any) -> None:
    acct = register()
    bad = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "wrong-password", "new_password": "NewValidPassword!2026"},
        headers=acct.headers,
    )
    assert bad.status_code == 401

    ok = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "NewValidPassword!2026"},
        headers=acct.headers,
    )
    assert ok.status_code == 200
    new_token = ok.json()["access_token"]

    # Old bearer token is revoked; new bearer token works
    assert client.get("/api/v1/auth/me", headers=acct.headers).status_code == 401
    new_headers = {"Authorization": f"Bearer {new_token}"}
    assert client.get("/api/v1/auth/me", headers=new_headers).status_code == 200

    # Revoke all sessions invalidates the new token too
    rev = client.post("/api/v1/auth/sessions/revoke-all", headers=new_headers)
    assert rev.status_code == 204
    assert client.get("/api/v1/auth/me", headers=new_headers).status_code == 401


def test_totp_mfa_enrollment_login_enforcement_and_disable(register: Any, client: Any) -> None:
    acct = register()
    me = client.get("/api/v1/auth/me", headers=acct.headers).json()
    assert me["mfa_enabled"] is False

    setup = client.post("/api/v1/auth/mfa/setup", headers=acct.headers)
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/")

    # Invalid TOTP code cannot activate MFA
    bad_enable = client.post(
        "/api/v1/auth/mfa/enable",
        json={"totp_code": "000000"},
        headers=acct.headers,
    )
    # In the 1-in-1M chance 000000 matches, skip assertion; otherwise must fail 400
    if mfa._totp_at(secret, int(time.time() // 30)) != "000000":
        assert bad_enable.status_code == 400

    valid_code = mfa._totp_at(secret, int(time.time() // 30))
    ok_enable = client.post(
        "/api/v1/auth/mfa/enable",
        json={"totp_code": valid_code},
        headers=acct.headers,
    )
    assert ok_enable.status_code == 200
    assert ok_enable.json()["mfa_enabled"] is True

    # Wrong password must never reveal MFA_REQUIRED
    wrong_pw = client.post(
        "/api/v1/auth/login",
        json={"email": acct.email, "password": "wrong-password-123"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json()["detail"] == "INVALID_CREDENTIALS"

    # Correct password without TOTP requires MFA
    missing_code = client.post(
        "/api/v1/auth/login",
        json={"email": acct.email, "password": PASSWORD},
    )
    assert missing_code.status_code == 401
    assert missing_code.json()["detail"] == "MFA_REQUIRED"

    # Correct password with valid TOTP succeeds
    login_ok = client.post(
        "/api/v1/auth/login",
        json={"email": acct.email, "password": PASSWORD, "totp_code": valid_code},
    )
    assert login_ok.status_code == 200
    assert "access_token" in login_ok.json()

    # Disable MFA
    disable_res = client.post(
        "/api/v1/auth/mfa/disable",
        json={"password": PASSWORD, "totp_code": valid_code},
        headers=acct.headers,
    )
    assert disable_res.status_code == 200
    assert disable_res.json()["mfa_enabled"] is False
    assert client.get("/api/v1/auth/me", headers=acct.headers).json()["mfa_enabled"] is False

    with SessionLocal() as db:
        u = db.query(User).filter(User.email == acct.email).one()
        assert u.mfa_enabled is False
        assert u.mfa_secret_encrypted is None


def test_alembic_0015_upgrade_and_downgrade_roundtrip(tmp_path: Path, monkeypatch: Any) -> None:
    from app.core import settings

    db_file = tmp_path / "mig0015.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        eng = create_engine(db_url)
        Base.metadata.create_all(eng)
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)

        command.stamp(cfg, "0015_enterprise_security_agent_costs")
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        assert {"password_reset_tokens", "agent_pending_actions", "ai_usage_events"}.issubset(tables)
        user_cols = {c["name"] for c in insp.get_columns("users")}
        assert {"mfa_enabled", "mfa_secret_encrypted"}.issubset(user_cols)

        command.downgrade(cfg, "0014_hybrid_memory_and_feedback")
        insp_down = inspect(create_engine(db_url))
        tables_down = set(insp_down.get_table_names())
        assert "password_reset_tokens" not in tables_down
        assert "agent_pending_actions" not in tables_down
        assert "ai_usage_events" not in tables_down
        user_cols_down = {c["name"] for c in insp_down.get_columns("users")}
        assert "mfa_enabled" not in user_cols_down
        assert "mfa_secret_encrypted" not in user_cols_down

        command.upgrade(cfg, "head")
        insp_up2 = inspect(create_engine(db_url))
        assert {"password_reset_tokens", "agent_pending_actions", "ai_usage_events"}.issubset(
            set(insp_up2.get_table_names())
        )
        user_cols_up2 = {c["name"] for c in insp_up2.get_columns("users")}
        assert {"mfa_enabled", "mfa_secret_encrypted"}.issubset(user_cols_up2)
    finally:
        monkeypatch.undo()
        settings.cache_clear()


def test_alembic_0016_upgrade_and_downgrade_roundtrip(tmp_path: Path, monkeypatch: Any) -> None:
    from app.core import settings

    db_file = tmp_path / "mig0016.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        eng = create_engine(db_url)
        Base.metadata.create_all(eng)
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.stamp(cfg, "0016_performance_indexes")
        insp = inspect(eng)
        assert "ix_documents_org_deleted_created" in {i["name"] for i in insp.get_indexes("documents")}
        assert "ix_audit_logs_org_created" in {i["name"] for i in insp.get_indexes("audit_logs")}

        command.downgrade(cfg, "0015_enterprise_security_agent_costs")
        insp_down = inspect(create_engine(db_url))
        assert "ix_documents_org_deleted_created" not in {i["name"] for i in insp_down.get_indexes("documents")}

        command.upgrade(cfg, "head")
        insp_up = inspect(create_engine(db_url))
        assert "ix_documents_org_deleted_created" in {i["name"] for i in insp_up.get_indexes("documents")}
        assert "ix_ai_usage_events_org_created" in {i["name"] for i in insp_up.get_indexes("ai_usage_events")}
    finally:
        monkeypatch.undo()
        settings.cache_clear()


def test_enterprise_oidc_sso_disabled_guards_and_pkce_login(client: Any, monkeypatch: Any) -> None:
    import httpx
    from pydantic import SecretStr

    from app.core import settings

    # 1. Disabled by default
    prov_off = client.get("/api/v1/auth/sso/providers")
    assert prov_off.status_code == 200
    assert prov_off.json()["oidc_enabled"] is False
    start_off = client.get("/api/v1/auth/sso/oidc/start", follow_redirects=False)
    assert start_off.status_code == 503

    # 2. Configure mock OIDC IdP
    monkeypatch.setattr(settings(), "feature_sso_oidc_enabled", True)
    monkeypatch.setattr(settings(), "oidc_issuer_url", "https://idp.empresa.example")
    monkeypatch.setattr(settings(), "oidc_client_id", "docmind-client")
    monkeypatch.setattr(settings(), "oidc_client_secret", SecretStr("idp-secret-123"))
    monkeypatch.setattr(settings(), "oidc_allowed_domains", "empresa.cl")

    discovery_doc = {
        "issuer": "https://idp.empresa.example",
        "authorization_endpoint": "https://idp.empresa.example/authorize",
        "token_endpoint": "https://idp.empresa.example/token",
        "userinfo_endpoint": "https://idp.empresa.example/userinfo",
    }
    captured_token_post: dict[str, Any] = {}
    userinfo_state: dict[str, Any] = {"email": "ana@empresa.cl", "email_verified": True}

    class _MockResp:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    monkeypatch.setattr(httpx, "get", lambda url, **kw: _MockResp(discovery_doc if "openid-configuration" in url else userinfo_state))

    def _mock_post(url: str, **kw: Any) -> _MockResp:
        captured_token_post.update(kw.get("data") or {})
        return _MockResp({"access_token": "idp-access-tok"})

    monkeypatch.setattr(httpx, "post", _mock_post)

    assert client.get("/api/v1/auth/sso/providers").json()["oidc_enabled"] is True

    start = client.get("/api/v1/auth/sso/oidc/start", follow_redirects=False)
    assert start.status_code == 302
    loc = start.headers["location"]
    assert "code_challenge_method=S256" in loc
    state = loc.split("state=", 1)[1].split("&", 1)[0]

    # Tampered state fails with 400
    bad_state = client.get(
        f"/api/v1/auth/sso/oidc/callback?code=c1&state={state}-tampered",
        follow_redirects=False,
    )
    assert bad_state.status_code == 400

    # Disallowed domain rejected with 403
    userinfo_state = {"email": "ana@gmail.com", "email_verified": True}
    bad_dom = client.get(
        f"/api/v1/auth/sso/oidc/callback?code=c1&state={state}",
        follow_redirects=False,
    )
    assert bad_dom.status_code == 403

    # Allowed verified domain succeeds, provisions user + sets cookies
    userinfo_state = {"email": "ana@empresa.cl", "email_verified": True}
    ok_cb = client.get(
        f"/api/v1/auth/sso/oidc/callback?code=c2&state={state}",
        follow_redirects=False,
    )
    assert ok_cb.status_code == 302
    assert ok_cb.headers["location"].endswith("/dashboard")
    assert "code_verifier" in captured_token_post
    assert client.get("/api/v1/auth/me").json()["email"] == "ana@empresa.cl"
