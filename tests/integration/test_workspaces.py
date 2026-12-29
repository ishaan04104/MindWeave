from __future__ import annotations

from typing import Any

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

Tokens = dict[str, Any]


def _team(client: TestClient) -> tuple[dict[str, Any], Tokens, Tokens, Tokens, Tokens]:
    """Owner + admin + member + viewer in one shared workspace."""
    owner = register(client, "owner@example.com", full_name="Owner User")
    admin = register(client, "admin@example.com", full_name="Admin User")
    member = register(client, "member@example.com", full_name="Member User")
    viewer = register(client, "viewer@example.com", full_name="Viewer User")
    workspace = create_workspace(client, owner, "Team")
    add_member(client, owner, workspace["id"], "admin@example.com", "admin")
    add_member(client, owner, workspace["id"], "member@example.com", "member")
    add_member(client, owner, workspace["id"], "viewer@example.com", "viewer")
    return workspace, owner, admin, member, viewer


def _user_id(client: TestClient, tokens: Tokens) -> str:
    response = client.get(f"{API}/auth/me", headers=bearer(tokens))
    assert response.status_code == 200
    user_id: str = response.json()["id"]
    return user_id


def test_register_creates_personal_workspace(client: TestClient) -> None:
    tokens = register(client, "solo@example.com", full_name="Solo Dev")
    workspace = personal_workspace(client, tokens)
    assert workspace["name"] == "Solo Dev's workspace"
    assert workspace["role"] == "owner"

    detail = client.get(f"{API}/workspaces/{workspace['id']}", headers=bearer(tokens))
    assert detail.status_code == 200
    assert detail.json()["id"] == workspace["id"]


