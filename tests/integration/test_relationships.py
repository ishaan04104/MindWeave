"""Phase 03 exit condition: render a schema graph, approve a key and reject an
ambiguous join; plus discovery, join planning, permissions and isolation."""

from __future__ import annotations

import io
import uuid
from datetime import date
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mindweave.backend.models import TableKey, TableRelationship
from mindweave.ingestion.relationships import (
    Cardinality,
    JoinType,
    RelationshipStatus,
    columns_fingerprint,
)
from tests.helpers import (
    API,
    add_member,
    bearer,
    create_dataset,
    personal_workspace,
    register,
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def xlsx_bytes(sheets: dict[str, list[list[object]]]) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def register_owner(
    client: TestClient, email: str = "owner@example.com", full_name: str = "Owner"
) -> tuple[dict[str, Any], str, str]:
    tokens = register(client, email, full_name=full_name)
    me = client.get(f"{API}/auth/me", headers=bearer(tokens))
    assert me.status_code == 200, me.text
    workspace = personal_workspace(client, tokens)
    return tokens, me.json()["id"], workspace["id"]


def upload_xlsx(
    client: TestClient,
    tokens: dict[str, Any],
    workspace_id: str,
    dataset_name: str,
    filename: str,
    sheets: dict[str, list[list[object]]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    dataset = create_dataset(client, tokens, workspace_id, dataset_name)
    response = client.post(
        f"{API}/workspaces/{workspace_id}/datasets/{dataset['id']}/versions",
        files={"file": (filename, xlsx_bytes(sheets), XLSX_MIME)},
        headers=bearer(tokens),
    )
    assert response.status_code == 201, response.text
    return dataset, response.json()


def graph_url(workspace_id: str) -> str:
    return f"{API}/workspaces/{workspace_id}/schema-graph"


def render_url(workspace_id: str) -> str:
    return f"{API}/workspaces/{workspace_id}/schema-graph/render"


def relationships_url(workspace_id: str, relationship_id: str | None = None) -> str:
    base = f"{API}/workspaces/{workspace_id}/relationships"
    return f"{base}/{relationship_id}/review" if relationship_id else base


def discover_url(workspace_id: str) -> str:
    return f"{API}/workspaces/{workspace_id}/relationships/discover"


def paths_url(workspace_id: str, source: str, target: str) -> str:
    return (
        f"{API}/workspaces/{workspace_id}/join-paths"
        f"?source_table_id={source}&target_table_id={target}"
    )


def keys_url(workspace_id: str, key_id: str | None = None) -> str:
    base = f"{API}/workspaces/{workspace_id}/keys"
    return f"{base}/{key_id}" if key_id else base


def get_graph(client: TestClient, tokens: dict[str, Any], workspace_id: str) -> dict[str, Any]:
    response = client.get(graph_url(workspace_id), headers=bearer(tokens))
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def node_by_label(graph: dict[str, Any], label: str) -> dict[str, Any]:
    for node in graph["nodes"]:
        if node["label"] == label:
            return node
    raise AssertionError(f"node {label!r} not in {[node['label'] for node in graph['nodes']]}")


# ---------------------------------------------------------------------------
# Exit condition: schema graph, approve a key, review joins
# ---------------------------------------------------------------------------


def test_upload_discovers_relationship_and_renders_schema_graph(
    client: TestClient,
) -> None:
    owner, _owner_id, wid = register_owner(client)
    _dataset, version = upload_xlsx(
        client,
        owner,
        wid,
        "hr",
        "hr.xlsx",
        {
            "Employees": [
                ["employee_id", "department_id"],
                ["E001", "D1"],
                ["E002", "D1"],
                ["E003", "D2"],
                ["E004", "D9"],
            ],
            "Departments": [
                ["department_id", "department_name"],
                ["D1", "Sales"],
                ["D2", "Engineering"],
                ["D3", "Research"],
            ],
        },
    )
    assert version["status"] == "ready"
    assert len(version["tables"]) == 2

    graph = get_graph(client, owner, wid)
    assert graph["workspace_id"] == wid
    assert graph["node_count"] == 2
    assert graph["edge_count"] == 1
    assert graph["proposed_count"] == 1
    assert graph["approved_count"] == 0
    assert graph["rejected_count"] == 0
    assert graph["ambiguous_count"] == 0

    employees = node_by_label(graph, "hr.Employees")
    departments = node_by_label(graph, "hr.Departments")
    assert employees["dataset_name"] == "hr"
    assert employees["table_name"] == "Employees"
    assert employees["version"] == 1
    assert employees["kind"] == "data"
    assert employees["row_count"] == 4
    assert employees["column_count"] == 2
    assert employees["candidate_keys"] == [["employee_id"]]
    assert employees["approved_keys"] == []
    emp_columns = {column["name"]: column for column in employees["columns"]}
    assert emp_columns["employee_id"]["is_candidate_key"] is True
    assert emp_columns["employee_id"]["is_approved_key"] is False
    assert emp_columns["department_id"]["is_candidate_key"] is False
    assert emp_columns["department_id"]["sensitivity"] == "sensitive"
    dept_columns = {column["name"]: column for column in departments["columns"]}
    assert dept_columns["department_id"]["is_candidate_key"] is True
    assert ["department_id"] in departments["candidate_keys"]

    (relationship,) = graph["relationships"]
    assert relationship["status"] == "proposed"
    assert relationship["cardinality"] == "many_to_one"
    assert relationship["join_type"] == "left"
    assert relationship["from_table_id"] == employees["table_id"]
    assert relationship["to_table_id"] == departments["table_id"]
    assert relationship["from_dataset_name"] == "hr"
    assert relationship["from_table_name"] == "Employees"
    assert relationship["from_version"] == 1
    assert relationship["to_version"] == 1
    assert relationship["from_columns"] == ["department_id"]
    assert relationship["to_columns"] == ["department_id"]
    assert relationship["from_label"] == "hr.Employees.department_id"
    assert relationship["to_label"] == "hr.Departments.department_id"
    assert relationship["ambiguous"] is False
    assert relationship["ambiguity_reason"] is None
    assert relationship["score"] == 0.8
    assert relationship["decided_by_id"] is None
    assert relationship["decided_at"] is None
    assert relationship["decision_note"] is None

    evidence = relationship["evidence"]
    assert evidence["source_rows"] == 4
    assert evidence["source_non_null"] == 4
    assert evidence["source_null"] == 0
    assert evidence["source_distinct"] == 3
    assert evidence["source_duplicate_count"] == 1
    assert evidence["target_rows"] == 3
    assert evidence["target_non_null"] == 3
    assert evidence["target_distinct"] == 3
    assert evidence["target_unique"] is True
    assert evidence["matched_source_distinct"] == 2
    assert evidence["unmatched_source_distinct"] == 1
    assert evidence["matched_source_rows"] == 3
    assert evidence["unmatched_source_rows"] == 1
    assert evidence["overlap_fraction"] == 0.6667
    assert evidence["name_match"] == "exact_column_name"
    assert evidence["name_score"] == 1.0
    assert evidence["values_masked"] is True
    # Sensitive values are masked in stored evidence.
    assert evidence["unmatched_examples"] == ["***"]
    assert "D9" not in str(relationship)

    response = client.get(render_url(wid), headers=bearer(owner))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    svg = response.text
    assert svg.startswith("<svg")
    assert 'class="schema-graph"' in svg
    assert f'data-table-id="{employees["table_id"]}"' in svg
    assert f'data-table-id="{departments["table_id"]}"' in svg
    assert f'data-relationship-id="{relationship["id"]}"' in svg
    assert 'data-status="proposed"' in svg
    assert "hr.Employees" in svg
    assert "hr.Departments" in svg
    assert "many_to_one" in svg
    assert ">K<" in svg
    assert "sensitive]" in svg
    assert "D9" not in svg

    # The uploader can re-run discovery; nothing new is created.
    response = client.post(discover_url(wid), headers=bearer(owner))
    assert response.status_code == 200, response.text
    assert response.json() == {"created": 0, "total": 1, "ambiguous": 0}
    assert (
        client.get(relationships_url(wid), headers=bearer(owner)).json()[0]["id"]
        == relationship["id"]
    )


def test_discover_does_not_join_unrelated_bare_id_columns(client: TestClient) -> None:
    owner, _owner_id, wid = register_owner(client)
    upload_xlsx(
        client,
        owner,
        wid,
        "left",
        "left.xlsx",
        {"Left": [["id", "label"], [1, "a"], [2, "b"]]},
    )
    upload_xlsx(
        client,
        owner,
        wid,
        "right",
        "right.xlsx",
        {"Right": [["id", "label"], [1, "x"], [2, "y"]]},
    )
    graph = get_graph(client, owner, wid)
    assert graph["node_count"] == 2
    # Generic ``id`` columns never match by name alone, even with equal values.
    assert graph["relationships"] == []
    assert graph["edge_count"] == 0


# ---------------------------------------------------------------------------
# Approved keys (single and composite)
# ---------------------------------------------------------------------------


def test_approve_composite_and_single_keys_and_revoke(client: TestClient) -> None:
    owner, owner_id, wid = register_owner(client)
    _dataset, version = upload_xlsx(
        client,
        owner,
        wid,
        "orders",
        "orders.xlsx",
        {
            "Orders": [
                ["order_id", "line_no", "invoice_no", "quantity"],
                ["O1", 1, "INV-1", 5],
                ["O1", 2, "INV-2", 5],
                ["O2", 1, "INV-3", 3],
            ],
        },
    )
    table_id = version["tables"][0]["id"]
    graph = get_graph(client, owner, wid)
    assert graph["edge_count"] == 0
    orders = node_by_label(graph, "orders.Orders")
    assert orders["approved_keys"] == []
    assert orders["candidate_keys"] == [["invoice_no"]]

    # Composite key: the ordered tuple (order_id, line_no) is unique.
    response = client.post(
        keys_url(wid),
        json={"table_id": table_id, "columns": ["order_id", "line_no"]},
        headers=bearer(owner),
    )
    assert response.status_code == 201, response.text
    composite = response.json()
    assert composite["table_id"] == table_id
    assert composite["workspace_id"] == wid
    assert composite["columns"] == ["order_id", "line_no"]
    assert composite["approved_by_id"] == owner_id
    assert composite["approved_at"] is not None

    # Same ordered tuple again conflicts.
    response = client.post(
        keys_url(wid),
        json={"table_id": table_id, "columns": ["order_id", "line_no"]},
        headers=bearer(owner),
    )
    assert response.status_code == 409
    assert "already an approved key" in response.json()["detail"]

    # A repeated single column is not unique -> rejected (and not stored).
    response = client.post(
        keys_url(wid),
        json={"table_id": table_id, "columns": ["order_id"]},
        headers=bearer(owner),
    )
    assert response.status_code == 409
    assert "not unique (1 duplicate row(s))" in response.json()["detail"]

    # Unknown column names are a validation error.
    response = client.post(
        keys_url(wid),
        json={"table_id": table_id, "columns": ["order_id", "missing"]},
        headers=bearer(owner),
    )
    assert response.status_code == 422
    assert "Unknown column(s): missing" in response.json()["detail"]

    # Duplicate columns in the request and empty column lists are schema errors.
    response = client.post(
        keys_url(wid),
        json={"table_id": table_id, "columns": ["order_id", "order_id"]},
        headers=bearer(owner),
    )
    assert response.status_code == 422
    response = client.post(
        keys_url(wid), json={"table_id": table_id, "columns": []}, headers=bearer(owner)
    )
    assert response.status_code == 422
    # Unknown tables and extra fields are refused.
    response = client.post(
        keys_url(wid),
        json={"table_id": str(uuid.uuid4()), "columns": ["order_id"]},
        headers=bearer(owner),
    )
    assert response.status_code == 404
    response = client.post(
        keys_url(wid),
        json={"table_id": table_id, "columns": ["invoice_no"], "extra": True},
        headers=bearer(owner),
    )
    assert response.status_code == 422

    # A unique single column can also be approved as a key.
    response = client.post(
        keys_url(wid),
        json={"table_id": table_id, "columns": ["invoice_no"]},
        headers=bearer(owner),
    )
    assert response.status_code == 201, response.text
    single = response.json()

    keys = client.get(keys_url(wid), headers=bearer(owner)).json()
    assert {key["id"] for key in keys} == {composite["id"], single["id"]}

    graph = get_graph(client, owner, wid)
    orders = node_by_label(graph, "orders.Orders")
    assert [key["columns"] for key in orders["approved_keys"]] == [
        ["order_id", "line_no"],
        ["invoice_no"],
    ]
    # invoice_no is now approved, so it leaves the candidate list.
    assert orders["candidate_keys"] == []
    columns = {column["name"]: column for column in orders["columns"]}
    assert columns["order_id"]["is_approved_key"] is True
    assert columns["line_no"]["is_approved_key"] is True
    assert columns["invoice_no"]["is_approved_key"] is True
    assert columns["quantity"]["is_approved_key"] is False
    assert columns["invoice_no"]["is_candidate_key"] is True

    response = client.get(render_url(wid), headers=bearer(owner))
    assert response.status_code == 200
    assert ">PK<" in response.text

    # Revoking a key removes it from the graph.
    response = client.delete(keys_url(wid, composite["id"]), headers=bearer(owner))
    assert response.status_code == 204
    assert client.delete(keys_url(wid, composite["id"]), headers=bearer(owner)).status_code == 404
    keys = client.get(keys_url(wid), headers=bearer(owner)).json()
    assert [key["id"] for key in keys] == [single["id"]]
    orders = node_by_label(get_graph(client, owner, wid), "orders.Orders")
    assert [key["columns"] for key in orders["approved_keys"]] == [["invoice_no"]]
    columns = {column["name"]: column for column in orders["columns"]}
    assert columns["order_id"]["is_approved_key"] is False


# ---------------------------------------------------------------------------
# Ambiguous joins, review decisions and key lifecycle on re-upload
# ---------------------------------------------------------------------------


def test_reviewing_ambiguous_joins_and_planning_approved_paths(client: TestClient) -> None:
    owner, owner_id, wid = register_owner(client)
    register(client, "member@example.com")
    register(client, "viewer@example.com")
    register(client, "outsider@example.com")
    member = client.post(
        f"{API}/auth/login",
        json={"email": "member@example.com", "password": "CorrectHorse9Battery"},
    ).json()
    viewer = client.post(
        f"{API}/auth/login",
        json={"email": "viewer@example.com", "password": "CorrectHorse9Battery"},
    ).json()
    outsider = client.post(
        f"{API}/auth/login",
        json={"email": "outsider@example.com", "password": "CorrectHorse9Battery"},
    ).json()
    add_member(client, owner, wid, "member@example.com", "member")
    add_member(client, owner, wid, "viewer@example.com", "viewer")

    _ds_emp, emp_version = upload_xlsx(
        client,
        owner,
        wid,
        "employees",
        "employees.xlsx",
        {
            "Employees": [
                ["employee_id", "department_id"],
                ["E1", "D1"],
                ["E2", "D1"],
                ["E3", "D2"],
                ["E4", "D3"],
            ]
        },
    )
    _ds_dep, dep_version = upload_xlsx(
        client,
        owner,
        wid,
        "departments",
        "departments.xlsx",
        {
            "Departments": [
                ["department_id", "department_name"],
                ["D1", "Sales"],
                ["D2", "Engineering"],
                ["D3", "Research"],
            ]
        },
    )
    _ds_arc, arc_version = upload_xlsx(
        client,
        owner,
        wid,
        "departments_archive",
        "archive.xlsx",
        {
            "ArchiveDepartments": [
                ["department_id", "archived_on"],
                ["D1", date(2023, 1, 1)],
                ["D2", date(2023, 2, 1)],
                ["D3", date(2023, 3, 1)],
            ]
        },
    )
    emp_table = emp_version["tables"][0]["id"]
    dep_table = dep_version["tables"][0]["id"]
    arc_table = arc_version["tables"][0]["id"]

    graph = get_graph(client, owner, wid)
    assert graph["node_count"] == 3
    assert graph["edge_count"] == 3
    assert graph["proposed_count"] == 3
    assert graph["approved_count"] == 0
    assert graph["ambiguous_count"] == 2

    from_emp = [rel for rel in graph["relationships"] if rel["from_table_id"] == emp_table]
    assert len(from_emp) == 2
    assert all(rel["ambiguous"] for rel in from_emp)
    assert {rel["to_table_id"] for rel in from_emp} == {dep_table, arc_table}
    for rel in from_emp:
        reason = rel["ambiguity_reason"] or ""
        assert "employees.Employees.department_id matches 2 candidate targets" in reason
        assert "departments.Departments.department_id" in reason
        assert "departments_archive.ArchiveDepartments.department_id" in reason
        assert rel["evidence"]["values_masked"] is True
        assert rel["evidence"]["unmatched_examples"] == []
    rel_to_dep = next(rel for rel in from_emp if rel["to_table_id"] == dep_table)
    rel_to_arc = next(rel for rel in from_emp if rel["to_table_id"] == arc_table)
    (dim_rel,) = [
        rel
        for rel in graph["relationships"]
        if {rel["from_table_id"], rel["to_table_id"]} == {dep_table, arc_table}
    ]
    assert dim_rel["ambiguous"] is False

    # Members and viewers can read the graph but cannot review joins or keys.
    for tokens in (member, viewer):
        assert client.get(graph_url(wid), headers=bearer(tokens)).status_code == 200
        assert client.get(render_url(wid), headers=bearer(tokens)).status_code == 200
        assert client.get(relationships_url(wid), headers=bearer(tokens)).status_code == 200
        response = client.post(
            relationships_url(wid, rel_to_dep["id"]),
            json={"decision": "approve", "join_type": "inner"},
            headers=bearer(tokens),
        )
        assert response.status_code == 403
    assert client.post(discover_url(wid), headers=bearer(member)).status_code == 200
    assert client.post(discover_url(wid), headers=bearer(viewer)).status_code == 403
    assert client.get(graph_url(wid), headers=bearer(outsider)).status_code == 404
    assert client.get(render_url(wid), headers=bearer(outsider)).status_code == 404
    assert client.post(discover_url(wid), headers=bearer(outsider)).status_code == 404

    # Approval requires a valid join type and revalidates from the data.
    response = client.post(
        relationships_url(wid, rel_to_dep["id"]),
        json={"decision": "approve", "join_type": "sideways"},
        headers=bearer(owner),
    )
    assert response.status_code == 422
    response = client.post(
        relationships_url(wid, rel_to_dep["id"]),
        json={"decision": "reject", "join_type": "inner"},
        headers=bearer(owner),
    )
    assert response.status_code == 422
    response = client.post(
        relationships_url(wid, rel_to_dep["id"]),
        json={"decision": "approve", "join_type": "inner", "note": "current departments"},
        headers=bearer(owner),
    )
    assert response.status_code == 200, response.text
    approved = response.json()
    assert approved["status"] == "approved"
    assert approved["join_type"] == "inner"
    assert approved["cardinality"] == "many_to_one"
    assert approved["decided_by_id"] == owner_id
    assert approved["decided_at"] is not None
    assert approved["decision_note"] == "current departments"
    assert approved["evidence"]["values_masked"] is True

    # One ambiguous candidate is approved, but ambiguity persists until the
    # competing candidate is rejected.
    graph = get_graph(client, owner, wid)
    assert graph["approved_count"] == 1
    assert graph["proposed_count"] == 2
    assert graph["ambiguous_count"] == 2
    flagged = {rel["id"]: rel for rel in graph["relationships"]}
    assert flagged[rel_to_dep["id"]]["ambiguous"] is True
    assert flagged[rel_to_arc["id"]]["ambiguous"] is True

    response = client.post(
        relationships_url(wid, rel_to_arc["id"]),
        json={"decision": "reject", "note": "archive is a separate history"},
        headers=bearer(owner),
    )
    assert response.status_code == 200, response.text
    rejected = response.json()
    assert rejected["status"] == "rejected"
    assert rejected["join_type"] == "left"
    assert rejected["ambiguous"] is False
    assert rejected["ambiguity_reason"] is None
    assert rejected["decision_note"] == "archive is a separate history"
    assert rejected["decided_by_id"] == owner_id

    graph = get_graph(client, owner, wid)
    assert graph["approved_count"] == 1
    assert graph["proposed_count"] == 1
    assert graph["rejected_count"] == 1
    assert graph["ambiguous_count"] == 0
    flagged = {rel["id"]: rel for rel in graph["relationships"]}
    assert flagged[rel_to_dep["id"]]["ambiguous"] is False
    assert flagged[rel_to_dep["id"]]["ambiguity_reason"] is None

    # Status filter and the rendered graph reflect decisions.
    assert [
        rel["id"]
        for rel in client.get(
            relationships_url(wid) + "?status=rejected", headers=bearer(owner)
        ).json()
    ] == [rel_to_arc["id"]]
    svg = client.get(render_url(wid), headers=bearer(owner)).text
    assert f'data-relationship-id="{rel_to_dep["id"]}" data-status="approved"' in svg
    assert f'data-relationship-id="{rel_to_arc["id"]}" data-status="rejected"' in svg
    assert 'class="edge edge-approved"' in svg
    assert 'class="edge edge-rejected"' in svg

    # Planning uses approved joins only and orients reverse traversals.
    response = client.get(paths_url(wid, emp_table, dep_table), headers=bearer(owner))
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["status"] == "resolved"
    assert plan["reason"] is None
    assert plan["source_table_id"] == emp_table
    assert plan["target_table_id"] == dep_table
    assert len(plan["paths"]) == 1
    (step,) = plan["paths"][0]["steps"]
    assert step["relationship_id"] == rel_to_dep["id"]
    assert step["source_table_id"] == emp_table
    assert step["target_table_id"] == dep_table
    assert step["source_columns"] == ["department_id"]
    assert step["target_columns"] == ["department_id"]
    assert step["traverse"] == "forward"
    assert step["cardinality"] == "many_to_one"
    assert step["declared_cardinality"] == "many_to_one"
    assert step["join_type"] == "inner"

    plan = client.get(paths_url(wid, dep_table, emp_table), headers=bearer(owner)).json()
    assert plan["status"] == "resolved"
    (step,) = plan["paths"][0]["steps"]
    assert step["source_table_id"] == dep_table
    assert step["target_table_id"] == emp_table
    assert step["traverse"] == "reverse"
    assert step["cardinality"] == "one_to_many"
    assert step["declared_cardinality"] == "many_to_one"
    assert step["join_type"] == "inner"

    # The rejected candidate is never used by the planner.
    plan = client.get(paths_url(wid, emp_table, arc_table), headers=bearer(owner)).json()
    assert plan["status"] == "none"
    assert plan["paths"] == []
    assert plan["reason"] is not None

    # Approving the dimension-to-archive join with the default join type keeps
    # "left" and creates a two-step path employees -> departments -> archive.
    response = client.post(
        relationships_url(wid, dim_rel["id"]),
        json={"decision": "approve"},
        headers=bearer(owner),
    )
    assert response.status_code == 200, response.text
    approved_dim = response.json()
    assert approved_dim["status"] == "approved"
    assert approved_dim["join_type"] == "left"
    assert approved_dim["cardinality"] == "one_to_one"

    plan = client.get(paths_url(wid, emp_table, arc_table), headers=bearer(owner)).json()
    assert plan["status"] == "resolved"
    assert len(plan["paths"]) == 1
    steps = plan["paths"][0]["steps"]
    assert [(step["source_table_id"], step["target_table_id"]) for step in steps] == [
        (emp_table, dep_table),
        (dep_table, arc_table),
    ]
    assert [step["relationship_id"] for step in steps] == [rel_to_dep["id"], dim_rel["id"]]
    assert steps[0]["traverse"] == "forward"
    assert steps[1]["declared_cardinality"] == "one_to_one"
    assert {(step["source_columns"][0], step["target_columns"][0]) for step in steps} == {
        ("department_id", "department_id")
    }

    # Revocation: a rejected join can be re-approved (but that re-flags the
    # ambiguity) and a direct approved join wins over a longer route.
    response = client.post(
        relationships_url(wid, rel_to_arc["id"]),
        json={"decision": "approve", "note": "keep archive after all"},
        headers=bearer(owner),
    )
    assert response.status_code == 200, response.text
    reapproved = response.json()
    assert reapproved["status"] == "approved"
    assert reapproved["join_type"] == "left"
    assert reapproved["cardinality"] == "many_to_one"
    assert reapproved["decision_note"] == "keep archive after all"
    assert reapproved["evidence"]["values_masked"] is True
    assert get_graph(client, owner, wid)["ambiguous_count"] == 2

    plan = client.get(paths_url(wid, emp_table, arc_table), headers=bearer(owner)).json()
    assert plan["status"] == "resolved"
    assert len(plan["paths"]) == 1
    assert len(plan["paths"][0]["steps"]) == 1
    assert plan["paths"][0]["steps"][0]["relationship_id"] == rel_to_arc["id"]

    # Reject it again so the schema returns to one approved join per source.
    response = client.post(
        relationships_url(wid, rel_to_arc["id"]),
        json={"decision": "reject"},
        headers=bearer(owner),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert get_graph(client, owner, wid)["ambiguous_count"] == 0
    plan = client.get(paths_url(wid, emp_table, arc_table), headers=bearer(owner)).json()
    assert len(plan["paths"][0]["steps"]) == 2

    # Unknown relationships (including from another workspace) are 404.
    assert (
        client.post(
            relationships_url(wid, str(uuid.uuid4())),
            json={"decision": "approve"},
            headers=bearer(owner),
        ).status_code
        == 404
    )
    assert (
        client.get(paths_url(wid, emp_table, str(uuid.uuid4())), headers=bearer(owner)).status_code
        == 404
    )


def test_parallel_approved_joins_make_planning_ambiguous_and_many_to_many_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    owner, _owner_id, wid = register_owner(client)
    _ds, version = upload_xlsx(
        client,
        owner,
        wid,
        "org",
        "org.xlsx",
        {
            "Employees": [
                ["employee_id", "department_id", "department_code"],
                ["E1", "D1", "C1"],
                ["E2", "D1", "C3"],
                ["E3", "D2", "C2"],
                ["E4", "D3", "C1"],
            ],
            # Generic target names ``id``/``code`` match the table-qualified
            # source columns ``department_id``/``department_code``.
            "Departments": [
                ["id", "code", "department_name"],
                ["D1", "C1", "Sales"],
                ["D2", "C2", "Engineering"],
                ["D3", "C3", "Research"],
            ],
            "Assignments": [
                ["project_code", "employee_id"],
                ["P1", "E1"],
                ["P1", "E2"],
                ["P2", "E1"],
            ],
        },
    )
    tables = {table["name"]: table["id"] for table in version["tables"]}
    emp_table = tables["Employees"]
    dep_table = tables["Departments"]
    assignment_table = tables["Assignments"]

    graph = get_graph(client, owner, wid)
    assert graph["node_count"] == 3
    assert graph["ambiguous_count"] == 0
    rels_by_pair = {
        (rel["from_table_id"], rel["to_columns"][0], rel["from_columns"][0]): rel
        for rel in graph["relationships"]
    }
    assert set(rels_by_pair) == {
        (emp_table, "id", "department_id"),
        (emp_table, "code", "department_code"),
        (assignment_table, "employee_id", "employee_id"),
    }
    id_rel = rels_by_pair[(emp_table, "id", "department_id")]
    code_rel = rels_by_pair[(emp_table, "code", "department_code")]
    assignment_rel = rels_by_pair[(assignment_table, "employee_id", "employee_id")]
    assert id_rel["cardinality"] == "many_to_one"
    assert code_rel["cardinality"] == "many_to_one"
    assert id_rel["evidence"]["name_match"] == "table_qualified_name"
    assert id_rel["evidence"]["name_score"] == 0.85
    assert id_rel["evidence"]["values_masked"] is True
    assert code_rel["evidence"]["values_masked"] is False

    # Approval revalidates from the data and honours the chosen join type.
    for rel, expected_join in ((id_rel, "inner"), (code_rel, "left")):
        payload: dict[str, Any] = {"decision": "approve"}
        if expected_join == "inner":
            payload["join_type"] = "inner"
        response = client.post(
            relationships_url(wid, rel["id"]), json=payload, headers=bearer(owner)
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "approved"
        assert response.json()["join_type"] == expected_join

    plan = client.get(paths_url(wid, emp_table, dep_table), headers=bearer(owner)).json()
    assert plan["status"] == "ambiguous"
    assert "2 approved join paths" in (plan["reason"] or "")
    assert len(plan["paths"]) == 2
    assert {
        (path["steps"][0]["relationship_id"], path["steps"][0]["join_type"])
        for path in plan["paths"]
    } == {(id_rel["id"], "inner"), (code_rel["id"], "left")}
    assert {
        (path["steps"][0]["source_columns"][0], path["steps"][0]["target_columns"][0])
        for path in plan["paths"]
    } == {("department_id", "id"), ("department_code", "code")}
    for path in plan["paths"]:
        assert len(path["steps"]) == 1
        assert path["steps"][0]["cardinality"] == "many_to_one"

    reverse = client.get(paths_url(wid, dep_table, emp_table), headers=bearer(owner)).json()
    assert reverse["status"] == "ambiguous"
    assert len(reverse["paths"]) == 2
    for path in reverse["paths"]:
        step = path["steps"][0]
        assert step["traverse"] == "reverse"
        assert step["cardinality"] == "one_to_many"
        assert step["declared_cardinality"] == "many_to_one"

    # The assignment join is proposed but not approved yet.
    assert (
        client.get(paths_url(wid, assignment_table, emp_table), headers=bearer(owner)).json()[
            "status"
        ]
        == "none"
    )

    # An approved many-to-many edge is never planned.
    row = db_session.scalar(
        select(TableRelationship).where(TableRelationship.id == UUID(assignment_rel["id"]))
    )
    assert row is not None
    row.status = RelationshipStatus.APPROVED
    row.join_type = JoinType.LEFT
    row.cardinality = Cardinality.MANY_TO_MANY
    db_session.commit()
    plan = client.get(paths_url(wid, assignment_table, emp_table), headers=bearer(owner)).json()
    assert plan["status"] == "rejected"
    assert plan["paths"] == []
    assert "many-to-many" in (plan["reason"] or "")

    # Approval revalidation refuses a non-unique target (an unbounded
    # many-to-many join) even if a row claims otherwise.
    seeded = TableRelationship(
        workspace_id=UUID(wid),
        from_table_id=UUID(assignment_table),
        to_table_id=UUID(emp_table),
        from_columns=["employee_id"],
        to_columns=["department_id"],
        fingerprint=columns_fingerprint(["employee_id"], ["department_id"]),
        cardinality=Cardinality.MANY_TO_MANY,
        join_type=JoinType.LEFT,
        status=RelationshipStatus.PROPOSED,
        ambiguous=False,
        score=0.1,
        evidence={},
    )
    db_session.add(seeded)
    db_session.commit()
    response = client.post(
        relationships_url(wid, str(seeded.id)),
        json={"decision": "approve"},
        headers=bearer(owner),
    )
    assert response.status_code == 409
    assert "many-to-many" in response.json()["detail"]
    refreshed = db_session.scalar(
        select(TableRelationship).where(TableRelationship.id == seeded.id)
    )
    assert refreshed is not None
    assert refreshed.status == RelationshipStatus.PROPOSED
    assert refreshed.decided_by_id is None


# ---------------------------------------------------------------------------
# New versions supersede tables, keys and relationships
# ---------------------------------------------------------------------------


def test_new_version_supersedes_relationships_and_keys_and_rediscovery_revalidates(
    client: TestClient, db_session: Session
) -> None:
    owner, _owner_id, wid = register_owner(client)
    dep_ds, dep_v1 = upload_xlsx(
        client,
        owner,
        wid,
        "departments",
        "departments-v1.xlsx",
        {
            "Departments": [
                ["department_id", "department_name"],
                ["D1", "Sales"],
                ["D2", "Engineering"],
                ["D3", "Research"],
            ]
        },
    )
    _emp_ds, emp_v1 = upload_xlsx(
        client,
        owner,
        wid,
        "employees",
        "employees.xlsx",
        {
            "Employees": [
                ["employee_id", "department_id"],
                ["E1", "D1"],
                ["E2", "D1"],
                ["E3", "D2"],
                ["E4", "D3"],
            ]
        },
    )
    dep_v1_table = dep_v1["tables"][0]["id"]
    emp_table = emp_v1["tables"][0]["id"]
    graph = get_graph(client, owner, wid)
    assert graph["edge_count"] == 1
    rel_v1 = graph["relationships"][0]
    assert rel_v1["to_table_id"] == dep_v1_table
    assert rel_v1["to_version"] == 1

    response = client.post(
        relationships_url(wid, rel_v1["id"]),
        json={"decision": "approve", "join_type": "left"},
        headers=bearer(owner),
    )
    assert response.status_code == 200, response.text
    response = client.post(
        keys_url(wid),
        json={"table_id": dep_v1_table, "columns": ["department_id"]},
        headers=bearer(owner),
    )
    assert response.status_code == 201, response.text

    # Upload version 2 with a subset of departments (still overlapping).
    response = client.post(
        f"{API}/workspaces/{wid}/datasets/{dep_ds['id']}/versions",
        files={
            "file": (
                "departments-v2.xlsx",
                xlsx_bytes(
                    {
                        "Departments": [
                            ["department_id", "department_name"],
                            ["D1", "Sales"],
                            ["D2", "Engineering"],
                        ]
                    }
                ),
                XLSX_MIME,
            )
        },
        headers=bearer(owner),
    )
    assert response.status_code == 201, response.text
    dep_v2 = response.json()
    assert dep_v2["version"] == 2
    dep_v2_table = dep_v2["tables"][0]["id"]
    assert dep_v2_table != dep_v1_table

    graph = get_graph(client, owner, wid)
    dep_node = node_by_label(graph, "departments.Departments")
    assert dep_node["version"] == 2
    assert dep_node["table_id"] == dep_v2_table
    assert dep_node["approved_keys"] == []
    assert graph["edge_count"] == 1
    assert graph["approved_count"] == 0
    rel_v2 = next(rel for rel in graph["relationships"] if rel["to_table_id"] == dep_v2_table)
    assert rel_v2["status"] == "proposed"
    assert rel_v2["to_version"] == 2
    assert rel_v2["from_version"] == 1
    assert rel_v2["cardinality"] == "many_to_one"
    assert rel_v2["evidence"]["overlap_fraction"] == 0.6667
    assert rel_v2["evidence"]["unmatched_source_distinct"] == 1
    assert rel_v2["evidence"]["values_masked"] is True
    assert rel_v2["evidence"]["unmatched_examples"] == ["***"]
    assert "D3" not in str(rel_v2)

    # Relationships pointing at superseded tables disappear from the API.
    listed = client.get(relationships_url(wid), headers=bearer(owner)).json()
    assert {rel["id"] for rel in listed} == {rel_v2["id"]}
    assert {rel["to_table_id"] for rel in listed} == {dep_v2_table}
    # ...but the old version's key is no longer active, and reviewing the old
    # relationship is refused with a clear conflict.
    assert client.get(keys_url(wid), headers=bearer(owner)).json() == []
    response = client.post(
        relationships_url(wid, rel_v1["id"]),
        json={"decision": "approve"},
        headers=bearer(owner),
    )
    assert response.status_code == 409
    assert "superseded" in response.json()["detail"]
    response = client.post(
        relationships_url(wid, rel_v2["id"]),
        json={"decision": "approve"},
        headers=bearer(owner),
    )
    assert response.status_code == 200
    assert response.json()["to_version"] == 2

    svg = client.get(render_url(wid), headers=bearer(owner)).text
    assert "v2 · 2 rows" in svg
    assert f'data-relationship-id="{rel_v2["id"]}"' in svg
    assert f'data-relationship-id="{rel_v1["id"]}"' not in svg
    assert (
        client.get(paths_url(wid, emp_table, dep_v1_table), headers=bearer(owner)).status_code
        == 404
    )
    plan = client.get(paths_url(wid, emp_table, dep_v2_table), headers=bearer(owner)).json()
    assert plan["status"] == "resolved"

    # Version 3 shares no keys with employees -> no join is proposed and the
    # previously approved relationship is no longer planned.
    response = client.post(
        f"{API}/workspaces/{wid}/datasets/{dep_ds['id']}/versions",
        files={
            "file": (
                "departments-v3.xlsx",
                xlsx_bytes(
                    {
                        "Departments": [
                            ["department_id", "department_name"],
                            ["D10", "Sales"],
                            ["D11", "Engineering"],
                        ]
                    }
                ),
                XLSX_MIME,
            )
        },
        headers=bearer(owner),
    )
    assert response.status_code == 201, response.text
    dep_v3_table = response.json()["tables"][0]["id"]
    graph = get_graph(client, owner, wid)
    dep_node = node_by_label(graph, "departments.Departments")
    assert dep_node["version"] == 3
    assert dep_node["table_id"] == dep_v3_table
    assert graph["edge_count"] == 0
    assert graph["relationships"] == []
    plan = client.get(paths_url(wid, emp_table, dep_v3_table), headers=bearer(owner)).json()
    assert plan["status"] == "none"
    response = client.post(
        keys_url(wid),
        json={"table_id": dep_v3_table, "columns": ["department_id"]},
        headers=bearer(owner),
    )
    assert response.status_code == 201, response.text
    keys = client.get(keys_url(wid), headers=bearer(owner)).json()
    assert [key["table_id"] for key in keys] == [dep_v3_table]

    # Earlier versions' rows remain in storage tables but are not active.
    db_session.expire_all()
    all_relationships = db_session.scalar(
        select(func.count())
        .select_from(TableRelationship)
        .where(TableRelationship.workspace_id == UUID(wid))
    )
    assert all_relationships == 2
    all_keys = db_session.scalar(
        select(func.count()).select_from(TableKey).where(TableKey.workspace_id == UUID(wid))
    )
    assert all_keys == 2


# ---------------------------------------------------------------------------
# Permissions, workspace isolation and cascade cleanup
# ---------------------------------------------------------------------------


def test_schema_permissions_cross_workspace_isolation_and_cascade(
    client: TestClient, db_session: Session
) -> None:
    owner, _owner_id, wid = register_owner(client, "owner@example.com")
    admin = register(client, "admin@example.com")
    member = register(client, "member@example.com")
    viewer = register(client, "viewer@example.com")
    outsider = register(client, "outsider@example.com")
    add_member(client, owner, wid, "admin@example.com", "admin")
    add_member(client, owner, wid, "member@example.com", "member")
    add_member(client, owner, wid, "viewer@example.com", "viewer")
    admin_id = client.get(f"{API}/auth/me", headers=bearer(admin)).json()["id"]

    ds_sales, version = upload_xlsx(
        client,
        owner,
        wid,
        "sales",
        "sales.xlsx",
        {
            "Sales": [
                ["order_id", "region_id"],
                ["O1", "R1"],
                ["O2", "R1"],
                ["O3", "R2"],
            ],
            "Regions": [
                ["region_id", "region_name"],
                ["R1", "North"],
                ["R2", "South"],
            ],
        },
    )
    tables = {table["name"]: table["id"] for table in version["tables"]}
    sales_table = tables["Sales"]
    regions_table = tables["Regions"]
    rel = get_graph(client, owner, wid)["relationships"][0]
    rel_id = rel["id"]

    # Unauthenticated requests are refused.
    assert client.get(graph_url(wid)).status_code == 401
    assert client.get(render_url(wid)).status_code == 401
    assert client.post(discover_url(wid)).status_code == 401

    # Viewer, member, admin and owner can read the schema.
    for tokens in (owner, admin, member, viewer):
        assert client.get(graph_url(wid), headers=bearer(tokens)).status_code == 200
        assert client.get(render_url(wid), headers=bearer(tokens)).status_code == 200
        assert client.get(relationships_url(wid), headers=bearer(tokens)).status_code == 200
        assert client.get(keys_url(wid), headers=bearer(tokens)).status_code == 200
        assert (
            client.get(
                paths_url(wid, sales_table, regions_table), headers=bearer(tokens)
            ).status_code
            == 200
        )

    # Non-members get 404 everywhere.
    assert client.get(graph_url(wid), headers=bearer(outsider)).status_code == 404
    assert client.get(render_url(wid), headers=bearer(outsider)).status_code == 404
    assert client.get(relationships_url(wid), headers=bearer(outsider)).status_code == 404
    assert client.get(keys_url(wid), headers=bearer(outsider)).status_code == 404
    assert (
        client.get(paths_url(wid, sales_table, regions_table), headers=bearer(outsider)).status_code
        == 404
    )
    assert client.post(discover_url(wid), headers=bearer(outsider)).status_code == 404

    # Members may rediscover, but only owners/admins may approve keys or joins.
    assert client.post(discover_url(wid), headers=bearer(member)).status_code == 200
    assert client.post(discover_url(wid), headers=bearer(viewer)).status_code == 403
    assert client.post(discover_url(wid), headers=bearer(outsider)).status_code == 404
    key_payload = {"table_id": sales_table, "columns": ["order_id"]}
    assert client.post(keys_url(wid), json=key_payload, headers=bearer(member)).status_code == 403
    assert client.post(keys_url(wid), json=key_payload, headers=bearer(viewer)).status_code == 403
    assert client.post(keys_url(wid), json=key_payload, headers=bearer(outsider)).status_code == 404
    review_payload = {"decision": "approve", "join_type": "inner"}
    for tokens in (member, viewer):
        assert (
            client.post(
                relationships_url(wid, rel_id), json=review_payload, headers=bearer(tokens)
            ).status_code
            == 403
        )
    assert (
        client.post(
            relationships_url(wid, rel_id), json=review_payload, headers=bearer(outsider)
        ).status_code
        == 404
    )

    # Admin approves a key and the relationship; the recorded approver is admin.
    response = client.post(keys_url(wid), json=key_payload, headers=bearer(admin))
    assert response.status_code == 201, response.text
    sales_key = response.json()
    assert sales_key["approved_by_id"] == admin_id
    response = client.post(
        relationships_url(wid, rel_id),
        json={"decision": "approve", "join_type": "inner", "note": "by admin"},
        headers=bearer(admin),
    )
    assert response.status_code == 200, response.text
    assert response.json()["decided_by_id"] == admin_id
    assert response.json()["join_type"] == "inner"

    # Members/viewers cannot revoke keys; admins cannot revoke the owner's role
    # but can revoke a key.
    for tokens in (member, viewer):
        assert (
            client.delete(keys_url(wid, sales_key["id"]), headers=bearer(tokens)).status_code == 403
        )
    assert (
        client.delete(keys_url(wid, sales_key["id"]), headers=bearer(outsider)).status_code == 404
    )
    # Any reviewer can reverse an earlier join decision.
    response = client.post(
        relationships_url(wid, rel_id),
        json={"decision": "reject", "note": "revoked by admin"},
        headers=bearer(admin),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["join_type"] == "inner"
    response = client.post(
        relationships_url(wid, rel_id),
        json={"decision": "approve", "join_type": "left"},
        headers=bearer(admin),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["join_type"] == "left"

    # Cross-workspace isolation: another owner cannot touch this workspace's
    # relationships, keys or tables through their own workspace URL.
    other_owner, _other_id, other_wid = register_owner(client, "other@example.com", "Other")
    assert client.get(graph_url(other_wid), headers=bearer(other_owner)).json()["nodes"] == []
    assert (
        client.post(
            relationships_url(other_wid, rel_id),
            json={"decision": "approve"},
            headers=bearer(other_owner),
        ).status_code
        == 404
    )
    assert (
        client.delete(keys_url(other_wid, sales_key["id"]), headers=bearer(other_owner)).status_code
        == 404
    )
    assert (
        client.get(
            paths_url(other_wid, sales_table, regions_table), headers=bearer(other_owner)
        ).status_code
        == 404
    )
    assert (
        client.post(keys_url(other_wid), json=key_payload, headers=bearer(other_owner)).status_code
        == 404
    )
    assert client.get(graph_url(wid), headers=bearer(other_owner)).status_code == 404
    # The other owner's discovery never sees this workspace's tables.
    assert client.post(discover_url(other_wid), headers=bearer(other_owner)).json() == {
        "created": 0,
        "total": 0,
        "ambiguous": 0,
    }

    # A second key on the regions table, then deleting the dataset cascades
    # both keys and relationship rows.
    response = client.post(
        keys_url(wid),
        json={"table_id": regions_table, "columns": ["region_id"]},
        headers=bearer(owner),
    )
    assert response.status_code == 201, response.text
    assert (
        client.delete(
            f"{API}/workspaces/{wid}/datasets/{ds_sales['id']}", headers=bearer(owner)
        ).status_code
        == 204
    )
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(func.count()).select_from(TableKey).where(TableKey.workspace_id == UUID(wid))
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(TableRelationship)
            .where(TableRelationship.workspace_id == UUID(wid))
        )
        == 0
    )
    graph = get_graph(client, owner, wid)
    assert graph["nodes"] == []
    assert graph["relationships"] == []
    assert graph["node_count"] == 0
    assert graph["edge_count"] == 0
    empty_svg = client.get(render_url(wid), headers=bearer(owner))
    assert empty_svg.status_code == 200
    assert "No tables yet" in empty_svg.text
    assert client.get(keys_url(wid), headers=bearer(owner)).json() == []
    # The other member no longer has access after dataset deletion? Membership
    # is untouched; only the data is gone.
    assert client.get(graph_url(wid), headers=bearer(member)).status_code == 200
    assert client.get(graph_url(other_wid), headers=bearer(other_owner)).status_code == 200
    assert (
        client.get(f"{API}/workspaces/{other_wid}", headers=bearer(other_owner)).json()["id"]
        == other_wid
    )
