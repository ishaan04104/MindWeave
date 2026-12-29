"""Phase 08 integration tests: resumable threads and stale-result invalidation."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.helpers import API, bearer, create_dataset
from tests.integration.test_relationships import XLSX_MIME, register_owner, xlsx_bytes


def _upload(
    client: TestClient,
    tokens: dict[str, Any],
    workspace_id: str,
    dataset_id: str,
    value: int,
) -> dict[str, Any]:
    response = client.post(
        f"{API}/workspaces/{workspace_id}/datasets/{dataset_id}/versions",
        files={
            "file": (
                f"v{value}.xlsx",
                xlsx_bytes({"data": [["id", "value"], [1, value]]}),
                XLSX_MIME,
            )
        },
        headers=bearer(tokens),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_thread_resumes_and_result_invalidates_after_new_source_version(
    client: TestClient,
) -> None:
    tokens, _user_id, workspace_id = register_owner(client)
    dataset = create_dataset(client, tokens, workspace_id, "metrics")
    first = _upload(client, tokens, workspace_id, dataset["id"], 10)

    created = client.post(
        f"{API}/workspaces/{workspace_id}/threads",
        json={"title": "Quarterly analysis"},
        headers=bearer(tokens),
    )
    assert created.status_code == 201, created.text
    thread_id = created.json()["id"]
    message = client.post(
        f"{API}/workspaces/{workspace_id}/threads/{thread_id}/messages",
        json={"role": "user", "content": "What changed?"},
        headers=bearer(tokens),
    )
    assert message.status_code == 201, message.text
    result = client.post(
        f"{API}/workspaces/{workspace_id}/threads/{thread_id}/results",
        json={
            "kind": "analytics",
            "source_versions": [{"dataset_id": dataset["id"], "version": first["version"]}],
            "payload": {"rows": [{"value": 10}]},
        },
        headers=bearer(tokens),
    )
    assert result.status_code == 201, result.text
    result_id = result.json()["id"]
    assert result.json()["status"] == "valid"

    detail = client.get(
        f"{API}/workspaces/{workspace_id}/threads/{thread_id}",
        headers=bearer(tokens),
    )
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["messages"]) == 1
    assert len(detail.json()["results"]) == 1

    second = _upload(client, tokens, workspace_id, dataset["id"], 20)
    assert second["version"] == 2
    stale = client.get(
        f"{API}/workspaces/{workspace_id}/threads/results/{result_id}",
        headers=bearer(tokens),
    )
    assert stale.status_code == 200, stale.text
    assert stale.json()["status"] == "invalidated"
    assert "source dataset version changed" in stale.json()["invalidation_reason"]


def test_thread_and_result_references_are_isolated_by_owner_and_workspace(
    client: TestClient,
) -> None:
    owner, _user_id, workspace_id = register_owner(client, email="memory-owner@example.com")
    created = client.post(
        f"{API}/workspaces/{workspace_id}/threads",
        json={"title": "Private thread"},
        headers=bearer(owner),
    )
    thread_id = created.json()["id"]
    other, _other_id, other_workspace = register_owner(
        client, email="memory-other@example.com", full_name="Other"
    )
    denied = client.get(
        f"{API}/workspaces/{other_workspace}/threads/{thread_id}",
        headers=bearer(other),
    )
    assert denied.status_code == 404
    missing = client.get(
        f"{API}/workspaces/{workspace_id}/threads/{thread_id}",
        headers=bearer(other),
    )
    assert missing.status_code == 404