def test_create_list_and_update_workspace(client: TestClient) -> None:
    tokens = register(client, "creator@example.com", full_name="Creator")
    personal = personal_workspace(client, tokens)

    created = client.post(
        f"{API}/workspaces", json={"name": "  Analytics Guild  "}, headers=bearer(tokens)
    )
    assert created.status_code == 201
    workspace = created.json()
    assert workspace["name"] == "Analytics Guild"
    assert workspace["role"] == "owner"

    listed = client.get(f"{API}/workspaces", headers=bearer(tokens)).json()
    assert {w["id"] for w in listed} == {workspace["id"], personal["id"]}
    assert {w["role"] for w in listed} == {"owner"}

    renamed = client.patch(
        f"{API}/workspaces/{workspace['id']}",
        json={"name": "Analytics Team"},
        headers=bearer(tokens),
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Analytics Team"

    # Blank names, over-long names and unknown fields are rejected.
    base = f"{API}/workspaces/{workspace['id']}"
    assert client.patch(base, json={"name": "   "}, headers=bearer(tokens)).status_code == 422
    assert client.patch(base, json={"name": "x" * 121}, headers=bearer(tokens)).status_code == 422
    assert (
        client.patch(base, json={"name": "Ok", "plan": "free"}, headers=bearer(tokens)).status_code
        == 422
    )
    assert (
        client.post(f"{API}/workspaces", json={"name": ""}, headers=bearer(tokens)).status_code
        == 422
    )


def test_workspace_endpoints_require_authentication(client: TestClient) -> None:
    assert client.get(f"{API}/workspaces").status_code == 401
    assert client.post(f"{API}/workspaces", json={"name": "Anon"}).status_code == 401
    assert client.get(f"{API}/workspaces/{'0' * 8}-0000-0000-0000-{'0' * 12}").status_code == 401


def test_workspaces_are_invisible_to_non_members(client: TestClient) -> None:
    alice = register(client, "alice@example.com", full_name="Alice")
    bob = register(client, "bob@example.com", full_name="Bob")
    workspace = create_workspace(client, alice, "Alice Secrets")
    dataset = create_dataset(client, alice, workspace["id"], "salaries")
    wid = workspace["id"]

    bob_list = client.get(f"{API}/workspaces", headers=bearer(bob)).json()
    assert wid not in {w["id"] for w in bob_list}

    # Non-members get 404 (existence is not disclosed) on every route.
    checks = [
        client.get(f"{API}/workspaces/{wid}", headers=bearer(bob)),
        client.patch(f"{API}/workspaces/{wid}", json={"name": "Hijacked"}, headers=bearer(bob)),
        client.delete(f"{API}/workspaces/{wid}", headers=bearer(bob)),
        client.get(f"{API}/workspaces/{wid}/members", headers=bearer(bob)),
        client.post(
            f"{API}/workspaces/{wid}/members",
            json={"email": "bob@example.com", "role": "admin"},
            headers=bearer(bob),
        ),
        client.get(f"{API}/workspaces/{wid}/datasets", headers=bearer(bob)),
        client.post(f"{API}/workspaces/{wid}/datasets", json={"name": "x"}, headers=bearer(bob)),
        client.get(f"{API}/workspaces/{wid}/datasets/{dataset['id']}", headers=bearer(bob)),
        client.patch(
            f"{API}/workspaces/{wid}/datasets/{dataset['id']}",
            json={"name": "stolen"},
            headers=bearer(bob),
        ),
        client.delete(f"{API}/workspaces/{wid}/datasets/{dataset['id']}", headers=bearer(bob)),
    ]
    for response in checks:
        assert response.status_code == 404, response.request.url

    # Alice's workspace and dataset are unchanged.
    detail = client.get(f"{API}/workspaces/{wid}", headers=bearer(alice)).json()
    assert detail["name"] == "Alice Secrets"
    assert (
        client.get(
            f"{API}/workspaces/{wid}/datasets/{dataset['id']}", headers=bearer(alice)
        ).json()["name"]
        == "salaries"
    )


def test_add_member_lookup_and_validation(client: TestClient) -> None:
    alice = register(client, "alice@example.com", full_name="Alice")
    register(client, "bob@example.com", full_name="Bob Builder")
    workspace = create_workspace(client, alice, "Shared")
    wid = workspace["id"]

    added = client.post(
        f"{API}/workspaces/{wid}/members",
        json={"email": "BOB@Example.com", "role": "member"},
        headers=bearer(alice),
    )
    assert added.status_code == 201
    body = added.json()
    assert body["email"] == "bob@example.com"
    assert body["full_name"] == "Bob Builder"
    assert body["role"] == "member"
    assert body["joined_at"]

    # Duplicate membership.
    duplicate = client.post(
        f"{API}/workspaces/{wid}/members",
        json={"email": "bob@example.com"},
        headers=bearer(alice),
    )
    assert duplicate.status_code == 409

    # Unknown email.
    missing = client.post(
        f"{API}/workspaces/{wid}/members",
        json={"email": "ghost@example.com"},
        headers=bearer(alice),
    )
    assert missing.status_code == 404

    # The owner role can never be granted through this endpoint.
    owner_role = client.post(
        f"{API}/workspaces/{wid}/members",
        json={"email": "bob@example.com", "role": "owner"},
        headers=bearer(alice),
    )
    assert owner_role.status_code == 422

    # Invalid payloads.
    assert (
        client.post(
            f"{API}/workspaces/{wid}/members", json={"email": "not-an-email"}, headers=bearer(alice)
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/workspaces/{wid}/members",
            json={"email": "bob@example.com", "user_id": "forged"},
            headers=bearer(alice),
        ).status_code
        == 422
    )

    members = client.get(f"{API}/workspaces/{wid}/members", headers=bearer(alice)).json()
    assert {(m["email"], m["role"]) for m in members} == {
        ("alice@example.com", "owner"),
        ("bob@example.com", "member"),
    }


def test_role_permissions_matrix(client: TestClient) -> None:
    workspace, owner, admin, member, viewer = _team(client)
    wid = workspace["id"]

    # Every role can read the workspace and the member list.
    for tokens in (owner, admin, member, viewer):
        assert client.get(f"{API}/workspaces/{wid}", headers=bearer(tokens)).status_code == 200
        assert (
            client.get(f"{API}/workspaces/{wid}/members", headers=bearer(tokens)).status_code == 200
        )

    # Viewer: read only.
    assert (
        client.post(
            f"{API}/workspaces/{wid}/datasets", json={"name": "v"}, headers=bearer(viewer)
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"{API}/workspaces/{wid}", json={"name": "X"}, headers=bearer(viewer)
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{API}/workspaces/{wid}/members",
            json={"email": "nobody@example.com"},
            headers=bearer(viewer),
        ).status_code
        == 403
    )

    # Member: may register datasets; cannot manage workspace/members or delete datasets.
    dataset = create_dataset(client, member, wid, "employees")
    did = dataset["id"]
    assert (
        client.patch(
            f"{API}/workspaces/{wid}", json={"name": "X"}, headers=bearer(member)
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{API}/workspaces/{wid}/members",
            json={"email": "nobody@example.com"},
            headers=bearer(member),
        ).status_code
        == 403
    )
    assert (
        client.delete(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(member)).status_code
        == 403
    )
    # ...and the viewer can read it.
    assert (
        client.get(f"{API}/workspaces/{wid}/datasets/{did}", headers=bearer(viewer)).status_code
        == 200
    )

    # Admin: manages workspace, members and datasets, but cannot delete the workspace.
    assert (
        client.patch(
            f"{API}/workspaces/{wid}", json={"name": "Team Renamed"}, headers=bearer(admin)
        ).status_code
        == 200
    )
    register(client, "newbie@example.com")
    assert (
        client.post(
            f"{API}/workspaces/{wid}/members",
            json={"email": "newbie@example.com", "role": "viewer"},
            headers=bearer(admin),
        ).status_code
        == 201
    )
    assert client.delete(f"{API}/workspaces/{wid}", headers=bearer(admin)).status_code == 403

    # Owner: deletes the workspace; afterwards nobody can access it.
    assert client.delete(f"{API}/workspaces/{wid}", headers=bearer(owner)).status_code == 204
    for tokens in (owner, admin, member, viewer):
        assert client.get(f"{API}/workspaces/{wid}", headers=bearer(tokens)).status_code == 404
    assert client.get(f"{API}/workspaces/{wid}/datasets", headers=bearer(owner)).status_code == 404


def test_owner_role_is_protected(client: TestClient) -> None:
    workspace, owner, admin, _member, _viewer = _team(client)
    wid = workspace["id"]
    owner_id = _user_id(client, owner)
    admin_id = _user_id(client, admin)

    # Nobody can demote or remove the owner.
    for tokens in (owner, admin):
        assert (
            client.patch(
                f"{API}/workspaces/{wid}/members/{owner_id}",
                json={"role": "viewer"},
                headers=bearer(tokens),
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"{API}/workspaces/{wid}/members/{owner_id}", headers=bearer(tokens)
            ).status_code
            == 403
        )

    # Nobody can promote themselves or anyone else to owner.
    assert (
        client.patch(
            f"{API}/workspaces/{wid}/members/{admin_id}",
            json={"role": "owner"},
            headers=bearer(admin),
        ).status_code
        == 422
    )

    # The owner can demote an admin, and that takes effect immediately.
    demoted = client.patch(
        f"{API}/workspaces/{wid}/members/{admin_id}",
        json={"role": "viewer"},
        headers=bearer(owner),
    )
    assert demoted.status_code == 200
    assert demoted.json()["role"] == "viewer"
    assert (
        client.patch(
            f"{API}/workspaces/{wid}", json={"name": "Nope"}, headers=bearer(admin)
        ).status_code
        == 403
    )

    # The owner promotes the member to admin; the new admin can remove the
    # demoted former admin, who loses access to the workspace entirely.
    member_id = _user_id(client, _member)
    promoted = client.patch(
        f"{API}/workspaces/{wid}/members/{member_id}",
        json={"role": "admin"},
        headers=bearer(owner),
    )
    assert promoted.status_code == 200
    removed = client.delete(f"{API}/workspaces/{wid}/members/{admin_id}", headers=bearer(_member))
    assert removed.status_code == 204
    assert client.get(f"{API}/workspaces/{wid}", headers=bearer(admin)).status_code == 404


def test_removing_member_revokes_access_immediately(client: TestClient) -> None:
    workspace, _owner, admin, member, _viewer = _team(client)
    wid = workspace["id"]
    member_id = _user_id(client, member)

    assert client.get(f"{API}/workspaces/{wid}/datasets", headers=bearer(member)).status_code == 200

    removed = client.delete(f"{API}/workspaces/{wid}/members/{member_id}", headers=bearer(admin))
    assert removed.status_code == 204

    # Existing tokens keep working for auth, but workspace access is gone right away.
    assert client.get(f"{API}/auth/me", headers=bearer(member)).status_code == 200
    assert client.get(f"{API}/workspaces/{wid}", headers=bearer(member)).status_code == 404
    assert client.get(f"{API}/workspaces/{wid}/datasets", headers=bearer(member)).status_code == 404
    assert (
        client.post(
            f"{API}/workspaces/{wid}/datasets", json={"name": "nope"}, headers=bearer(member)
        ).status_code
        == 404
    )

    # Removing an already-removed member is a 404.
    assert (
        client.delete(
            f"{API}/workspaces/{wid}/members/{member_id}", headers=bearer(admin)
        ).status_code
        == 404
    )


def test_member_cannot_change_own_role(client: TestClient) -> None:
    workspace, _owner, _admin, _member, viewer = _team(client)
    viewer_id = _user_id(client, viewer)
    response = client.patch(
        f"{API}/workspaces/{workspace['id']}/members/{viewer_id}",
        json={"role": "admin"},
        headers=bearer(viewer),
    )
    assert response.status_code == 403


def test_admin_hierarchy_self_removal_and_audit_events(client: TestClient) -> None:
    workspace, owner, admin, member, viewer = _team(client)
    wid = workspace["id"]
    admin_id = _user_id(client, admin)
    member_id = _user_id(client, member)
    viewer_id = _user_id(client, viewer)

    # Admin cannot demote or remove themselves.
    assert (
        client.patch(
            f"{API}/workspaces/{wid}/members/{admin_id}",
            json={"role": "viewer"},
            headers=bearer(admin),
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"{API}/workspaces/{wid}/members/{admin_id}",
            headers=bearer(admin),
        ).status_code
        == 403
    )

    # Promote member to admin via owner; peer admin cannot demote or remove them.
    assert (
        client.patch(
            f"{API}/workspaces/{wid}/members/{member_id}",
            json={"role": "admin"},
            headers=bearer(owner),
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"{API}/workspaces/{wid}/members/{member_id}",
            json={"role": "viewer"},
            headers=bearer(admin),
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"{API}/workspaces/{wid}/members/{member_id}",
            headers=bearer(admin),
        ).status_code
        == 403
    )

    # Admin CAN modify and remove a lower-privileged member/viewer.
    assert (
        client.patch(
            f"{API}/workspaces/{wid}/members/{viewer_id}",
            json={"role": "member"},
            headers=bearer(admin),
        ).status_code
        == 200
    )
    assert (
        client.delete(
            f"{API}/workspaces/{wid}/members/{viewer_id}",
            headers=bearer(admin),
        ).status_code
        == 204
    )

    # Every membership mutation is recorded in the workspace security audit trail.
    events = client.get(f"{API}/workspaces/{wid}/security/events", headers=bearer(owner))
    assert events.status_code == 200
    event_types = {ev["event_type"] for ev in events.json()}
    assert "workspace.member_role_updated" in event_types
    assert "workspace.member_removed" in event_types
