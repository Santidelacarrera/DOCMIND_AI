"""RFC 6238 TOTP multi-factor authentication and AES-GCM secret sealing.

Uses Python standard library primitives (hmac, hashlib, base64, struct) plus cryptography's
AESGCM so no extra runtime dependency is required.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
import uuid
from urllib.parse import quote

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core import settings

NONCE = 12
TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6


class MfaIntegrityError(RuntimeError):
    """Stored MFA secret could not be authenticated or decrypted."""


def _mfa_key(user_id: uuid.UUID) -> bytes:
    cfg = settings()
    secret = (
        cfg.conversation_encryption_key.get_secret_value()
        if cfg.conversation_encryption_key and cfg.conversation_encryption_key.get_secret_value().strip()
        else cfg.effective_jwt_secret
    )
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"docmind-mfa-v1",
        info=str(user_id).encode(),
    ).derive(secret.encode())


def generate_secret() -> str:
    """Return a 160-bit Base32 secret (no padding) compatible with authenticator apps."""
    raw = secrets.token_bytes(20)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def provisioning_uri(secret: str, email: str, issuer: str = "DocMind AI") -> str:
    label = quote(f"{issuer}:{email}", safe=":")
    iss = quote(issuer, safe="")
    return f"otpauth://totp/{label}?secret={secret}&issuer={iss}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP_SECONDS}"


def _totp_at(secret: str, counter: int) -> str:
    padded = secret.strip().upper().replace(" ", "")
    padding = (-len(padded)) % 8
    key = base64.b32decode(padded + ("=" * padding), casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**TOTP_DIGITS)
    return f"{code_int:0{TOTP_DIGITS}d}"


def verify_totp(secret: str, code: str, *, window: int = 1, now: float | None = None) -> bool:
    """Constant-time RFC 6238 verification within +/- ``window`` 30-second steps."""
    cleaned = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(cleaned) != TOTP_DIGITS:
        return False
    current_step = int((now if now is not None else time.time()) // TOTP_STEP_SECONDS)
    try:
        for delta in range(-window, window + 1):
            expected = _totp_at(secret, current_step + delta)
            if hmac.compare_digest(cleaned.encode(), expected.encode()):
                return True
    except Exception:
        return False
    return False


def seal_mfa_secret(user_id: uuid.UUID, secret: str) -> bytes:
    nonce = os.urandom(NONCE)
    aad = f"mfa:{user_id}".encode()
    return nonce + AESGCM(_mfa_key(user_id)).encrypt(nonce, secret.encode("ascii"), aad)


def open_mfa_secret(user_id: uuid.UUID, payload: bytes) -> str:
    if len(payload) <= NONCE:
        raise MfaIntegrityError("MFA_INTEGRITY_ERROR")
    aad = f"mfa:{user_id}".encode()
    try:
        raw = AESGCM(_mfa_key(user_id)).decrypt(payload[:NONCE], payload[NONCE:], aad)
    except InvalidTag:
        raise MfaIntegrityError("MFA_INTEGRITY_ERROR") from None
    return raw.decode("ascii")
