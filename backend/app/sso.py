"""Enterprise OpenID Connect (OIDC) SSO helper with PKCE S256 and HMAC-signed state cookies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException

from app.core import settings

OIDC_STATE_COOKIE = "docmind_oidc_state"
_STATE_TTL_SECONDS = 600


def oidc_configured() -> bool:
    cfg = settings()
    return bool(
        cfg.feature_sso_oidc_enabled
        and cfg.oidc_issuer_url
        and cfg.oidc_client_id
    )


def effective_redirect_uri() -> str:
    cfg = settings()
    if cfg.oidc_redirect_uri:
        return cfg.oidc_redirect_uri.strip()
    base = cfg.frontend_base_url.rstrip("/")
    return f"{base}/api/v1/auth/sso/oidc/callback"


def generate_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _state_signing_key(jwt_secret: str) -> bytes:
    return hashlib.sha256(f"docmind-oidc-state:{jwt_secret}".encode()).digest()


def seal_oidc_state(state: str, verifier: str, jwt_secret: str) -> str:
    payload = {"s": state, "v": verifier, "exp": int(time.time()) + _STATE_TTL_SECONDS}
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(_state_signing_key(jwt_secret), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def open_oidc_state(token: str | None, expected_state: str, jwt_secret: str) -> str:
    if not token or "." not in token:
        raise HTTPException(400, "INVALID_OIDC_STATE")
    b64, sig = token.rsplit(".", 1)
    expected_sig = hmac.new(
        _state_signing_key(jwt_secret), b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(400, "INVALID_OIDC_STATE")
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        raise HTTPException(400, "INVALID_OIDC_STATE") from None
    if (
        not isinstance(data, dict)
        or not hmac.compare_digest(str(data.get("s") or ""), expected_state)
        or int(data.get("exp") or 0) < int(time.time())
        or not data.get("v")
    ):
        raise HTTPException(400, "INVALID_OIDC_STATE")
    return str(data["v"])


_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _safe_url(url: object) -> bool:
    """https, or plain http only to this machine (a local IdP in development). The authorization code,
    the client secret and the access token travel to these addresses, and a staging IdP on another host
    carries a real secret too, so clear text is refused in every environment, not only in production."""
    parts = urlsplit(str(url))
    if parts.scheme == "https" and parts.hostname:
        return True
    return parts.scheme == "http" and (parts.hostname or "") in _LOOPBACK_HOSTS


def fetch_oidc_discovery() -> dict[str, Any]:
    cfg = settings()
    issuer = (cfg.oidc_issuer_url or "").strip().rstrip("/")
    if not issuer.startswith(("https://", "http://")):
        raise HTTPException(503, "SSO_OIDC_INVALID_ISSUER")
    if not _safe_url(issuer) or (cfg.is_production and not issuer.startswith("https://")):
        raise HTTPException(503, "SSO_OIDC_UNSAFE_ISSUER")
    try:
        resp = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=10.0)
        resp.raise_for_status()
        doc = resp.json()
    except Exception:
        raise HTTPException(503, "SSO_OIDC_DISCOVERY_FAILED") from None
    if not isinstance(doc, dict) or not doc.get("authorization_endpoint") or not doc.get("token_endpoint"):
        raise HTTPException(503, "SSO_OIDC_DISCOVERY_INVALID")
    # OpenID Connect Discovery 1.0, section 4.3: the document must name the issuer it was fetched for.
    # Otherwise the login would trust endpoints that belong to another provider. A trailing slash is
    # ignored on both sides: some providers (Auth0, for one) publish their issuer with it.
    if str(doc.get("issuer") or "").strip().rstrip("/") != issuer:
        raise HTTPException(503, "SSO_OIDC_ISSUER_MISMATCH")
    # The same rule as the issuer for every address the login sends something to. The id_token is not
    # used (the email comes from userinfo), so jwks_uri is not checked; check it too if that changes.
    endpoints = [doc["authorization_endpoint"], doc["token_endpoint"]]
    if doc.get("userinfo_endpoint"):
        endpoints.append(doc["userinfo_endpoint"])
    if not all(_safe_url(url) for url in endpoints) or (
        cfg.is_production and not all(str(url).startswith("https://") for url in endpoints)
    ):
        raise HTTPException(503, "SSO_OIDC_UNSAFE_ENDPOINT")
    return doc


def build_authorization_url(discovery: dict[str, Any], *, state: str, challenge: str) -> str:
    cfg = settings()
    params = {
        "response_type": "code",
        "client_id": cfg.oidc_client_id or "",
        "redirect_uri": effective_redirect_uri(),
        "scope": "openid email profile",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    sep = "&" if "?" in str(discovery["authorization_endpoint"]) else "?"
    return f"{discovery['authorization_endpoint']}{sep}{urlencode(params)}"


def exchange_code_and_get_email(discovery: dict[str, Any], *, code: str, verifier: str) -> str:
    cfg = settings()
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": effective_redirect_uri(),
        "client_id": cfg.oidc_client_id or "",
        "code_verifier": verifier,
    }
    if cfg.oidc_client_secret is not None:
        secret = cfg.oidc_client_secret.get_secret_value()
        if secret:
            form["client_secret"] = secret
    try:
        tok_resp = httpx.post(str(discovery["token_endpoint"]), data=form, timeout=10.0)
        tok_resp.raise_for_status()
        tok_data = tok_resp.json()
        access_token = str(tok_data.get("access_token") or "")
        userinfo_ep = str(discovery.get("userinfo_endpoint") or "")
        if not access_token or not userinfo_ep:
            raise HTTPException(401, "OIDC_TOKEN_INVALID")
        info_resp = httpx.get(
            userinfo_ep,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
        info_resp.raise_for_status()
        info = info_resp.json()
        if not isinstance(info, dict):  # a provider answering with a list or a string is not a userinfo
            raise HTTPException(401, "OIDC_EXCHANGE_FAILED")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(401, "OIDC_EXCHANGE_FAILED") from None

    email = str(info.get("email") or "").strip().lower()
    if not email or "@" not in email or info.get("email_verified") is not True:
        raise HTTPException(403, "OIDC_EMAIL_UNVERIFIED")

    allowed = {d.strip().lower() for d in (cfg.oidc_allowed_domains or "").split(",") if d.strip()}
    if allowed:
        domain = email.split("@", 1)[1]
        if domain not in allowed:
            raise HTTPException(403, "OIDC_DOMAIN_NOT_ALLOWED")
    return email
