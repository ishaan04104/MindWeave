"""Typed tool contracts and permission-bound execution for agents."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID


class ToolContractError(Exception):
    """A tool call failed validation or the tool is not registered."""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    version: str
    permission: str
    max_rows: int
    sensitivity_limit: str


@dataclass(frozen=True, slots=True)
class ToolCall:
    name: str
    arguments: Mapping[str, Any]
    workspace_id: UUID


@dataclass(frozen=True, slots=True)
class ToolResult:
    tool: str
    value: Any
    rows: int
    version: str


class ToolRegistry:
    """Registry that rechecks workspace binding at the tool boundary."""

    def __init__(self) -> None:
        self._tools: dict[str, tuple[ToolSpec, Callable[[Mapping[str, Any]], Any]]] = {}

    def register(self, spec: ToolSpec, handler: Callable[[Mapping[str, Any]], Any]) -> None:
        if spec.name in self._tools:
            raise ToolContractError(f"Tool '{spec.name}' is already registered")
        self._tools[spec.name] = (spec, handler)

    def execute(
        self,
        call: ToolCall,
        *,
        authorised_workspace_id: UUID,
        permitted_permissions: frozenset[str],
    ) -> ToolResult:
        if call.workspace_id != authorised_workspace_id:
            raise ToolContractError("Tool workspace does not match the authorised workspace")
        registered = self._tools.get(call.name)
        if registered is None:
            raise ToolContractError(f"Tool '{call.name}' is not registered")
        spec, handler = registered
        if spec.permission not in permitted_permissions:
            raise ToolContractError(f"Permission '{spec.permission}' is required for '{spec.name}'")
        value = handler(call.arguments)
        rows = len(value) if isinstance(value, list) else 0
        if rows > spec.max_rows:
            raise ToolContractError(f"Tool '{spec.name}' exceeded its row limit")
        return ToolResult(tool=spec.name, value=value, rows=rows, version=spec.version)
