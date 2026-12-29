"""Deterministic provider selection and bounded fallback policy."""

from __future__ import annotations

from collections.abc import Iterable

from mindweave.gateway.models import (
    DEFAULT_CAPABILITIES,
    ProviderCapability,
    ProviderKind,
    RouteDecision,
    RouteRequest,
    SensitivityClass,
)


class RoutingError(Exception):
    """The requested provider cannot safely serve the request."""


def complexity_for(request: RouteRequest) -> str:
    score = (
        request.source_count
        + request.join_count * 2
        + (2 if request.expected_context_tokens > 4096 else 0)
    )
    if score <= 1:
        return "simple"
    if score <= 5:
        return "multi_step"
    return "long_context"


def _remote_allowed(request: RouteRequest) -> bool:
    return not request.local_only and request.sensitivity in {
        SensitivityClass.PUBLIC,
        SensitivityClass.INTERNAL,
    }


def route_request(
    request: RouteRequest,
    capabilities: Iterable[ProviderCapability] = DEFAULT_CAPABILITIES,
) -> RouteDecision:
    """Choose a provider without sending private text to an unapproved route."""
    available = {capability.kind: capability for capability in capabilities if capability.available}
    remote_allowed = _remote_allowed(request)
    complexity = complexity_for(request)
    if request.intent == "analytics":
        deterministic = available.get(ProviderKind.DETERMINISTIC)
        if deterministic is None:
            raise RoutingError("Deterministic analytics provider is unavailable")
        return RouteDecision(
            deterministic,
            complexity,
            "Typed analytics and SQL plans are deterministic; no model is required.",
            (),
            remote_allowed,
        )

    if request.mode.value == "manual" and request.manual_provider is None:
        raise RoutingError("Manual routing requires a provider")
    preferred = request.manual_provider
    if preferred is not None:
        candidate = available.get(preferred)
        if candidate is None:
            raise RoutingError(f"Requested provider '{preferred.value}' is unavailable")
        if not candidate.local and not remote_allowed:
            raise RoutingError("The selected remote provider is blocked by the data policy")
        if request.expected_context_tokens > candidate.context_tokens:
            raise RoutingError("The selected provider cannot fit the requested context")
    elif request.local_only or not remote_allowed:
        candidate = available.get(ProviderKind.OLLAMA)
        if candidate is None:
            candidate = available.get(ProviderKind.DETERMINISTIC)
        if candidate is None:
            raise RoutingError("No eligible local provider is available")
    elif complexity == "simple":
        candidate = available.get(ProviderKind.OLLAMA) or available.get(ProviderKind.DETERMINISTIC)
    elif complexity == "long_context":
        candidate = available.get(ProviderKind.GOOGLE) or available.get(ProviderKind.GROQ)
    else:
        candidate = available.get(ProviderKind.GROQ) or available.get(ProviderKind.OLLAMA)
    if candidate is None:
        raise RoutingError("No eligible provider is available")
    if request.expected_context_tokens > candidate.context_tokens:
        raise RoutingError("No eligible provider can fit the requested context")
    fallbacks = tuple(
        item
        for item in available.values()
        if item.kind != candidate.kind and (item.local or remote_allowed)
    )
    return RouteDecision(
        candidate,
        complexity,
        f"Selected {candidate.kind.value} for {complexity} {request.intent} work.",
        fallbacks,
        remote_allowed,
    )


def retry_order(decision: RouteDecision) -> tuple[ProviderCapability, ...]:
    """Return the bounded, policy-checked failover order."""
    return (decision.provider, *decision.fallback_providers[:2])
