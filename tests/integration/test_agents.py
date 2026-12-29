"""Phase 07 route endpoint tests."""

from fastapi.testclient import TestClient

from tests.helpers import API, bearer, personal_workspace, register


def test_agent_route_is_workspace_scoped_and_deterministic(client: TestClient) -> None:
    tokens = register(client, "agent-owner@example.com", full_name="Agent Owner")
    workspace = personal_workspace(client, tokens)
    response = client.post(
        f"{API}/workspaces/{workspace['id']}/agents/route",
        json={
            "question": "What is the average salary by department?",
            "intent": "auto",
            "sensitivity": "restricted",
        },
        headers=bearer(tokens),
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["intent"] == "analytics"
    assert payload["provider"] == "deterministic"
    assert payload["server_bound_identity"] is True
    assert payload["remote_allowed"] is False


def test_manual_unavailable_provider_fails_closed(client: TestClient) -> None:
    tokens = register(client, "agent-manual@example.com", full_name="Manual Agent")
    workspace = personal_workspace(client, tokens)
    response = client.post(
        f"{API}/workspaces/{workspace['id']}/agents/route",
        json={
            "question": "Why does login fail?",
            "intent": "retrieval",
            "mode": "manual",
            "provider": "groq",
            "sensitivity": "sensitive",
        },
        headers=bearer(tokens),
    )
    assert response.status_code == 422
