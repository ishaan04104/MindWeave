"""Pure Phase 07 routing and tool-contract tests."""

from __future__ import annotations

from uuid import uuid4

import pytest

from mindweave.agents.contracts import ToolCall, ToolContractError, ToolRegistry, ToolSpec
from mindweave.gateway.models import (
    ProviderCapability,
    ProviderKind,
    RouteMode,
    RouteRequest,
    SensitivityClass,
)
from mindweave.gateway.router import RoutingError, route_request


def test_restricted_auto_route_never_uses_remote_provider() -> None:
    decision = route_request(
        RouteRequest(
            question="Explain the incident",
            intent="retrieval",
            mode=RouteMode.AUTO,
            sensitivity=SensitivityClass.RESTRICTED,
        ),
        [
            ProviderCapability(ProviderKind.OLLAMA, "local", True, True, True, True, 8192),
            ProviderCapability(ProviderKind.GROQ, "remote", True, False, True, True, 32768),
        ],
    )
    assert decision.provider.kind is ProviderKind.OLLAMA
    assert not decision.remote_allowed


def test_manual_remote_provider_is_blocked_for_sensitive_data() -> None:
    with pytest.raises(RoutingError):
        route_request(
            RouteRequest(
                question="Explain",
                intent="retrieval",
                mode=RouteMode.MANUAL,
                sensitivity=SensitivityClass.SENSITIVE,
                manual_provider=ProviderKind.GROQ,
            ),
            [ProviderCapability(ProviderKind.GROQ, "remote", True, False, True, True, 32768)],
        )


def test_tool_registry_rechecks_workspace_permission_and_row_bound() -> None:
    registry = ToolRegistry()
    workspace = uuid4()
    registry.register(
        ToolSpec("list_datasets", "v1", "datasets:read", 2, "restricted"),
        lambda _arguments: [{"id": 1}],
    )
    result = registry.execute(
        ToolCall("list_datasets", {}, workspace),
        authorised_workspace_id=workspace,
        permitted_permissions=frozenset({"datasets:read"}),
    )
    assert result.rows == 1
    with pytest.raises(ToolContractError):
        registry.execute(
            ToolCall("list_datasets", {}, uuid4()),
            authorised_workspace_id=workspace,
            permitted_permissions=frozenset({"datasets:read"}),
        )
