"""API schemas for deterministic agent routing."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mindweave.gateway.models import ProviderKind, RouteMode, SensitivityClass


class AgentRouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
    intent: Annotated[str, StringConstraints(min_length=1, max_length=40)] = "auto"
    mode: RouteMode = RouteMode.AUTO
    sensitivity: SensitivityClass = SensitivityClass.RESTRICTED
    provider: ProviderKind | None = None
    source_count: int = Field(default=0, ge=0, le=100)
    join_count: int = Field(default=0, ge=0, le=100)
    expected_context_tokens: int = Field(default=0, ge=0, le=100_000)
    local_only: bool = False


class AgentRouteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    workspace_id: str
    intent: str
    status: str
    provider: ProviderKind
    model: str
    complexity: str
    reason: str
    remote_allowed: bool
    fallback_providers: list[ProviderKind]
    retry_budget: int
    fallback_budget: int
    server_bound_identity: bool


class AgentToolPublic(BaseModel):
    name: str
    version: str
    permission: str
    max_rows: int
    sensitivity_limit: str
    description: str


class AgentExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    arguments: dict[str, object] = Field(default_factory=dict)


class AgentExecuteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    version: str
    rows: int
    value: object
