"""Small HTTP helpers shared by integration tests."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

API = "/api/v1"
DEFAULT_PASSWORD = "CorrectHorse9Battery"


def register(
    client: TestClient,
    email: str,
    *,
    password: str = DEFAULT_PASSWORD,
    full_name: str = "Test User",
) -> dict[str, Any]:
    response = client.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "full_name": full_name},
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def login(client: TestClient, email: str, *, password: str = DEFAULT_PASSWORD) -> dict[str, Any]:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def bearer(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def personal_workspace(client: TestClient, tokens: dict[str, Any]) -> dict[str, Any]:
    """Return the workspace created at registration (the first one, by creation order)."""
    response = client.get(f"{API}/workspaces", headers=bearer(tokens))
    assert response.status_code == 200, response.text
    workspaces = response.json()
    assert len(workspaces) >= 1, workspaces
    result: dict[str, Any] = workspaces[0]
    return result


def create_workspace(client: TestClient, tokens: dict[str, Any], name: str) -> dict[str, Any]:
    response = client.post(f"{API}/workspaces", json={"name": name}, headers=bearer(tokens))
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def add_member(
    client: TestClient,
    tokens: dict[str, Any],
    workspace_id: str,
    email: str,
    role: str = "member",
) -> dict[str, Any]:
    response = client.post(
        f"{API}/workspaces/{workspace_id}/members",
        json={"email": email, "role": role},
        headers=bearer(tokens),
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def create_dataset(
    client: TestClient,
    tokens: dict[str, Any],
    workspace_id: str,
    name: str,
    description: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": name}
    if description is not None:
        payload["description"] = description
    response = client.post(
        f"{API}/workspaces/{workspace_id}/datasets", json=payload, headers=bearer(tokens)
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data
