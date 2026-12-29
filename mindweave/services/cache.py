"""Scoped prompt, retrieval, and embedding cache (Redis with in-memory TTL fallback).

Cache keys always include workspace_id, user_id, namespace, and a SHA-256 digest
of the scoped request context so answers never leak across tenants, users,
source versions, or models.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any
from uuid import UUID

TTL_BY_NAMESPACE: dict[str, int] = {
    "chat": 900,  # 15 min
    "retrieval": 900,  # 15 min
    "embedding": 7 * 86400,  # 7 days
    "analytics": 300,  # 5 min
}

_LOCK = threading.Lock()
_MEM_CACHE: dict[str, tuple[float, str]] = {}
_STATS: dict[str, int] = {"hits": 0, "misses": 0, "writes": 0}


def build_cache_key(
    *,
    workspace_id: UUID,
    user_id: UUID,
    namespace: str,
    parts: dict[str, Any],
) -> str:
    canonical = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
    return f"mw:{workspace_id}:{namespace}:{user_id}:{digest}"


def _redis_client(redis_url: str | None) -> Any | None:
    if not redis_url:
        return None
    try:
        import redis

        client = redis.from_url(  # type: ignore[no-untyped-call]
            redis_url, socket_connect_timeout=0.5, socket_timeout=0.5
        )
        client.ping()
        return client
    except Exception:
        return None


def get_cached(key: str, *, redis_url: str | None = None) -> Any | None:
    client = _redis_client(redis_url)
    if client is not None:
        raw = client.get(key)
        if raw is not None:
            with _LOCK:
                _STATS["hits"] += 1
            return json.loads(raw)
    now = time.monotonic()
    with _LOCK:
        entry = _MEM_CACHE.get(key)
        if entry is not None:
            expires_at, raw_str = entry
            if expires_at > now:
                _STATS["hits"] += 1
                return json.loads(raw_str)
            del _MEM_CACHE[key]
        _STATS["misses"] += 1
    return None


def set_cached(
    key: str,
    value: Any,
    *,
    namespace: str = "chat",
    ttl_seconds: int | None = None,
    redis_url: str | None = None,
) -> None:
    ttl = ttl_seconds if ttl_seconds is not None else TTL_BY_NAMESPACE.get(namespace, 300)
    raw = json.dumps(value, default=str)
    client = _redis_client(redis_url)
    if client is not None:
        client.setex(key, ttl, raw)
    with _LOCK:
        if len(_MEM_CACHE) > 2000:
            _MEM_CACHE.clear()
        _MEM_CACHE[key] = (time.monotonic() + ttl, raw)
        _STATS["writes"] += 1


def invalidate_workspace_cache(workspace_id: UUID, *, redis_url: str | None = None) -> int:
    prefix = f"mw:{workspace_id}:"
    removed = 0
    client = _redis_client(redis_url)
    if client is not None:
        for key in client.scan_iter(match=f"{prefix}*"):
            client.delete(key)
            removed += 1
    with _LOCK:
        stale = [k for k in _MEM_CACHE if k.startswith(prefix)]
        for k in stale:
            del _MEM_CACHE[k]
            removed += 1
    return removed


def cache_stats(*, redis_url: str | None = None) -> dict[str, Any]:
    backend = "redis" if _redis_client(redis_url) is not None else "memory"
    with _LOCK:
        hits = _STATS["hits"]
        misses = _STATS["misses"]
        total = hits + misses
        return {
            "backend": backend,
            "hits": hits,
            "misses": misses,
            "writes": _STATS["writes"],
            "entries": len(_MEM_CACHE),
            "hit_rate": round(hits / total, 4) if total else 0.0,
            "ttls": dict(TTL_BY_NAMESPACE),
        }
