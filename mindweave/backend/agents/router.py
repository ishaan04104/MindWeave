"""Workspace-scoped agent route planning, tool contract catalog and execution."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from mindweave.agents.contracts import ToolCall, ToolContractError, ToolRegistry, ToolSpec
from mindweave.agents.orchestrator import route_state
from mindweave.analytics.errors import (
    AnalyticsTargetNotFound,
    PlanDataError,
    PlanLimitError,
    PlanValidationError,
)
from mindweave.analytics.plan import AnalyticsPlan
from mindweave.backend.analytics.service import execute_plan
from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.models import Dataset, ProviderCredential
from mindweave.backend.relationships.service import build_schema_graph, list_relationships
from mindweave.backend.retrieval.service import search as retrieval_search
from mindweave.backend.schemas.agents import (
    AgentExecuteRequest,
    AgentExecuteResponse,
    AgentRouteRequest,
    AgentRouteResponse,
    AgentToolPublic,
)
from mindweave.backend.security.service import record_event
from mindweave.gateway.models import (
    DEFAULT_CAPABILITIES,
    ProviderCapability,
    ProviderKind,
    RouteRequest,
)
from mindweave.gateway.router import RoutingError
from mindweave.security.access import (
    ROLE_PERMISSIONS,
    Permission,
    WorkspaceAccess,
    require_permission,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/agents", tags=["agents"])
CanRouteAgents = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]

_TOOL_DESCRIPTIONS: dict[str, str] = {
    "list_datasets": "List datasets registered in the authorised workspace.",
    "get_schema": "Return active tables, columns, approved keys and relationships.",
    "list_relationships": "List candidate, approved and rejected table relationships.",
    "retrieval_search": "Run lexical, semantic or hybrid RRF search over workspace text.",
    "execute_analytics_plan": "Execute a strict allowlisted Pandas analytics plan.",
}


def _workspace_capabilities(
    db: DbSession,
    workspace_id: UUID,
    user_id: UUID,
) -> list[ProviderCapability]:
    creds = list(
        db.scalars(
            select(ProviderCredential).where(
                ProviderCredential.workspace_id == workspace_id,
                ProviderCredential.user_id == user_id,
            )
        )
    )
    by_provider = {cred.provider: cred for cred in creds}
    capabilities: list[ProviderCapability] = []
    for base in DEFAULT_CAPABILITIES:
        cred = by_provider.get(base.kind.value)
        if base.kind is ProviderKind.DETERMINISTIC:
            capabilities.append(base)
        elif cred is not None:
            has_auth = base.local or bool(cred.encrypted_api_key)
            capabilities.append(
                ProviderCapability(
                    kind=base.kind,
                    model=cred.model,
                    available=cred.enabled and has_auth,
                    local=base.local,
                    structured_output=base.structured_output,
                    tool_calling=base.tool_calling,
                    context_tokens=base.context_tokens,
                    max_retries=base.max_retries,
                )
            )
        else:
            capabilities.append(base)
    return capabilities


def _build_tool_registry(
    db: DbSession,
    access: WorkspaceAccess,
    settings: AppSettings,
) -> tuple[ToolRegistry, list[ToolSpec]]:
    registry = ToolRegistry()
    specs = [
        ToolSpec("list_datasets", "v1", Permission.DATASETS_READ.value, 500, "restricted"),
        ToolSpec("get_schema", "v1", Permission.DATASETS_READ.value, 500, "restricted"),
        ToolSpec("list_relationships", "v1", Permission.DATASETS_READ.value, 500, "restricted"),
        ToolSpec("retrieval_search", "v1", Permission.DATASETS_READ.value, 20, "restricted"),
        ToolSpec(
            "execute_analytics_plan", "v1", Permission.DATASETS_READ.value, 1000, "restricted"
        ),
    ]

    def handle_list_datasets(_args: Mapping[str, Any]) -> list[dict[str, Any]]:
        rows = db.scalars(select(Dataset).where(Dataset.workspace_id == access.workspace.id)).all()
        return [
            {
                "id": str(item.id),
                "name": item.name,
                "status": item.status.value,
                "version": item.version,
            }
            for item in rows
        ]

    def handle_get_schema(_args: Mapping[str, Any]) -> dict[str, Any]:
        return build_schema_graph(db, access.workspace.id).model_dump(mode="json")

    def handle_list_relationships(_args: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [
            item.model_dump(mode="json") for item in list_relationships(db, access.workspace.id)
        ]

    def handle_retrieval_search(args: Mapping[str, Any]) -> list[dict[str, Any]]:
        query = str(args.get("query", "")).strip()
        strategy = str(args.get("strategy", "hybrid"))
        top_k_raw = args.get("top_k")
        top_k = int(top_k_raw) if isinstance(top_k_raw, int) else None
        res = retrieval_search(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            query=query,
            strategy=strategy,
            top_k=top_k,
            storage_root=settings.storage_dir,
            settings=settings,
        )
        return [item.model_dump(mode="json") for item in res.citations]

    def handle_analytics(args: Mapping[str, Any]) -> dict[str, Any]:
        plan_obj = args.get("plan", args)
        plan = AnalyticsPlan.model_validate(plan_obj)
        result = execute_plan(
            db,
            workspace_id=access.workspace.id,
            plan=plan,
            storage_root=settings.storage_dir,
            settings=settings,
        )
        return result.model_dump(mode="json")

    handlers = [
        handle_list_datasets,
        handle_get_schema,
        handle_list_relationships,
        handle_retrieval_search,
        handle_analytics,
    ]
    for spec, handler in zip(specs, handlers, strict=True):
        registry.register(spec, handler)
    return registry, specs


@router.post("/route", response_model=AgentRouteResponse)
def route_agent(
    workspace_id: UUID,
    request: AgentRouteRequest,
    access: CanRouteAgents,
    db: DbSession,
) -> AgentRouteResponse:
    """Choose a policy-eligible provider using configured workspace capabilities."""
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
    capabilities = _workspace_capabilities(db, access.workspace.id, access.user.id)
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
            capabilities=capabilities,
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


@router.get("/tools", response_model=list[AgentToolPublic])
def list_tools(
    access: CanRouteAgents,
    db: DbSession,
    settings: AppSettings,
) -> list[AgentToolPublic]:
    """Expose the typed, permission-checked MCP-style tool contracts."""
    _registry, specs = _build_tool_registry(db, access, settings)
    return [
        AgentToolPublic(
            name=spec.name,
            version=spec.version,
            permission=spec.permission,
            max_rows=spec.max_rows,
            sensitivity_limit=spec.sensitivity_limit,
            description=_TOOL_DESCRIPTIONS.get(spec.name, ""),
        )
        for spec in specs
    ]


@router.post("/execute", response_model=AgentExecuteResponse)
def execute_tool(
    request: AgentExecuteRequest,
    access: CanRouteAgents,
    db: DbSession,
    settings: AppSettings,
) -> AgentExecuteResponse:
    """Execute a registered tool contract with re-checked workspace permissions."""
    registry, _specs = _build_tool_registry(db, access, settings)
    permitted = frozenset(
        perm.value for perm, roles in ROLE_PERMISSIONS.items() if access.role in roles
    )
    try:
        result = registry.execute(
            ToolCall(
                name=request.tool,
                arguments=request.arguments,
                workspace_id=access.workspace.id,
            ),
            authorised_workspace_id=access.workspace.id,
            permitted_permissions=permitted,
        )
    except ToolContractError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except AnalyticsTargetNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PlanDataError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PlanLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except (PlanValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="agent.tool_executed",
        outcome="allowed",
        metadata={"tool": result.tool, "rows": result.rows},
    )
    return AgentExecuteResponse(
        tool=result.tool,
        version=result.version,
        rows=result.rows,
        value=result.value,
    )
