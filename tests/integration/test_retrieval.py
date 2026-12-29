"""Phase 06 integration tests: local retrieval, permissions and citations."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.helpers import API, bearer, create_dataset
from tests.integration.test_ingestion import pdf_bytes
from tests.integration.test_relationships import register_owner


def test_pdf_search_returns_versioned_citation_and_viewer_rechecks_scope(
    client: TestClient,
) -> None:
    tokens, _user_id, workspace_id = register_owner(client)
    dataset = create_dataset(client, tokens, workspace_id, "manual")
    upload = client.post(
        f"{API}/workspaces/{workspace_id}/datasets/{dataset['id']}/versions",
        files={
            "file": (
                "manual.pdf",
                pdf_bytes(["Error E402 is caused by a connection timeout."]),
                "application/pdf",
            )
        },
        headers=bearer(tokens),
    )
    assert upload.status_code == 201, upload.text
    assert upload.json()["status"] == "needs_review"

    advice = client.get(
        f"{API}/workspaces/{workspace_id}/retrieval/advice",
        params={"question": "Where is error E402 documented?"},
        headers=bearer(tokens),
    )
    assert advice.status_code == 200, advice.text
    assert advice.json()["recommended_strategy"] == "exact_field"

    search = client.post(
        f"{API}/workspaces/{workspace_id}/retrieval/search",
        json={"query": "E402", "strategy": "auto", "top_k": 3},
        headers=bearer(tokens),
    )
    assert search.status_code == 200, search.text
    payload = search.json()
    assert payload["strategy"] == "exact_field"
    assert payload["citations"]
    citation = payload["citations"][0]
    assert citation["source_version"] == 1
    assert citation["locator"]["page"] == 1
    assert "E402" in citation["excerpt"]

    viewed = client.get(
        f"{API}/workspaces/{workspace_id}/retrieval/citations/{citation['citation_id']}",
        headers=bearer(tokens),
    )
    assert viewed.status_code == 200, viewed.text
    assert viewed.json()["excerpt"].startswith("Error E402")
    assert viewed.json()["metadata"]["sensitivity"] == "needs_review"

    other_tokens, _other_id, other_workspace = register_owner(
        client, email="other-retrieval@example.com", full_name="Other"
    )
    denied = client.get(
        f"{API}/workspaces/{other_workspace}/retrieval/citations/{citation['citation_id']}",
        headers=bearer(other_tokens),
    )
    assert denied.status_code == 404
