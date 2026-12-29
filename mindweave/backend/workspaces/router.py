"""Workspace and membership endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from mindweave.backend.auth.dependencies import AppSettings, CurrentAuth, DbSession
from mindweave.backend.auth.router import normalize_email
from mindweave.backend.models import Dataset, User, Workspace, WorkspaceMember, WorkspaceRole
from mindweave.backend.schemas.workspaces import (
    MemberAdd,
    MemberPublic,
    MemberUpdate,
    WorkspaceCreate,
    WorkspacePublic,
    WorkspaceUpdate,
)
from mindweave.backend.security.service import record_event
from mindweave.ingestion.storage import remove_dataset_storage
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

CanReadWorkspace = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.WORKSPACE_READ))
]
CanUpdateWorkspace = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.WORKSPACE_UPDATE))
]
CanDeleteWorkspace = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.WORKSPACE_DELETE))
]
CanReadMembers = Annotated[WorkspaceAccess, Depends(require_permission(Permission.MEMBERS_READ))]
CanManageMembers = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.MEMBERS_MANAGE))
]


def _workspace_public(workspace: Workspace, role: WorkspaceRole) -> WorkspacePublic:
    return WorkspacePublic(
        id=workspace.id,
        name=workspace.name,
        role=role,
        created_by_id=workspace.created_by_id,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


def _member_public(member: WorkspaceMember, user: User) -> MemberPublic:
    return MemberPublic(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=member.role,
        joined_at=member.created_at,
    )


def _get_member_or_404(db: Session, workspace_id: UUID, user_id: UUID) -> WorkspaceMember:
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    return member


@router.post("", response_model=WorkspacePublic, status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, auth: CurrentAuth, db: DbSession) -> WorkspacePublic:
    workspace = Workspace(name=payload.name, created_by_id=auth.user.id)
    db.add(workspace)
    db.flush()
    db.add(
        WorkspaceMember(workspace_id=workspace.id, user_id=auth.user.id, role=WorkspaceRole.OWNER)
    )
    db.commit()
    db.refresh(workspace)
    return _workspace_public(workspace, WorkspaceRole.OWNER)


@router.get("", response_model=list[WorkspacePublic])
def list_workspaces(auth: CurrentAuth, db: DbSession) -> list[WorkspacePublic]:
    rows = db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == auth.user.id)
        .order_by(Workspace.created_at, Workspace.name)
    ).all()
    return [_workspace_public(workspace, role) for workspace, role in rows]


@router.get("/{workspace_id}", response_model=WorkspacePublic)
def get_workspace(access: CanReadWorkspace) -> WorkspacePublic:
    return _workspace_public(access.workspace, access.role)


@router.patch("/{workspace_id}", response_model=WorkspacePublic)
def update_workspace(
    payload: WorkspaceUpdate, access: CanUpdateWorkspace, db: DbSession
) -> WorkspacePublic:
    old_name = access.workspace.name
    access.workspace.name = payload.name
    db.commit()
    db.refresh(access.workspace)
    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="workspace.updated",
        outcome="allowed",
        metadata={"old_name": old_name, "new_name": payload.name},
    )
    return _workspace_public(access.workspace, access.role)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(access: CanDeleteWorkspace, db: DbSession, settings: AppSettings) -> Response:
    workspace_id = access.workspace.id
    dataset_ids = list(db.scalars(select(Dataset.id).where(Dataset.workspace_id == workspace_id)))
    db.delete(access.workspace)
    db.commit()
    for dataset_id in dataset_ids:
        remove_dataset_storage(settings.storage_dir, workspace_id, dataset_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_id}/members", response_model=list[MemberPublic])
def list_members(access: CanReadMembers, db: DbSession) -> list[MemberPublic]:
    rows = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == access.workspace.id)
        .order_by(WorkspaceMember.created_at, User.email)
    ).all()
    return [_member_public(member, user) for member, user in rows]


@router.post(
    "/{workspace_id}/members", response_model=MemberPublic, status_code=status.HTTP_201_CREATED
)
def add_member(payload: MemberAdd, access: CanManageMembers, db: DbSession) -> MemberPublic:
    email = normalize_email(str(payload.email))
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No registered user with that email",
        )
    existing = db.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == access.workspace.id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this workspace",
        )
    member = WorkspaceMember(
        workspace_id=access.workspace.id,
        user_id=user.id,
        role=WorkspaceRole(payload.role),
    )
    db.add(member)
    db.commit()
    db.refresh(member)
    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="workspace.member_added",
        outcome="allowed",
        metadata={"target_user_id": str(user.id), "target_email": user.email, "role": payload.role},
    )
    return _member_public(member, user)


@router.patch("/{workspace_id}/members/{user_id}", response_model=MemberPublic)
def update_member(
    user_id: UUID, payload: MemberUpdate, access: CanManageMembers, db: DbSession
) -> MemberPublic:
    member = _get_member_or_404(db, access.workspace.id, user_id)
    if member.role == WorkspaceRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The workspace owner's role cannot be changed",
        )
    if user_id == access.user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot change your own role",
        )
    if member.role == WorkspaceRole.ADMIN and access.role != WorkspaceRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the workspace owner can change an admin's role",
        )
    old_role = member.role.value
    member.role = WorkspaceRole(payload.role)
    db.commit()
    db.refresh(member)
    user = db.get(User, user_id)
    if user is None:  # Guaranteed by the foreign key; defensive only.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="workspace.member_role_updated",
        outcome="allowed",
        metadata={
            "target_user_id": str(user.id),
            "target_email": user.email,
            "old_role": old_role,
            "new_role": payload.role,
        },
    )
    return _member_public(member, user)


@router.delete("/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: UUID, access: CanManageMembers, db: DbSession) -> Response:
    member = _get_member_or_404(db, access.workspace.id, user_id)
    if member.role == WorkspaceRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The workspace owner cannot be removed",
        )
    if user_id == access.user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot remove yourself from the workspace",
        )
    if member.role == WorkspaceRole.ADMIN and access.role != WorkspaceRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the workspace owner can remove an admin",
        )
    target_role = member.role.value
    db.delete(member)
    db.commit()
    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="workspace.member_removed",
        outcome="allowed",
        metadata={"target_user_id": str(user_id), "role": target_role},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
