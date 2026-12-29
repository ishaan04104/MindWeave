"""Sliding-window rate limiting (Redis sorted sets with in-memory fallback)."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import defaultdict, deque
from typing import Any
from uuid import uuid4

from fastapi import Depends, HTTPException, Request, status
from fastapi.params import Depends as DependsParam

from mindweave.backend.auth.dependencies import AppSettings

_LOCK = threading.Lock()
_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def _redis_client(redis_url: str | None) -> Any | None:
    if not redis_url:
        return None
    try:
        import redis

        client = redis.from_url(  # type: ignore[no-untyped-call]
            redis_url, socket_connect_timeout=0.3, socket_timeout=0.3
        )
        client.ping()
        return client
    except Exception:
        return None


def check_rate_limit(
    key: str,
    *,
    max_requests: int,
    window_seconds: int,
    redis_url: str | None = None,
) -> tuple[bool, int]:
    """Return ``(allowed, retry_after_seconds)`` for a sliding window key."""
    now = time.time()
    cutoff = now - window_seconds
    client = _redis_client(redis_url)
    if client is not None:
        pipe = client.pipeline()
        pipe.zremrangebyscore(key, 0, cutoff)
        pipe.zcard(key)
        pipe.zadd(key, {f"{now}:{uuid4().hex[:6]}": now})
        pipe.expire(key, window_seconds + 1)
        _removed, count, _added, _exp = pipe.execute()
        if int(count) >= max_requests:
            return False, max(1, window_seconds)
        return True, 0

    with _LOCK:
        dq = _BUCKETS[key]
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= max_requests:
            retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
            return False, retry_after
        dq.append(now)
        return True, 0


def reset_memory_buckets(redis_url: str | None = None) -> None:
    with _LOCK:
        _BUCKETS.clear()
    client = _redis_client(redis_url)
    if client is not None:
        try:
            keys = list(client.scan_iter(match="mw:rl:*"))
            if keys:
                client.delete(*keys)
        except Exception:
            pass


def rate_limit(
    bucket: str,
    *,
    max_requests: int,
    window_seconds: int = 60,
) -> DependsParam:
    """FastAPI dependency enforcing a per-IP/user sliding window rate limit."""

    def dependency(request: Request, settings: AppSettings) -> None:
        # Prefer authenticated header fingerprint if present; fallback to client IP.
        client_id = request.client.host if request.client else "unknown"
        auth_header = request.headers.get("authorization", "")
        if auth_header:
            digest = hashlib.sha256(auth_header[-32:].encode("utf-8")).hexdigest()[:12]
            client_id = f"{client_id}:{digest}"
        key = f"mw:rl:{bucket}:{client_id}"
        allowed, retry_after = check_rate_limit(
            key,
            max_requests=max_requests,
            window_seconds=window_seconds,
            redis_url=settings.redis_url,
        )
        if not allowed:
            from mindweave.services.metrics import record_rate_limit

            record_rate_limit()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for '{bucket}'. Retry in {retry_after}s.",
                headers={"Retry-After": str(retry_after)},
            )

    return Depends(dependency)  # type: ignore[no-any-return]
