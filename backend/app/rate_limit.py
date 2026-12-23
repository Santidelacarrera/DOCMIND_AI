import hashlib
from functools import lru_cache
from typing import Any

from fastapi import HTTPException, Request
from redis import Redis

from app.core import settings

WINDOW_SECONDS = 60


@lru_cache(maxsize=4)
def _client(factory: Any, url: str) -> Any:
    """One client (and its connection pool) per Redis URL for the whole process, instead of a new client
    and a new TCP connection on every request. A failed build is not cached, and redis-py reconnects a
    pooled connection that dropped, so an outage still answers 503 and recovers by itself. Reads time out
    after a second too, so a Redis that accepts the connection but hangs cannot hold the request."""
    return factory.from_url(url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1)


def enforce(request: Request, bucket: str, limit: int, subject: str | None = None) -> None:
    """Fixed-window Redis limiter; fails closed if Redis is unavailable.

    The window is keyed by client address, or by a hash of ``subject`` when given (for
    example a login email) so personal data is never stored in Redis keys.
    """
    if subject is not None:
        identity = hashlib.sha256(subject.encode()).hexdigest()[:32]
    else:
        identity = request.client.host if request.client else "unknown"
    key = f"docmind:rate:{bucket}:{identity}"
    try:
        redis = _client(Redis, settings().effective_redis_url)
        # INCR and EXPIRE in one transaction so a crash can never leave a key without a TTL.
        pipe = redis.pipeline(transaction=True)
        pipe.incr(key)
        pipe.expire(key, WINDOW_SECONDS, nx=True)
        current = int(pipe.execute()[0])
    except Exception:
        raise HTTPException(503, "RATE_LIMIT_UNAVAILABLE") from None
    if current > limit:
        raise HTTPException(429, "RATE_LIMITED", headers={"Retry-After": str(WINDOW_SECONDS)})
