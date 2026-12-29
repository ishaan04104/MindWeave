"""Minimal explicit agent state machine.

This is intentionally a small replacement for a resident LangGraph worker on
the 8 GB local profile. State is typed, server-bound fields are filled by the
application, and retries never bypass routing or tool permissions.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID, uuid4

from mindweave.gateway.models import ProviderCapability, RouteDecision, RouteRequest
from mindweave.gateway.router import retry_order, route_request


class AgentStatus(enum.StrEnum):
    ROUTED = "routed"
    FAILED = "failed"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class AgentState:
    request_id: UUID
    workspace_id: UUID
    question: str
    intent: str
    status: AgentStatus
    route: RouteDecision
    retry_count: int
    fallback_count: int
    server_bound_identity: bool = True


def route_state(
    workspace_id: UUID,
    request: RouteRequest,
    capabilities: Iterable[ProviderCapability] | None = None,
) -> AgentState:
    decision = (
        route_request(request)
        if capabilities is None
        else route_request(request, capabilities)
    )
    return AgentState(
        request_id=uuid4(),
        workspace_id=workspace_id,
        question=request.question,
        intent=request.intent,
        status=AgentStatus.ROUTED,
        route=decision,
        retry_count=0,
        fallback_count=0,
    )


def failed_state(state: AgentState, *, retries: int = 0, fallbacks: int = 0) -> AgentState:
    return AgentState(
        request_id=state.request_id,
        workspace_id=state.workspace_id,
        question=state.question,
        intent=state.intent,
        status=AgentStatus.FAILED,
        route=state.route,
        retry_count=retries,
        fallback_count=fallbacks,
    )


def available_route_count(state: AgentState) -> int:
    return len(retry_order(state.route))
