"""Phase 01 exit condition: two workspaces cannot see each other's datasets."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.helpers import (
    API,
    add_member,
    bearer,
    create_dataset,
    create_workspace,
    personal_workspace,
    register,
)


def test_two_workspaces_cannot_see_each_others_datasets(client: TestClient) -> None:
    alice = register(client, "alice@example.com", full_name="Alice")
    bob = register(client, "bob@example.com", full_name="Bob")
    alice_ws = personal_workspace(client, alice)
    bob_ws = personal_workspace(client, bob)
    assert alice_ws["id"] != bob_ws["id"]

    dataset = create_dataset(client, alice, alice_ws["id"], "employees", "HR extract")
    assert dataset["workspace_id"] == alice_ws["id"]
    assert (
        dataset["created_by_id"] == client.get(f"{API}/auth/me", headers=bearer(alice)).json()["id"]
    )
    assert dataset["status"] == "registered"
    assert dataset["version"] == 1

    # Alice sees exactly her dataset; Bob's workspace is empty.
    alice_list = client.get(
        f"{API}/workspaces/{alice_ws['id']}/datasets", headers=bearer(alice)
    ).json()
    assert [d["id"] for d in alice_list] == [dataset["id"]]

    bob_list = client.get(f"{API}/workspaces/{bob_ws['id']}/datasets", headers=bearer(bob))
    assert bob_list.status_code == 200
    assert bob_list.json() == []

    # Bob cannot reach Alice's workspace or dataset through any route.
    assert client.get(f"{API}/workspaces/{alice_ws['id']}", headers=bearer(bob)).status_code == 404
    assert (
        client.get(f"{API}/workspaces/{alice_ws['id']}/datasets", headers=bearer(bob)).status_code
        == 404
    )
    assert (
        client.get(
            f"{API}/workspaces/{alice_ws['id']}/datasets/{dataset['id']}", headers=bearer(bob)
        ).status_code
        == 404
    )

    # Even under his own workspace path, Alice's dataset id does not resolve.
    base = f"{API}/workspaces/{bob_ws['id']}/datasets/{dataset['id']}"
    assert client.get(base, headers=bearer(bob)).status_code == 404
    assert client.patch(base, json={"name": "stolen"}, headers=bearer(bob)).status_code == 404
    assert client.delete(base, headers=bearer(bob)).status_code == 404

    # Bob may reuse the same name in his own workspace; names are scoped per workspace.
    bob_dataset = create_dataset(client, bob, bob_ws["id"], "employees")
    assert bob_dataset["id"] != dataset["id"]
    assert bob_dataset["workspace_id"] == bob_ws["id"]

    # Alice's dataset is untouched.
    still_there = client.get(
        f"{API}/workspaces/{alice_ws['id']}/datasets/{dataset['id']}", headers=bearer(alice)
    )
    assert still_there.status_code == 200
    assert still_there.json()["name"] == "employees"


def test_member_added_to_workspace_sees_its_datasets(client: TestClient) -> None:
    alice = register(client, "alice@example.com", full_name="Alice")
    bob = register(client, "bob@example.com", full_name="Bob")
    workspace = create_workspace(client, alice, "Shared Analytics")
    dataset = create_dataset(client, alice, workspace["id"], "orders")

    # Before being added, Bob sees nothing.
    assert (
        client.get(f"{API}/workspaces/{workspace['id']}/datasets", headers=bearer(bob)).status_code
        == 404
    )
    add_member(client, alice, workspace["id"], "bob@example.com", "viewer")

    seen = client.get(f"{API}/workspaces/{workspace['id']}/datasets", headers=bearer(bob))
    assert seen.status_code == 200
    assert [d["id"] for d in seen.json()] == [dataset["id"]]
    assert (
        client.get(
            f"{API}/workspaces/{workspace['id']}/datasets/{dataset['id']}", headers=bearer(bob)
        ).status_code
        == 200
    )


def test_dataset_lifecycle_and_permissions(client: TestClient) -> None:
    owner = register(client, "owner@example.com", full_name="Owner")
    member = register(client, "member@example.com", full_name="Member")
    viewer = register(client, "viewer@example.com", full_name="Viewer")
    admin = register(client, "admin@example.com", full_name="Admin")
    workspace = create_workspace(client, owner, "Analytics")
    wid = workspace["id"]
    add_member(client, owner, wid, "member@example.com", "member")
    add_member(client, owner, wid, "viewer@example.com", "viewer")
    add_member(client, owner, wid, "admin@example.com", "admin")

    # Member registers a dataset (default status "registered", version 1).
    dataset = create_dataset(client, member, wid, "orders", "Order lines")
    did = dataset["id"]
    assert dataset["status"] == "registered"
    assert dataset["version"] == 1

    # Viewer can read list + detail.
    listed = client.get(f"{API}/workspaces/{wid}/datasets", headers=bearer(viewer))
    assert listed.status_code == 200
    assert [d["id"] for d in listed.json()] == [did]
    assert (
        client.get(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(viewer)).status_code
        == 200
    )

    # Viewer cannot write or delete.
    assert (
        client.post(
            f"{API}/workspaces/{wid}/datasets", json={"name": "x"}, headers=bearer(viewer)
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"{API}/workspaces/{wid}/datasets/{did}",
            json={"name": "renamed"},
            headers=bearer(viewer),
        ).status_code
        == 403
    )
    assert (
        client.delete(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(viewer)).status_code
        == 403
    )

    # Member can edit but cannot delete.
    updated = client.patch(
        f"{API}/workspaces/{wid}/datasets/{did}",
        json={"name": "sales_orders", "description": "Cleaned order lines"},
        headers=bearer(member),
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "sales_orders"
    assert updated.json()["description"] == "Cleaned order lines"
    assert updated.json()["version"] == 1  # metadata edits do not bump data version
    assert (
        client.delete(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(member)).status_code
        == 403
    )

    # Unknown / lifecycle fields cannot be forged through the API.
    assert (
        client.patch(
            f"{API}/workspaces/{wid}/datasets/{did}",
            json={"status": "ready", "version": 9},
            headers=bearer(owner),
        ).status_code
        == 422
    )

    # Someone outside the workspace cannot delete it either.
    outsider = register(client, "outsider@example.com", full_name="Outsider")
    assert (
        client.delete(
            f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(outsider)
        ).status_code
        == 404
    )

    # Admin can delete; afterwards the dataset is gone.
    assert (
        client.delete(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(admin)).status_code
        == 204
    )
    assert (
        client.get(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(owner)).status_code
        == 404
    )
    assert client.get(f"{API}/workspaces/{wid}/datasets", headers=bearer(owner)).json() == []


def test_dataset_name_and_patch_rules(client: TestClient) -> None:
    alice = register(client, "alice@example.com", full_name="Alice")
    workspace = personal_workspace(client, alice)
    wid = workspace["id"]
    base = f"{API}/workspaces/{wid}/datasets"

    created = client.post(
        base,
        json={"name": "  Employees  ", "description": "  Core HR  "},
        headers=bearer(alice),
    )
    assert created.status_code == 201
    dataset = created.json()
    assert dataset["name"] == "Employees"
    assert dataset["description"] == "Core HR"

    # Name uniqueness is case-insensitive within a workspace.
    duplicate = client.post(base, json={"name": "employees"}, headers=bearer(alice))
    assert duplicate.status_code == 409

    # Blank, oversized, wrong-typed and unknown-field payloads are rejected.
    assert client.post(base, json={"name": "   "}, headers=bearer(alice)).status_code == 422
    assert client.post(base, json={"name": "x" * 121}, headers=bearer(alice)).status_code == 422
    assert client.post(base, json={"name": 123}, headers=bearer(alice)).status_code == 422
    assert (
        client.post(base, json={"name": "ok", "status": "ready"}, headers=bearer(alice)).status_code
        == 422
    )

    other = create_dataset(client, alice, wid, "Departments")
    item = f"{base}/{dataset['id']}"

    # PATCH changes only the supplied fields.
    renamed = client.patch(item, json={"name": "Staff"}, headers=bearer(alice))
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Staff"
    assert renamed.json()["description"] == "Core HR"

    # An explicit null description clears it.
    cleared = client.patch(item, json={"description": None}, headers=bearer(alice))
    assert cleared.status_code == 200
    assert cleared.json()["description"] is None

    # Empty patch is a no-op.
    noop = client.patch(item, json={}, headers=bearer(alice))
    assert noop.status_code == 200
    assert noop.json()["name"] == "Staff"

    # A null name or non-editable fields are rejected.
    assert client.patch(item, json={"name": None}, headers=bearer(alice)).status_code == 422
    assert client.patch(item, json={"status": "ready"}, headers=bearer(alice)).status_code == 422

    # Renaming onto another dataset's name conflicts...
    conflict = client.patch(item, json={"name": "departments"}, headers=bearer(alice))
    assert conflict.status_code == 409
    # ...but changing only the casing of its own name is allowed.
    recased = client.patch(item, json={"name": "STAFF"}, headers=bearer(alice))
    assert recased.status_code == 200
    assert recased.json()["name"] == "STAFF"

    # A deleted dataset's name can be reused.
    assert client.delete(f"{base}/{other['id']}", headers=bearer(alice)).status_code == 204
    recreated = create_dataset(client, alice, wid, "Departments")
    assert recreated["id"] != other["id"]
