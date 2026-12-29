"""Schema graph, keys, relationship review and join-path endpoints (Phase 03)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import TableKey
from mindweave.backend.relationships import service
from mindweave.backend.schemas.relationships import (
    DiscoverResult,
    JoinPathsPublic,
    KeyCreate,
    RelationshipPublic,
    RelationshipReviewRequest,
    SchemaGraphPublic,
    TableKeyPublic,
)
from mindweave.ingestion.relationships import RelationshipStatus
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["relationships"])

CanReadSchema = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]
CanDiscoverSchema = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.DATASETS_WRITE))
]
CanReviewSchema = Annotated[
    WorkspaceAccess, Depends(require_permission(Permission.RELATIONSHIPS_REVIEW))
]


def _conflict(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.get("/schema-graph", response_model=SchemaGraphPublic)
def get_schema_graph(access: CanReadSchema, db: DbSession) -> SchemaGraphPublic:
    """Tables (with columns and keys) plus every relationship touching the active schema."""
    return service.build_schema_graph(db, access.workspace.id)


@router.get(
    "/schema-graph/render",
    responses={200: {"content": {"image/svg+xml": {}}}},
    response_class=Response,
)
def get_schema_graph_render(access: CanReadSchema, db: DbSession) -> Response:
    """Render the schema graph as a standalone SVG document."""
    svg = service.render_schema_svg(db, access.workspace.id)
    return Response(content=svg, media_type="image/svg+xml")


@router.post("/relationships/discover", response_model=DiscoverResult)
def discover_relationships(
    access: CanDiscoverSchema, db: DbSession, settings: AppSettings
) -> DiscoverResult:
    """Rescan active tables for new candidate joins (existing decisions are kept)."""
    return service.discover_relationships(db, access.workspace.id, settings.storage_dir)


@router.get("/relationships", response_model=list[RelationshipPublic])
def list_relationships(
    access: CanReadSchema,
    db: DbSession,
    status_filter: Annotated[RelationshipStatus | None, Query(alias="status")] = None,
) -> list[RelationshipPublic]:
    return service.list_relationships(db, access.workspace.id, status=status_filter)


@router.post("/relationships/{relationship_id}/review", response_model=RelationshipPublic)
def review_relationship(
    relationship_id: UUID,
    payload: RelationshipReviewRequest,
    access: CanReviewSchema,
    db: DbSession,
    settings: AppSettings,
) -> RelationshipPublic:
    """Approve (revalidated from data) or reject a proposed join."""
    try:
        return service.review_relationship(
            db,
            workspace_id=access.workspace.id,
            relationship_id=relationship_id,
            decision=payload.decision,
            join_type=payload.join_type,
            note=payload.note,
            decided_by_id=access.user.id,
            storage_root=settings.storage_dir,
        )
    except service.SchemaNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except service.SchemaConflictError as exc:
        raise _conflict(exc) from exc


@router.get("/join-paths", response_model=JoinPathsPublic)
def get_join_paths(
    source_table_id: UUID,
    target_table_id: UUID,
    access: CanReadSchema,
    db: DbSession,
) -> JoinPathsPublic:
    """Find approved join paths; ambiguous shortest paths are returned for a human choice."""
    try:
        return service.plan_join_paths(db, access.workspace.id, source_table_id, target_table_id)
    except service.SchemaNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/keys", response_model=TableKeyPublic, status_code=status.HTTP_201_CREATED)
def approve_key(
    payload: KeyCreate,
    access: CanReviewSchema,
    db: DbSession,
    settings: AppSettings,
) -> TableKey:
    """Approve a single-column or composite key (ordered column tuple) on a table."""
    try:
        return service.approve_key(
            db,
            workspace_id=access.workspace.id,
            table_id=payload.table_id,
            columns=payload.columns,
            approved_by_id=access.user.id,
            storage_root=settings.storage_dir,
        )
    except service.SchemaNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except service.SchemaValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except service.SchemaConflictError as exc:
        raise _conflict(exc) from exc


@router.get("/keys", response_model=list[TableKeyPublic])
def list_keys(access: CanReadSchema, db: DbSession) -> Sequence[TableKey]:
    return service.list_keys(db, access.workspace.id)


@router.delete("/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_key(key_id: UUID, access: CanReviewSchema, db: DbSession) -> Response:
    try:
        service.revoke_key(db, access.workspace.id, key_id)
    except service.SchemaNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
