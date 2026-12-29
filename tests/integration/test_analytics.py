"""Phase 04 integration tests: execute the guide's page-7 plan safely."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.helpers import API, bearer, create_dataset
from tests.integration.test_relationships import XLSX_MIME, register_owner, xlsx_bytes


def _upload_demo(client: TestClient, tokens: dict[str, Any], workspace_id: str) -> dict[str, Any]:
    dataset = create_dataset(client, tokens, workspace_id, "demo_v1")
    response = client.post(
        f"{API}/workspaces/{workspace_id}/datasets/{dataset['id']}/versions",
        files={
            "file": (
                "demo.xlsx",
                xlsx_bytes(
                    {
                        "employees": [
                            ["employee_id", "department_id", "salary"],
                            ["E01", "D1", 60000],
                            ["E02", "D1", 80000],
                            ["E03", "D2", 50000],
                            ["E04", "D2", 70000],
                            ["E05", "D3", 95000],
                        ],
                        "departments": [
                            ["department_id", "department_name"],
                            ["D1", "Engineering"],
                            ["D2", "Operations"],
                            ["D3", "Sales"],
                        ],
                    }
                ),
                XLSX_MIME,
            )
        },
        headers=bearer(tokens),
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "ready"
    return dataset


def _approve_relationship(client: TestClient, tokens: dict[str, Any], workspace_id: str) -> str:
    graph = client.get(
        f"{API}/workspaces/{workspace_id}/schema-graph", headers=bearer(tokens)
    ).json()
    assert graph["edge_count"] == 1, graph
    relationship = graph["relationships"][0]
    response = client.post(
        f"{API}/workspaces/{workspace_id}/relationships/{relationship['id']}/review",
        json={"decision": "approve", "join_type": "left", "note": "approved demo relationship"},
        headers=bearer(tokens),
    )
    assert response.status_code == 200, response.text
    return relationship["id"]


def test_execute_page_seven_plan_and_return_chart_contract(client: TestClient) -> None:
    tokens, _user_id, workspace_id = register_owner(client)
    _upload_demo(client, tokens, workspace_id)
    relationship_id = _approve_relationship(client, tokens, workspace_id)

    plan = {
        "engine": "pandas",
        "dataset": "demo_v1",
        "source": "employees",
        "steps": [
            {
                "op": "join",
                "relationship": relationship_id,
                "how": "left",
                "validate": "many_to_one",
            },
            {
                "op": "group_by",
                "keys": ["department_id", "department_name"],
                "metrics": [
                    {"fn": "mean", "col": "salary", "as": "avg_salary"},
                    {"fn": "sum", "col": "salary", "as": "total_salary"},
                    {"fn": "nunique", "col": "employee_id", "as": "headcount"},
                ],
            },
            {"op": "filter", "col": "headcount", "cmp": "gte", "value": 2},
            {
                "op": "sort",
                "by": ["avg_salary", "department_id"],
                "ascending": [False, True],
            },
            {"op": "limit", "rows": 2},
        ],
        "chart": {"type": "bar", "x": "department_name", "y": "avg_salary"},
    }
    response = client.post(
        f"{API}/workspaces/{workspace_id}/analytics/execute",
        json=plan,
        headers=bearer(tokens),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["engine"] == "pandas"
    assert result["source_version"] == 1
    assert result["relationship_ids"] == [relationship_id]
    assert result["row_count"] == 2
    assert result["chart"] == {"type": "bar", "x": "department_name", "y": "avg_salary"}
    assert [row["department_name"] for row in result["rows"]] == ["Engineering", "Operations"]
    assert [row["avg_salary"] for row in result["rows"]] == [70000.0, 60000.0]
    assert [row["total_salary"] for row in result["rows"]] == [140000, 120000]
    assert [row["headcount"] for row in result["rows"]] == [2, 2]


def test_analytics_rejects_unapproved_relationships_and_unknown_fields(
    client: TestClient,
) -> None:
    tokens, _user_id, workspace_id = register_owner(client)
    _upload_demo(client, tokens, workspace_id)
    graph = client.get(
        f"{API}/workspaces/{workspace_id}/schema-graph", headers=bearer(tokens)
    ).json()
    relationship_id = graph["relationships"][0]["id"]
    base = {
        "dataset": "demo_v1",
        "source": "employees",
        "steps": [
            {
                "op": "join",
                "relationship": relationship_id,
                "how": "left",
                "validate": "many_to_one",
            }
        ],
    }
    response = client.post(
        f"{API}/workspaces/{workspace_id}/analytics/execute",
        json=base,
        headers=bearer(tokens),
    )
    assert response.status_code == 422
    assert "approved relationships" in response.json()["detail"]

    invalid = {**base, "unexpected": "must be rejected"}
    response = client.post(
        f"{API}/workspaces/{workspace_id}/analytics/execute",
        json=invalid,
        headers=bearer(tokens),
    )
    assert response.status_code == 422


def test_execute_sql_reproduces_pandas_result_with_read_only_query(
    client: TestClient,
) -> None:
    tokens, _user_id, workspace_id = register_owner(client)
    _upload_demo(client, tokens, workspace_id)
    relationship_id = _approve_relationship(client, tokens, workspace_id)
    plan = {
        "dataset": "demo_v1",
        "source": "employees",
        "steps": [
            {
                "op": "join",
                "relationship": relationship_id,
                "how": "left",
                "validate": "many_to_one",
            },
            {
                "op": "group_by",
                "keys": ["department_id", "department_name"],
                "metrics": [
                    {"fn": "mean", "col": "salary", "as": "avg_salary"},
                    {"fn": "sum", "col": "salary", "as": "total_salary"},
                    {"fn": "nunique", "col": "employee_id", "as": "headcount"},
                ],
            },
            {"op": "filter", "col": "headcount", "cmp": "gte", "value": 2},
            {
                "op": "sort",
                "by": ["avg_salary", "department_id"],
                "ascending": [False, True],
            },
            {"op": "limit", "rows": 2},
        ],
    }
    response = client.post(
        f"{API}/workspaces/{workspace_id}/analytics/execute-sql",
        json=plan,
        headers=bearer(tokens),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["engine"] == "duckdb_sql"
    assert result["parity"]["checked"] is True
    assert result["parity"]["matches"] is True
    assert result["parity"]["compared_rows"] == 2
    assert [row["department_name"] for row in result["rows"]] == ["Engineering", "Operations"]
    assert "SELECT" in result["sql"].upper()
    assert "INSERT" not in result["sql"].upper()
    assert "UPDATE" not in result["sql"].upper()
    assert "DELETE" not in result["sql"].upper()
