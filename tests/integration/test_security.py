"""Phase 09 audit and permission integration tests."""

from fastapi.testclient import TestClient

from tests.helpers import API, bearer, personal_workspace, register


def test_agent_route_creates_sanitised_audit_event_and_owner_can_read_it(
    client: TestClient,
) -> None:
    tokens = register(client, "security-owner@example.com", full_name="Security Owner")
    workspace = personal_workspace(client, tokens)
    route = client.post(
        f"{API}/workspaces/{workspace['id']}/agents/route",
        json={"question": "What is the average salary?", "sensitivity": "restricted"},
        headers=bearer(tokens),
    )
    assert route.status_code == 200, route.text
    events = client.get(
        f"{API}/workspaces/{workspace['id']}/security/events",
        headers=bearer(tokens),
    )
    assert events.status_code == 200, events.text
    assert events.json()[0]["event_type"] == "agent.route"
    assert "restricted" in str(events.json()[0]["metadata"])


def test_viewer_cannot_read_security_audit(client: TestClient) -> None:
    tokens = register(client, "security-viewer-owner@example.com", full_name="Owner")
    workspace = personal_workspace(client, tokens)
    other = register(client, "security-viewer@example.com", full_name="Viewer")
    added = client.post(
        f"{API}/workspaces/{workspace['id']}/members",
        json={"email": "security-viewer@example.com", "role": "viewer"},
        headers=bearer(tokens),
    )
    assert added.status_code == 201, added.text
    response = client.get(
        f"{API}/workspaces/{workspace['id']}/security/events",
        headers=bearer(other),
    )
    assert response.status_code == 403
