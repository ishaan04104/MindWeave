"""Integration tests for RAG strategy, vector indexing, benchmarks, workflows, agents, runs, ML."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.helpers import API, bearer, create_dataset
from tests.integration.test_ingestion import pdf_bytes
from tests.integration.test_relationships import register_owner


def _upload_csv(
    client: TestClient, tokens: dict[str, str], workspace_id: str, name: str, content: bytes
) -> None:
    dataset = create_dataset(client, tokens, workspace_id, name)
    res = client.post(
        f"{API}/workspaces/{workspace_id}/datasets/{dataset['id']}/versions",
        files={"file": (f"{name}.csv", content, "text/csv")},
        headers=bearer(tokens),
    )
    assert res.status_code == 201, res.text


def test_rag_strategy_index_search_and_benchmark_flow(client: TestClient) -> None:
    tokens, _uid, ws = register_owner(client)
    root = f"{API}/workspaces/{ws}/retrieval"

    dataset = create_dataset(client, tokens, ws, "policies")
    upload = client.post(
        f"{API}/workspaces/{ws}/datasets/{dataset['id']}/versions",
        files={
            "file": (
                "policies.pdf",
                pdf_bytes(
                    [
                        "# Refund Policy\nCustomers receive refunds within 30 days.\n\n"
                        "# Access Policy\nError E402 requires token refresh."
                    ]
                ),
                "application/pdf",
            )
        },
        headers=bearer(tokens),
    )
    assert upload.status_code == 201, upload.text

    # Embedding provider catalog includes local_tfidf ready out of the box.
    catalog = client.get(f"{root}/embedding-providers", headers=bearer(tokens))
    assert catalog.status_code == 200
    assert any(p["provider"] == "local_tfidf" and p["configured"] for p in catalog.json())

    # Update RAG config: section chunking, hybrid RRF, custom top_k & rrf_k.
    saved = client.put(
        f"{root}/config",
        json={
            "embedding_provider": "local_tfidf",
            "chunking_strategy": "section",
            "chunk_size": 500,
            "chunk_overlap": 50,
            "retrieval_strategy": "hybrid",
            "top_k": 3,
            "rrf_k": 40,
            "min_confidence": 0.1,
            "semantic_weight": 0.6,
            "lexical_weight": 0.4,
        },
        headers=bearer(tokens),
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["chunking_strategy"] == "section"

    # Reject remote embedding when local_only is true.
    blocked = client.put(
        f"{root}/config",
        json={"embedding_provider": "google", "local_only": True},
        headers=bearer(tokens),
    )
    assert blocked.status_code == 422

    # Chunk preview works for section, page, delimiter.
    preview = client.post(
        f"{root}/chunks/preview",
        json={"chunking_strategy": "section", "chunk_size": 500, "chunk_overlap": 50},
        headers=bearer(tokens),
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["total_chunks"] >= 2

    # Build vector index.
    built = client.post(f"{root}/index", headers=bearer(tokens))
    assert built.status_code == 201, built.text
    index = built.json()
    assert index["status"] == "ready"
    assert index["chunk_count"] >= 2
    assert index["embedding_dim"] == 384

    # Search uses persisted vector index with hybrid RRF.
    sr = client.post(
        f"{root}/search",
        json={"query": "E402 token refresh", "strategy": "hybrid", "top_k": 3},
        headers=bearer(tokens),
    )
    assert sr.status_code == 200, sr.text
    payload = sr.json()
    assert payload["used_vector_index"] is True
    assert payload["index_id"] == index["id"]
    assert payload["citations"]
    first_chunk_id = payload["citations"][0]["chunk_id"]
    assert payload["citations"][0]["confidence"] > 0

    # Run and persist six-way benchmark.
    bench = client.post(
        f"{root}/benchmark",
        json={
            "name": "Policy check",
            "top_k": 2,
            "cases": [{"query": "E402 token refresh", "relevant_chunk_ids": [first_chunk_id]}],
        },
        headers=bearer(tokens),
    )
    assert bench.status_code == 201, bench.text
    assert bench.json()["results"]["strategies"]["hybrid"]["hit_rate"] == 1.0


def test_workflows_agents_analytics_runs_and_ml_endpoints(client: TestClient) -> None:
    tokens, _uid, ws = register_owner(client)
    root = f"{API}/workspaces/{ws}"
    csv_lines = ["day,revenue,converted"] + [
        f"{i},{100 + i * 10},{0 if i < 10 else 1}" for i in range(1, 21)
    ]
    _upload_csv(client, tokens, ws, "sales", ("\n".join(csv_lines)).encode())

    # Analytics sources & templates.
    sources = client.get(f"{root}/analytics/sources", headers=bearer(tokens))
    assert sources.status_code == 200
    assert sources.json()["tables"]
    templates = client.get(f"{root}/analytics/templates", headers=bearer(tokens))
    assert templates.status_code == 200
    assert templates.json()

    # Agents tools & execution.
    tools = client.get(f"{root}/agents/tools", headers=bearer(tokens))
    assert tools.status_code == 200
    assert any(t["name"] == "list_datasets" for t in tools.json())
    executed = client.post(
        f"{root}/agents/execute",
        json={"tool": "list_datasets", "arguments": {}},
        headers=bearer(tokens),
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["rows"] == 1

    # Workflows CRUD + execute.
    wf = client.post(
        f"{root}/workflows",
        json={
            "name": "Sales Preview",
            "steps": [
                {
                    "name": "preview",
                    "type": "analytics_plan",
                    "config": {"plan": templates.json()[0]["plan"]},
                }
            ],
        },
        headers=bearer(tokens),
    )
    assert wf.status_code == 201, wf.text
    wf_id = wf.json()["id"]
    wf_run = client.post(
        f"{root}/workflows/{wf_id}/run", json={"inputs": {}}, headers=bearer(tokens)
    )
    assert wf_run.status_code == 201, wf_run.text
    assert wf_run.json()["status"] == "completed"

    # Baseline ML prediction.
    ml_res = client.post(
        f"{root}/ml/predict-baseline",
        json={
            "dataset": "sales",
            "source": "sales",
            "target": "revenue",
            "features": ["day"],
        },
        headers=bearer(tokens),
    )
    assert ml_res.status_code == 200, ml_res.text
    assert ml_res.json()["metrics"]["r2"] > 0.99

    # Unified runs timeline.
    runs = client.get(f"{root}/runs", headers=bearer(tokens))
    assert runs.status_code == 200, runs.text
    assert len(runs.json()["workflow_runs"]) == 1
    assert runs.json()["security_events"]
