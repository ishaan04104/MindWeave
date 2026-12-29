"""Workspace access control: membership checks and role-based permissions.

Every workspace-scoped endpoint resolves access through :func:`require_permission`.
The check runs in application code on each request, independent of any earlier
step in the request, so revoking a membership takes effect immediately.

Non-members receive ``404 Workspace not found`` rather than ``403`` so the API
does not reveal whether a workspace exists. Members lacking the required role
receive ``403``.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select

from mindweave.backend.auth.dependencies import CurrentAuth, DbSession
from mindweave.backend.models import User, Workspace, WorkspaceMember, WorkspaceRole


class Permission(enum.StrEnum):
    WORKSPACE_READ = "workspace:read"
    WORKSPACE_UPDATE = "workspace:update"
    WORKSPACE_DELETE = "workspace:delete"
    MEMBERS_READ = "members:read"
    MEMBERS_MANAGE = "members:manage"
    DATASETS_READ = "datasets:read"
    DATASETS_WRITE = "datasets:write"
    DATASETS_DELETE = "datasets:delete"
    DATASETS_REVIEW = "datasets:review"
    RELATIONSHIPS_REVIEW = "relationships:review"
    SECURITY_AUDIT_READ = "security:audit_read"


_ALL_ROLES = frozenset(WorkspaceRole)

ROLE_PERMISSIONS: dict[Permission, frozenset[WorkspaceRole]] = {
    Permission.WORKSPACE_READ: _ALL_ROLES,
    Permission.WORKSPACE_UPDATE: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.WORKSPACE_DELETE: frozenset({WorkspaceRole.OWNER}),
    Permission.MEMBERS_READ: _ALL_ROLES,
    Permission.MEMBERS_MANAGE: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.DATASETS_READ: _ALL_ROLES,
    Permission.DATASETS_WRITE: frozenset(
        {WorkspaceRole.OWNER, WorkspaceRole.ADMIN, WorkspaceRole.MEMBER}
    ),
    Permission.DATASETS_DELETE: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.DATASETS_REVIEW: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.RELATIONSHIPS_REVIEW: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.SECURITY_AUDIT_READ: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
}


def role_has_permission(role: WorkspaceRole, permission: Permission) -> bool:
    return role in ROLE_PERMISSIONS[permission]


@dataclass(frozen=True, slots=True)
class WorkspaceAccess:
    """Resolved workspace access for the authenticated user."""

    user: User
    workspace: Workspace
    membership: WorkspaceMember
    role: WorkspaceRole

    def has(self, permission: Permission) -> bool:
        return role_has_permission(self.role, permission)


def require_permission(permission: Permission) -> Callable[..., WorkspaceAccess]:
    """Return a FastAPI dependency that enforces ``permission`` on ``workspace_id``."""

    def dependency(workspace_id: UUID, auth: CurrentAuth, db: DbSession) -> WorkspaceAccess:
        membership = db.scalar(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == auth.user.id,
            )
        )
        if membership is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
        if not role_has_permission(membership.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action",
            )
        workspace = db.get(Workspace, workspace_id)
        if workspace is None:  # Guaranteed by the foreign key; defensive only.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
        return WorkspaceAccess(
            user=auth.user,
            workspace=workspace,
            membership=membership,
            role=membership.role,
        )

    return dependency
