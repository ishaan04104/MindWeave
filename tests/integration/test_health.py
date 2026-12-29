from __future__ import annotations

from fastapi.testclient import TestClient

from tests.helpers import API


def test_root(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "MindWeave"
    assert body["docs"] == "/docs"
    assert body["health"] == f"{API}/health"


def test_health_reports_database_and_redis(client: TestClient) -> None:
    response = client.get(f"{API}/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["redis"] in {"ok", "unavailable"}
    assert body["app"] == "MindWeave"
    assert body["version"]


def test_openapi_schema_lists_core_routes(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    expected = [
        f"{API}/health",
        f"{API}/auth/register",
        f"{API}/auth/login",
        f"{API}/auth/refresh",
        f"{API}/auth/logout",
        f"{API}/auth/me",
        f"{API}/workspaces",
        f"{API}/workspaces/{{workspace_id}}",
        f"{API}/workspaces/{{workspace_id}}/members",
        f"{API}/workspaces/{{workspace_id}}/datasets",
        f"{API}/workspaces/{{workspace_id}}/datasets/{{dataset_id}}",
    ]
    for path in expected:
        assert path in paths, path
    assert "post" in paths[f"{API}/auth/login"]
    assert "get" in paths[f"{API}/workspaces/{{workspace_id}}/datasets"]
