from __future__ import annotations

import pytest

from mindweave.backend.models import WorkspaceRole
from mindweave.security.access import ROLE_PERMISSIONS, Permission, role_has_permission


def test_owner_has_every_permission() -> None:
    for permission in Permission:
        assert role_has_permission(WorkspaceRole.OWNER, permission), permission


def test_viewer_is_read_only() -> None:
    assert role_has_permission(WorkspaceRole.VIEWER, Permission.WORKSPACE_READ)
    assert role_has_permission(WorkspaceRole.VIEWER, Permission.MEMBERS_READ)
    assert role_has_permission(WorkspaceRole.VIEWER, Permission.DATASETS_READ)
    for denied in (
        Permission.WORKSPACE_UPDATE,
        Permission.WORKSPACE_DELETE,
        Permission.MEMBERS_MANAGE,
        Permission.DATASETS_WRITE,
        Permission.DATASETS_DELETE,
        Permission.DATASETS_REVIEW,
        Permission.RELATIONSHIPS_REVIEW,
    ):
        assert not role_has_permission(WorkspaceRole.VIEWER, denied), denied


def test_member_writes_datasets_but_cannot_manage_workspace() -> None:
    assert role_has_permission(WorkspaceRole.MEMBER, Permission.DATASETS_WRITE)
    assert not role_has_permission(WorkspaceRole.MEMBER, Permission.DATASETS_DELETE)
    assert not role_has_permission(WorkspaceRole.MEMBER, Permission.DATASETS_REVIEW)
    assert not role_has_permission(WorkspaceRole.MEMBER, Permission.RELATIONSHIPS_REVIEW)
    assert not role_has_permission(WorkspaceRole.MEMBER, Permission.WORKSPACE_UPDATE)
    assert not role_has_permission(WorkspaceRole.MEMBER, Permission.WORKSPACE_DELETE)
    assert not role_has_permission(WorkspaceRole.MEMBER, Permission.MEMBERS_MANAGE)


def test_admin_manages_members_and_datasets_but_cannot_delete_workspace() -> None:
    assert role_has_permission(WorkspaceRole.ADMIN, Permission.WORKSPACE_UPDATE)
    assert role_has_permission(WorkspaceRole.ADMIN, Permission.MEMBERS_MANAGE)
    assert role_has_permission(WorkspaceRole.ADMIN, Permission.DATASETS_WRITE)
    assert role_has_permission(WorkspaceRole.ADMIN, Permission.DATASETS_DELETE)
    assert role_has_permission(WorkspaceRole.ADMIN, Permission.DATASETS_REVIEW)
    assert role_has_permission(WorkspaceRole.ADMIN, Permission.RELATIONSHIPS_REVIEW)
    assert not role_has_permission(WorkspaceRole.ADMIN, Permission.WORKSPACE_DELETE)


def test_every_permission_is_defined_and_non_empty() -> None:
    assert set(ROLE_PERMISSIONS) == set(Permission)
    for permission, roles in ROLE_PERMISSIONS.items():
        assert roles, f"{permission} has no roles"
        assert WorkspaceRole.OWNER in roles


@pytest.mark.parametrize("role", list(WorkspaceRole))
def test_unknown_permission_is_impossible_by_type(role: WorkspaceRole) -> None:
    # Every role can at least read the workspace.
    assert role_has_permission(role, Permission.WORKSPACE_READ)
