"""Workspace-scoped agent route planning endpoint."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from mindweave.agents.orchestrator import route_state
from mindweave.backend.auth.dependencies import DbSession
from mindweave.backend.schemas.agents import AgentRouteRequest, AgentRouteResponse
from mindweave.backend.security.service import record_event
from mindweave.gateway.models import RouteRequest
from mindweave.gateway.router import RoutingError
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}/agents", tags=["agents"])
CanRouteAgents = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]


@router.post("/route", response_model=AgentRouteResponse)
def route_agent(
    workspace_id: UUID,
    request: AgentRouteRequest,
    access: CanRouteAgents,
    db: DbSession,
) -> AgentRouteResponse:
    """Choose an eligible provider without invoking a model or external service."""
    if workspace_id != access.workspace.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    intent = (
        "analytics"
        if request.intent == "auto"
        and any(
            token in request.question.casefold()
            for token in ("average", "count", "sum", "total", "revenue", "salary")
        )
        else request.intent
    )
    try:
        state = route_state(
            workspace_id,
            RouteRequest(
                question=request.question,
                intent=intent,
                mode=request.mode,
                sensitivity=request.sensitivity,
                manual_provider=request.provider,
                source_count=request.source_count,
                join_count=request.join_count,
                expected_context_tokens=request.expected_context_tokens,
                local_only=request.local_only,
            ),
        )
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="agent.route",
            outcome="allowed",
            metadata={
                "intent": state.intent,
                "provider": state.route.provider.kind.value,
                "sensitivity": request.sensitivity.value,
            },
        )
    except RoutingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return AgentRouteResponse(
        request_id=str(state.request_id),
        workspace_id=str(state.workspace_id),
        intent=state.intent,
        status=state.status,
        provider=state.route.provider.kind,
        model=state.route.provider.model,
        complexity=state.route.complexity,
        reason=state.route.reason,
        remote_allowed=state.route.remote_allowed,
        fallback_providers=[item.kind for item in state.route.fallback_providers],
        retry_budget=state.route.provider.max_retries,
        fallback_budget=min(2, len(state.route.fallback_providers)),
        server_bound_identity=state.server_bound_identity,
    )
