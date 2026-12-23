"""The OIDC helper's own branches (mejora 34): the redirect it builds, the state cookie it refuses, the
issuer it will not call, and what it does with each answer from the provider. Nothing leaves the test:
httpx is replaced with canned answers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from app import sso
from app.core import settings

SECRET = "unit-test-jwt-secret"
DISCOVERY = {
    "issuer": "https://idp.example",
    "authorization_endpoint": "https://idp.example/authorize",
    "token_endpoint": "https://idp.example/token",
    "userinfo_endpoint": "https://idp.example/userinfo",
}


class _Resp:
    def __init__(self, body: Any, status: int = 200) -> None:
        self._body, self.status_code = body, status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> Any:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.fixture
def cfg(monkeypatch):
    c = settings()
    for name, value in {
        "feature_sso_oidc_enabled": True, "oidc_issuer_url": "https://idp.example", "oidc_client_id": "docmind",
        "oidc_client_secret": None, "oidc_redirect_uri": None, "oidc_allowed_domains": "",
        "frontend_base_url": "https://app.example/",
    }.items():
        monkeypatch.setattr(c, name, value)
    return c


def _provider(monkeypatch, *, token: Any = None, userinfo: Any = None) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def post(url, data, timeout):
        seen["form"] = data
        return token if isinstance(token, _Resp) else _Resp(token if token is not None else {"access_token": "at"})

    def get(url, headers=None, timeout=None):
        seen["auth"] = (headers or {}).get("Authorization")
        return userinfo if isinstance(userinfo, _Resp) else _Resp(userinfo)

    monkeypatch.setattr(sso.httpx, "post", post)
    monkeypatch.setattr(sso.httpx, "get", get)
    return seen


def _code(exc: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str]:
    return exc.value.status_code, str(exc.value.detail)


# -------------------------------------------------------------------- configuration and redirect
def test_configured_needs_the_flag_the_issuer_and_the_client(cfg, monkeypatch) -> None:
    assert sso.oidc_configured()
    monkeypatch.setattr(cfg, "oidc_client_id", None)
    assert not sso.oidc_configured()


def test_the_redirect_uri_is_the_configured_one_or_the_frontends_callback(cfg, monkeypatch) -> None:
    assert sso.effective_redirect_uri() == "https://app.example/api/v1/auth/sso/oidc/callback"
    monkeypatch.setattr(cfg, "oidc_redirect_uri", "  https://sso.example/cb  ")
    assert sso.effective_redirect_uri() == "https://sso.example/cb"


def test_pkce_challenge_is_the_s256_of_the_verifier() -> None:
    verifier, challenge = sso.generate_pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expected and "=" not in challenge


def test_the_authorization_url_keeps_a_query_the_provider_already_has(cfg) -> None:
    url = sso.build_authorization_url({"authorization_endpoint": "https://idp.example/authorize?tenant=t1"},
                                      state="st", challenge="ch")
    query = parse_qs(urlparse(url).query)
    assert query["tenant"] == ["t1"] and query["state"] == ["st"] and query["code_challenge_method"] == ["S256"]
    assert url.count("?") == 1


# -------------------------------------------------------------------- state cookie
def test_a_sealed_state_opens_once_with_the_right_state_and_secret() -> None:
    token = sso.seal_oidc_state("st", "ver", SECRET)
    assert sso.open_oidc_state(token, "st", SECRET) == "ver"
    for bad in [None, "", "no-dot", token + "0"]:
        with pytest.raises(HTTPException, match="INVALID_OIDC_STATE"):
            sso.open_oidc_state(bad, "st", SECRET)
    with pytest.raises(HTTPException, match="INVALID_OIDC_STATE"):
        sso.open_oidc_state(token, "other", SECRET)
    with pytest.raises(HTTPException, match="INVALID_OIDC_STATE"):
        sso.open_oidc_state(token, "st", "another-secret")


def _signed(payload: bytes) -> str:
    b64 = base64.urlsafe_b64encode(payload).decode()
    key = hashlib.sha256(f"docmind-oidc-state:{SECRET}".encode()).digest()
    return f"{b64}.{hmac.new(key, b64.encode(), hashlib.sha256).hexdigest()}"


@pytest.mark.parametrize("payload", [
    b"not json",
    json.dumps(["st"]).encode(),
    json.dumps({"s": "st", "v": "ver", "exp": int(time.time()) - 1}).encode(),  # expired
    json.dumps({"s": "st", "v": "", "exp": int(time.time()) + 60}).encode(),  # no verifier
])
def test_a_correctly_signed_state_with_bad_content_is_refused(payload) -> None:
    with pytest.raises(HTTPException, match="INVALID_OIDC_STATE"):
        sso.open_oidc_state(_signed(payload), "st", SECRET)


# -------------------------------------------------------------------- discovery
def test_discovery_refuses_plain_http_in_production_and_odd_schemes_anywhere(cfg, monkeypatch) -> None:
    monkeypatch.setattr(cfg, "oidc_issuer_url", "http://idp.example")
    monkeypatch.setattr(cfg, "environment", "production")
    with pytest.raises(HTTPException) as exc:
        sso.fetch_oidc_discovery()
    assert _code(exc) == (503, "SSO_OIDC_UNSAFE_ISSUER")
    monkeypatch.setattr(cfg, "environment", "test")
    monkeypatch.setattr(cfg, "oidc_issuer_url", "ftp://idp.example")
    with pytest.raises(HTTPException) as exc:
        sso.fetch_oidc_discovery()
    assert _code(exc) == (503, "SSO_OIDC_INVALID_ISSUER")


@pytest.mark.parametrize("issuer", ["http://idp.example", "http://10.0.0.5:8080", "http://idp.localhost.evil"])
def test_discovery_refuses_a_plain_http_issuer_off_this_machine_in_every_environment(cfg, monkeypatch, issuer) -> None:
    monkeypatch.setattr(cfg, "environment", "staging")
    monkeypatch.setattr(cfg, "oidc_issuer_url", issuer)
    with pytest.raises(HTTPException) as exc:
        sso.fetch_oidc_discovery()
    assert _code(exc) == (503, "SSO_OIDC_UNSAFE_ISSUER")


def test_discovery_allows_a_local_http_idp_outside_production(cfg, monkeypatch) -> None:
    local = {"issuer": "http://localhost:8081", "authorization_endpoint": "http://localhost:8081/authorize",
             "token_endpoint": "http://127.0.0.1:8081/token", "userinfo_endpoint": "http://localhost:8081/userinfo"}
    monkeypatch.setattr(cfg, "oidc_issuer_url", "http://localhost:8081")
    monkeypatch.setattr(sso.httpx, "get", lambda url, timeout: _Resp(local))
    assert sso.fetch_oidc_discovery() == local


@pytest.mark.parametrize(("answer", "detail"), [
    (_Resp({}, status=500), "SSO_OIDC_DISCOVERY_FAILED"),
    (_Resp(ValueError("not json")), "SSO_OIDC_DISCOVERY_FAILED"),
    (_Resp({"authorization_endpoint": "https://idp.example/a"}), "SSO_OIDC_DISCOVERY_INVALID"),
    (_Resp(["not", "an", "object"]), "SSO_OIDC_DISCOVERY_INVALID"),
])
def test_discovery_fails_closed_on_a_bad_answer(cfg, monkeypatch, answer, detail) -> None:
    monkeypatch.setattr(sso.httpx, "get", lambda url, timeout: answer)
    with pytest.raises(HTTPException) as exc:
        sso.fetch_oidc_discovery()
    assert _code(exc) == (503, detail)


def test_discovery_reads_the_well_known_document_of_the_issuer(cfg, monkeypatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(cfg, "oidc_issuer_url", "https://idp.example/")
    monkeypatch.setattr(sso.httpx, "get", lambda url, timeout: seen.append(url) or _Resp(DISCOVERY))
    assert sso.fetch_oidc_discovery() == DISCOVERY
    assert seen == ["https://idp.example/.well-known/openid-configuration"]


def test_discovery_accepts_the_issuer_with_or_without_a_trailing_slash(cfg, monkeypatch) -> None:
    doc = {**DISCOVERY, "issuer": "https://idp.example/"}  # Auth0, for one, writes it with the slash
    monkeypatch.setattr(sso.httpx, "get", lambda url, timeout: _Resp(doc))
    assert sso.fetch_oidc_discovery() == doc


@pytest.mark.parametrize("issuer", [None, "", "https://other-idp.example", "https://idp.example.evil"])
def test_discovery_refuses_a_document_for_another_issuer(cfg, monkeypatch, issuer) -> None:
    doc = {**DISCOVERY, "issuer": issuer} if issuer is not None else {k: v for k, v in DISCOVERY.items() if k != "issuer"}
    monkeypatch.setattr(sso.httpx, "get", lambda url, timeout: _Resp(doc))
    with pytest.raises(HTTPException) as exc:
        sso.fetch_oidc_discovery()
    assert _code(exc) == (503, "SSO_OIDC_ISSUER_MISMATCH")


@pytest.mark.parametrize("environment", ["production", "staging", "test"])
@pytest.mark.parametrize("endpoint", ["authorization_endpoint", "token_endpoint", "userinfo_endpoint"])
def test_discovery_refuses_a_clear_text_endpoint_in_every_environment(cfg, monkeypatch, endpoint, environment) -> None:
    monkeypatch.setattr(cfg, "environment", environment)
    doc = {**DISCOVERY, endpoint: "http://idp.example/x"}
    monkeypatch.setattr(sso.httpx, "get", lambda url, timeout: _Resp(doc))
    with pytest.raises(HTTPException) as exc:
        sso.fetch_oidc_discovery()
    assert _code(exc) == (503, "SSO_OIDC_UNSAFE_ENDPOINT")


def test_discovery_refuses_a_local_http_endpoint_in_production(cfg, monkeypatch) -> None:
    monkeypatch.setattr(cfg, "environment", "production")
    doc = {**DISCOVERY, "token_endpoint": "http://localhost:8081/token"}
    monkeypatch.setattr(sso.httpx, "get", lambda url, timeout: _Resp(doc))
    with pytest.raises(HTTPException) as exc:
        sso.fetch_oidc_discovery()
    assert _code(exc) == (503, "SSO_OIDC_UNSAFE_ENDPOINT")


# -------------------------------------------------------------------- code exchange
def test_the_exchange_sends_the_verifier_and_the_client_secret_when_set(cfg, monkeypatch) -> None:
    monkeypatch.setattr(cfg, "oidc_client_secret", SecretStr("s3cret"))
    seen = _provider(monkeypatch, userinfo={"email": " Ana@Example.COM ", "email_verified": True})
    assert sso.exchange_code_and_get_email(DISCOVERY, code="c", verifier="v") == "ana@example.com"
    assert seen["form"]["code_verifier"] == "v" and seen["form"]["client_secret"] == "s3cret"
    assert seen["auth"] == "Bearer at"


def test_an_empty_client_secret_is_not_sent(cfg, monkeypatch) -> None:
    monkeypatch.setattr(cfg, "oidc_client_secret", SecretStr(""))
    seen = _provider(monkeypatch, userinfo={"email": "a@example.com", "email_verified": True})
    sso.exchange_code_and_get_email(DISCOVERY, code="c", verifier="v")
    assert "client_secret" not in seen["form"]


@pytest.mark.parametrize(("discovery", "token", "userinfo", "expected"), [
    (DISCOVERY, {"token_type": "bearer"}, None, (401, "OIDC_TOKEN_INVALID")),  # no access token
    ({**DISCOVERY, "userinfo_endpoint": ""}, None, None, (401, "OIDC_TOKEN_INVALID")),
    (DISCOVERY, _Resp({}, status=400), None, (401, "OIDC_EXCHANGE_FAILED")),
    (DISCOVERY, None, _Resp({}, status=401), (401, "OIDC_EXCHANGE_FAILED")),
    (DISCOVERY, None, ["a@example.com"], (401, "OIDC_EXCHANGE_FAILED")),  # not an object: was a 500
    (DISCOVERY, None, {"email": "a@example.com"}, (403, "OIDC_EMAIL_UNVERIFIED")),
    (DISCOVERY, None, {"email": "a@example.com", "email_verified": "true"}, (403, "OIDC_EMAIL_UNVERIFIED")),
    (DISCOVERY, None, {"email": "no-at-sign", "email_verified": True}, (403, "OIDC_EMAIL_UNVERIFIED")),
])
def test_the_exchange_refuses_every_incomplete_answer(cfg, monkeypatch, discovery, token, userinfo, expected) -> None:
    _provider(monkeypatch, token=token, userinfo=userinfo)
    with pytest.raises(HTTPException) as exc:
        sso.exchange_code_and_get_email(discovery, code="c", verifier="v")
    assert _code(exc) == expected


def test_only_the_allowed_domains_get_in(cfg, monkeypatch) -> None:
    monkeypatch.setattr(cfg, "oidc_allowed_domains", " Example.com , partner.cl ,")
    _provider(monkeypatch, userinfo={"email": "a@partner.cl", "email_verified": True})
    assert sso.exchange_code_and_get_email(DISCOVERY, code="c", verifier="v") == "a@partner.cl"
    for email in ["a@evil.com", "a@sub.example.com", "a@example.com.evil.com"]:
        _provider(monkeypatch, userinfo={"email": email, "email_verified": True})
        with pytest.raises(HTTPException) as exc:
            sso.exchange_code_and_get_email(DISCOVERY, code="c", verifier="v")
        assert _code(exc) == (403, "OIDC_DOMAIN_NOT_ALLOWED")
