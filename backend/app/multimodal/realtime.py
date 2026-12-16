"""Real-time WebSocket voice helpers: session concurrency limits and principal resolution."""

from __future__ import annotations

import threading
import uuid

from fastapi import HTTPException, WebSocket
from sqlalchemy.orm import Session

from app.models import User
from app.security import ApiPrincipal, membership, resolve_principal_from_token


class RealtimeSessionRegistry:
    """Thread-safe counter enforcing per-user/org concurrent realtime WebSocket sessions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}

    def acquire(self, key: str, max_sessions: int) -> bool:
        with self._lock:
            current = self._counts.get(key, 0)
            if current >= max(1, max_sessions):
                return False
            self._counts[key] = current + 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            current = self._counts.get(key, 0)
            if current <= 1:
                self._counts.pop(key, None)
            else:
                self._counts[key] = current - 1

    def active_count(self, key: str) -> int:
        with self._lock:
            return self._counts.get(key, 0)


session_registry = RealtimeSessionRegistry()


def authenticate_realtime_websocket(
    websocket: WebSocket,
    org_id: uuid.UUID,
    db: Session,
) -> tuple[User | ApiPrincipal, str] | None:
    """Resolve and authorize WebSocket caller against organization scope before accepting."""
    auth_header = websocket.headers.get("authorization") or ""
    token: str | None = None
    if auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    if not token:
        token = websocket.cookies.get("access_token")
    principal = resolve_principal_from_token(token, db)
    if principal is None:
        return None
    try:
        membership(org_id, principal, db, scope="documents:read")
    except HTTPException:
        return None
    actor_id = str(principal.key.id) if isinstance(principal, ApiPrincipal) else str(principal.id)
    return principal, f"{org_id}:{actor_id}"
