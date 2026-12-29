"""Lightweight Prometheus /metrics collector with p50/p95/p99 latency & cache stats."""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from typing import Any

from mindweave.services.cache import cache_stats

_STARTED_AT = time.monotonic()
_LOCK = threading.Lock()
_REQUEST_COUNTS: Counter[tuple[str, str, int]] = Counter()
_LATENCIES_MS: deque[float] = deque(maxlen=2000)
_RATE_LIMITED = 0


def record_request(method: str, path: str, status_code: int, duration_ms: float) -> None:
    with _LOCK:
        _REQUEST_COUNTS[(method, path, status_code)] += 1
        _LATENCIES_MS.append(duration_ms)


def record_rate_limit() -> None:
    global _RATE_LIMITED
    with _LOCK:
        _RATE_LIMITED += 1


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, round((pct / 100.0) * (len(sorted_vals) - 1))))
    return round(sorted_vals[idx], 2)


def metrics_summary(*, redis_url: str | None = None) -> dict[str, Any]:
    with _LOCK:
        total = sum(_REQUEST_COUNTS.values())
        errors = sum(count for (_, _, code), count in _REQUEST_COUNTS.items() if code >= 500)
        vals = sorted(_LATENCIES_MS)
        rl_count = _RATE_LIMITED
    cache = cache_stats(redis_url=redis_url)
    return {
        "uptime_seconds": round(time.monotonic() - _STARTED_AT, 1),
        "total_requests": total,
        "server_errors": errors,
        "rate_limited_requests": rl_count,
        "latency_p50_ms": _percentile(vals, 50),
        "latency_p95_ms": _percentile(vals, 95),
        "latency_p99_ms": _percentile(vals, 99),
        "cache": cache,
    }


def render_prometheus(*, redis_url: str | None = None) -> str:
    """Render metrics in standard Prometheus text exposition format (0.0.4)."""
    summary = metrics_summary(redis_url=redis_url)
    cache = summary["cache"]
    lines = [
        "# HELP mindweave_http_requests_total Total HTTP requests.",
        "# TYPE mindweave_http_requests_total counter",
    ]
    with _LOCK:
        for (method, path, code), count in sorted(_REQUEST_COUNTS.items()):
            lines.append(
                f'mindweave_http_requests_total{{method="{method}",path="{path}",'
                f'status="{code}"}} {count}'
            )
    lines.extend(
        [
            "# HELP mindweave_http_latency_ms HTTP request latency percentiles in ms.",
            "# TYPE mindweave_http_latency_ms gauge",
            f'mindweave_http_latency_ms{{quantile="0.5"}} {summary["latency_p50_ms"]}',
            f'mindweave_http_latency_ms{{quantile="0.95"}} {summary["latency_p95_ms"]}',
            f'mindweave_http_latency_ms{{quantile="0.99"}} {summary["latency_p99_ms"]}',
            "# HELP mindweave_rate_limited_total Total requests rejected with 429.",
            "# TYPE mindweave_rate_limited_total counter",
            f"mindweave_rate_limited_total {summary['rate_limited_requests']}",
            "# HELP mindweave_cache_hits_total Prompt/retrieval cache hits.",
            "# TYPE mindweave_cache_hits_total counter",
            f"mindweave_cache_hits_total {cache['hits']}",
            "# HELP mindweave_cache_misses_total Prompt/retrieval cache misses.",
            "# TYPE mindweave_cache_misses_total counter",
            f"mindweave_cache_misses_total {cache['misses']}",
            "# HELP mindweave_cache_hit_rate Cache hit ratio (0..1).",
            "# TYPE mindweave_cache_hit_rate gauge",
            f"mindweave_cache_hit_rate {cache['hit_rate']}",
            "# HELP mindweave_uptime_seconds Process uptime in seconds.",
            "# TYPE mindweave_uptime_seconds gauge",
            f"mindweave_uptime_seconds {summary['uptime_seconds']}",
        ]
    )
    return "\n".join(lines) + "\n"
