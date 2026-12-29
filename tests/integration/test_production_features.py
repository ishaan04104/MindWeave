"""Tests for rate limiting, Prometheus /metrics, SSE /chat/stream, and scheduled workflows."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mindweave.backend.models import Workflow
from mindweave.backend.providers import router as provider_router
from mindweave.services.rate_limit import check_rate_limit, reset_memory_buckets
from tests.helpers import API, bearer
from tests.integration.test_relationships import register_owner


def test_sliding_window_rate_limit_blocks_excess() -> None:
    reset_memory_buckets()
    key = "mw:rl:test:client1"
    for _ in range(3):
        allowed, retry_after = check_rate_limit(key, max_requests=3, window_seconds=60)
        assert allowed is True and retry_after == 0
    blocked, retry_after = check_rate_limit(key, max_requests=3, window_seconds=60)
    assert blocked is False and retry_after >= 1


def test_prometheus_metrics_and_summary_endpoint(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    prom = client.get("/metrics")
    assert prom.status_code == 200
    assert "mindweave_http_latency_ms" in prom.text
    assert "mindweave_cache_hit_rate" in prom.text

    summary = client.get(f"{API}/metrics/summary")
    assert summary.status_code == 200
    payload = summary.json()
    assert payload["total_requests"] >= 1
    assert "latency_p95_ms" in payload
    assert "cache" in payload


def test_sse_streaming_chat_emits_meta_deltas_and_done(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens, _uid, ws = register_owner(client)

    def fake_stream(*args: Any, **kwargs: Any) -> Iterator[str]:
        yield "Hello "
        yield "world!"

    monkeypatch.setattr(provider_router, "stream_complete", fake_stream)
    resp = client.post(
        f"{API}/workspaces/{ws}/chat/stream",
        json={"message": "Say hello", "include_context": False},
        headers=bearer(tokens),
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    body = resp.text
    assert "event: meta" in body
    assert "event: delta" in body
    assert "Hello " in body and "world!" in body
    assert "event: done" in body


def test_workflow_schedule_and_run_due(client: TestClient, db_session: Session) -> None:
    tokens, _uid, ws = register_owner(client)
    root = f"{API}/workspaces/{ws}"
    wf = client.post(
        f"{root}/workflows",
        json={
            "name": "Nightly Policy Check",
            "steps": [
                {
                    "name": "rag",
                    "type": "retrieval_search",
                    "config": {"query": "policy", "strategy": "hybrid"},
                }
            ],
        },
        headers=bearer(tokens),
    )
    assert wf.status_code == 201, wf.text
    wf_id = wf.json()["id"]

    # Set daily schedule (1440 min).
    sched = client.put(
        f"{root}/workflows/{wf_id}/schedule",
        json={"interval_minutes": 1440},
        headers=bearer(tokens),
    )
    assert sched.status_code == 200, sched.text
    assert sched.json()["schedule_interval_minutes"] == 1440
    assert sched.json()["next_run_at"] is not None

    # Wind next_run_at into the past so run-due picks it up immediately.
    row = db_session.get(Workflow, wf_id)
    assert row is not None
    row.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()

    ran = client.post(f"{root}/workflows/run-due", headers=bearer(tokens))
    assert ran.status_code == 200, ran.text
    assert ran.json()["count"] == 1
    assert wf_id in ran.json()["executed_workflow_ids"]
