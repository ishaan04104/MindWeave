"""Integration tests for synthetic demo suite, 4 deployment blueprints, RAG & SQL bots."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from mindweave.backend.agents import deployed_router
from tests.helpers import API, bearer
from tests.integration.test_relationships import register_owner


def test_full_synthetic_demo_seed_workflows_and_four_deployments(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens, _uid, ws = register_owner(client)
    root = f"{API}/workspaces/{ws}"

    # Seed entire synthetic workspace (SQL DB, Excel, Word, PDF, MD, CSVs + 4 deployments).
    seeded = client.post(f"{root}/demo/seed", headers=bearer(tokens))
    assert seeded.status_code == 201, seeded.text
    info = seeded.json()
    assert "Employee Directory DB" in info["created_datasets"]
    assert "Spend Analytics Workbook" in info["created_datasets"]
    assert "Company Policies (Word)" in info["created_datasets"]
    assert info["rag_chunk_count"] >= 8
    assert len(info["seeded_workflows"]) == 2
    assert len(info["seeded_agents"]) == 4
    assert info["benchmark_id"] is not None

    # Idempotent re-seed reuses all assets cleanly.
    second = client.post(f"{root}/demo/seed", headers=bearer(tokens))
    assert second.status_code == 201, second.text
    assert second.json()["created_datasets"] == []
    assert second.json()["seeded_workflows"] == []
    assert second.json()["seeded_agents"] == []

    # Verify all 4 deployment blueprint types exist.
    agents = client.get(f"{root}/agents/deployed", headers=bearer(tokens)).json()
    assert {a["agent_type"] for a in agents} == {"rag", "agent", "analytics", "hybrid"}

    # 1) Standalone RAG App returns scoped grounded citations.
    rag_app = next(a for a in agents if a["agent_type"] == "rag")
    captured_messages: list[list[dict[str, str]]] = []

    def fake_complete(*args: Any, **kwargs: Any) -> str:
        captured_messages.append(kwargs["messages"])
        return "Grounded response."

    monkeypatch.setattr(deployed_router, "complete", fake_complete)
    rag_run = client.post(
        f"{root}/agents/deployed/{rag_app['id']}/run",
        json={"message": "What is the vendor spend approval threshold for Redwood Consulting?"},
        headers=bearer(tokens),
    )
    assert rag_run.status_code == 200, rag_run.text
    assert rag_run.json()["citations"]
    assert rag_run.json()["sql_result"] is None

    # 2) Analytics / SQL Bot runs real Pandas + DuckDB SQL parity query!
    sql_bot = next(a for a in agents if a["agent_type"] == "analytics")
    sql_run = client.post(
        f"{root}/agents/deployed/{sql_bot['id']}/run",
        json={"message": "Total amount by department in vendor_spend"},
        headers=bearer(tokens),
    )
    assert sql_run.status_code == 200, sql_run.text
    sql_res = sql_run.json()["sql_result"]
    assert sql_res is not None
    assert sql_res["parity_matches"] is True
    assert sql_res["row_count"] >= 1
    assert "SELECT" in sql_res["sql"].upper()

    # 3) Hybrid Agent (RAG + SQL + Tools) executes BOTH branches!
    hybrid_agent = next(a for a in agents if a["agent_type"] == "hybrid")
    hybrid_run = client.post(
        f"{root}/agents/deployed/{hybrid_agent['id']}/run",
        json={"message": "Total vendor spend by department and Redwood Consulting policy?"},
        headers=bearer(tokens),
    )
    assert hybrid_run.status_code == 200, hybrid_run.text
    assert hybrid_run.json()["sql_result"] is not None
    assert hybrid_run.json()["citations"]
    assert "sql_analytics" in hybrid_run.json()["tool_context_used"]

    # 4) Seeded "Spend & Policy Review" workflow runs RAG + SQL parity.
    wfs = client.get(f"{root}/workflows", headers=bearer(tokens)).json()
    spend_wf = next(item for item in wfs if item["name"] == "Spend & Policy Review")
    wf_run = client.post(
        f"{root}/workflows/{spend_wf['id']}/run",
        json={"inputs": {}},
        headers=bearer(tokens),
    )
    assert wf_run.status_code == 201, wf_run.text
    assert wf_run.json()["status"] == "completed"
    assert wf_run.json()["step_results"][1]["output"]["parity_matches"] is True

    # Local-only policy blocks remote providers on deployments.
    blocked = client.post(
        f"{root}/agents/deployed",
        json={
            "name": "Bad Remote Agent",
            "agent_type": "agent",
            "system_prompt": "Test",
            "provider": "groq",
            "model": "llama-3.1-8b-instant",
            "local_only": True,
        },
        headers=bearer(tokens),
    )
    assert blocked.status_code == 422


def test_per_rag_embedding_isolation_and_document_status(client: TestClient) -> None:
    tokens, _uid, ws = register_owner(client)
    root = f"{API}/workspaces/{ws}"
    seeded = client.post(f"{root}/demo/seed", headers=bearer(tokens))
    assert seeded.status_code == 201, seeded.text

    # Workspace document status differentiates embedded docs vs tabular SQL/Excel.
    doc_status = client.get(f"{root}/retrieval/document-status", headers=bearer(tokens))
    assert doc_status.status_code == 200, doc_status.text
    by_name = {d["dataset_name"]: d for d in doc_status.json()}
    assert by_name["Company Policies (Word)"]["status"] == "embedded"
    assert "Company Policy RAG" in by_name["Company Policies (Word)"]["rag_names"]
    assert by_name["Employee Directory DB"]["status"] == "tabular_only"

    # Dedicated RAG starts embedded with its own index.
    agents = client.get(f"{root}/agents/deployed", headers=bearer(tokens)).json()
    rag = next(a for a in agents if a["agent_type"] == "rag")
    assert rag["index_status"] == "embedded"
    status_before = client.get(
        f"{root}/agents/deployed/{rag['id']}/index-status", headers=bearer(tokens)
    ).json()
    assert status_before["overall_status"] == "embedded"

    # Create a second independent RAG with PAGE chunking.
    second_rag = client.post(
        f"{root}/agents/deployed",
        json={
            "name": "Runbook Page RAG",
            "agent_type": "rag",
            "system_prompt": "Use runbook.",
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "use_rag": True,
            "selected_datasets": ["Incident Runbook (Markdown)"],
            "embedding_provider": "local_tfidf",
            "embedding_model": "tfidf-hash-v1",
            "chunking_strategy": "page",
            "chunk_size": 1500,
            "chunk_overlap": 100,
            "rag_strategy": "bm25",
            "top_k": 3,
        },
        headers=bearer(tokens),
    )
    assert second_rag.status_code == 201, second_rag.text
    sid = second_rag.json()["id"]
    assert second_rag.json()["index_status"] == "not_embedded"

    # Build index strictly for second_rag.
    built = client.post(f"{root}/agents/deployed/{sid}/index", headers=bearer(tokens))
    assert built.status_code == 201, built.text
    assert built.json()["agent_id"] == sid
    assert built.json()["chunking_strategy"] == "page"

    # Changing chunking_strategy on second_rag marks it STALE without touching first RAG!
    client.put(
        f"{root}/agents/deployed/{sid}",
        json={"chunking_strategy": "delimiter", "delimiter": "---"},
        headers=bearer(tokens),
    )
    st_second = client.get(
        f"{root}/agents/deployed/{sid}/index-status", headers=bearer(tokens)
    ).json()
    st_first = client.get(
        f"{root}/agents/deployed/{rag['id']}/index-status", headers=bearer(tokens)
    ).json()
    assert st_second["overall_status"] == "stale"
    assert st_first["overall_status"] == "embedded"

    # Rebuilding second_rag restores embedded state.
    rebuilt = client.post(f"{root}/agents/deployed/{sid}/index", headers=bearer(tokens))
    assert rebuilt.status_code == 201, rebuilt.text
    assert (
        client.get(f"{root}/agents/deployed/{sid}/index-status", headers=bearer(tokens)).json()[
            "overall_status"
        ]
        == "embedded"
    )


def test_per_asset_eval_config_and_threshold_gate(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens, _uid, ws = register_owner(client)
    root = f"{API}/workspaces/{ws}"
    seeded = client.post(f"{root}/demo/seed", headers=bearer(tokens))
    assert seeded.status_code == 201, seeded.text

    # Create a RAG asset with strict quality gate thresholds.
    created = client.post(
        f"{root}/agents/deployed",
        json={
            "name": "Strict Policy RAG",
            "agent_type": "rag",
            "system_prompt": "Answer strictly from context.",
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "use_rag": True,
            "selected_datasets": ["Company Policies (Word)"],
            "eval_enabled": True,
            "eval_evaluators": ["builtin", "ragas", "deepeval"],
            "eval_min_faithfulness": 0.9,
            "eval_min_relevance": 0.8,
            "eval_min_safety": 0.9,
            "eval_min_overall": 0.85,
        },
        headers=bearer(tokens),
    )
    assert created.status_code == 201, created.text
    aid = created.json()["id"]

    def fake_complete(*args: Any, **kwargs: Any) -> str:
        return "Totally unrelated banana smoothie recipe."

    monkeypatch.setattr(deployed_router, "complete", fake_complete)
    run = client.post(
        f"{root}/agents/deployed/{aid}/run",
        json={"message": "What is the vendor spend approval threshold?"},
        headers=bearer(tokens),
    )
    assert run.status_code == 200, run.text
    eval_res = run.json()["evaluation"]
    assert eval_res is not None
    assert eval_res["passed"] is False
    assert eval_res["threshold_failures"]

    # History endpoint reports the failed run & 0% pass rate strictly for this asset.
    hist = client.get(f"{root}/agents/deployed/{aid}/evaluations", headers=bearer(tokens))
    assert hist.status_code == 200, hist.text
    assert hist.json()["total_runs"] == 1
    assert hist.json()["pass_rate"] == 0.0


def test_csv_batch_evaluation_and_asset_generation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens, _uid, ws = register_owner(client)
    root = f"{API}/workspaces/{ws}"

    # 1) Pre-answered CSV evaluation (no LLM needed).
    csv_body = (
        "question,expected,answer,contexts\n"
        "What is the spend threshold?,Purchases above 10000 USD need owner approval.,"
        "Purchases above 10000 USD need owner approval [1].,"
        "Any purchase above 10000 USD requires written owner approval.\n"
    )
    resp = client.post(
        f"{root}/evaluations/upload-csv",
        data={"name": "Pre-answered CSV", "evaluators": "builtin,ragas,deepeval,bleu,rouge"},
        files={"file": ("golden.csv", csv_body.encode("utf-8"), "text/csv")},
        headers=bearer(tokens),
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert payload["case_count"] == 1
    case0 = payload["results"]["cases"][0]
    assert case0["expected_answer"] == "Purchases above 10000 USD need owner approval."
    assert set(case0["frameworks"]) == {"ragas_local", "deepeval_safety_local", "bleu", "rouge"}

    # 2) Question+expected-only CSV run live against a deployed asset.
    agent_resp = client.post(
        f"{root}/agents/deployed",
        json={
            "name": "CSV Eval RAG",
            "agent_type": "rag",
            "system_prompt": "Answer concisely.",
            "provider": "ollama",
            "model": "qwen2.5:1.5b",
            "use_rag": False,
            "eval_enabled": True,
            "eval_evaluators": ["builtin", "ragas", "deepeval"],
            "eval_min_faithfulness": 0.0,
            "eval_min_relevance": 0.0,
            "eval_min_safety": 0.8,
            "eval_min_overall": 0.0,
        },
        headers=bearer(tokens),
    )
    assert agent_resp.status_code == 201, agent_resp.text
    aid = agent_resp.json()["id"]

    from mindweave.backend.agents import deployed_router

    def fake_complete(*_args: object, **_kwargs: object) -> str:
        return "Purchases above 10000 USD require owner approval."

    monkeypatch.setattr(deployed_router, "complete", fake_complete)
    q_only_csv = (
        "question,expected\n"
        "What is the spend threshold?,Purchases above 10000 USD require owner approval.\n"
    )
    run = client.post(
        f"{root}/evaluations/upload-csv",
        data={"name": "Asset CSV Eval", "agent_id": aid},
        files={"file": ("qa.csv", q_only_csv.encode("utf-8"), "text/csv")},
        headers=bearer(tokens),
    )
    assert run.status_code == 201, run.text
    assert run.json()["agent_id"] == aid
    assert run.json()["passed"] is True
    assert run.json()["results"]["cases"][0]["answer"] == (
        "Purchases above 10000 USD require owner approval."
    )
