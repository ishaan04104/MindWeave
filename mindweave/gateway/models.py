"""Provider capability and routing models for Phase 07."""

from __future__ import annotations

import enum
from dataclasses import dataclass


class ProviderKind(enum.StrEnum):
    DETERMINISTIC = "deterministic"
    OLLAMA = "ollama"
    GROQ = "groq"
    GOOGLE = "google"
    HUGGINGFACE = "huggingface"


class RouteMode(enum.StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class SensitivityClass(enum.StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    RESTRICTED = "restricted"
    SENSITIVE = "sensitive"


@dataclass(frozen=True, slots=True)
class ProviderCapability:
    """Server-owned provider facts; requests cannot override these fields."""

    kind: ProviderKind
    model: str
    available: bool
    local: bool
    structured_output: bool
    tool_calling: bool
    context_tokens: int
    max_retries: int = 1


@dataclass(frozen=True, slots=True)
class RouteRequest:
    question: str
    intent: str
    mode: RouteMode
    sensitivity: SensitivityClass
    manual_provider: ProviderKind | None = None
    source_count: int = 0
    join_count: int = 0
    expected_context_tokens: int = 0
    local_only: bool = False


@dataclass(frozen=True, slots=True)
class RouteDecision:
    provider: ProviderCapability
    complexity: str
    reason: str
    fallback_providers: tuple[ProviderCapability, ...]
    remote_allowed: bool


DEFAULT_CAPABILITIES = (
    ProviderCapability(
        ProviderKind.DETERMINISTIC,
        "fixed-registry",
        True,
        True,
        True,
        True,
        0,
        0,
    ),
    ProviderCapability(
        ProviderKind.OLLAMA,
        "configured-local-model",
        False,
        True,
        True,
        True,
        8192,
        1,
    ),
    ProviderCapability(
        ProviderKind.GROQ,
        "configured-hosted-model",
        False,
        False,
        True,
        True,
        32768,
        1,
    ),
    ProviderCapability(
        ProviderKind.GOOGLE,
        "configured-gemini-model",
        False,
        False,
        True,
        True,
        32768,
        1,
    ),
    ProviderCapability(
        ProviderKind.HUGGINGFACE,
        "configured-huggingface-model",
        False,
        False,
        True,
        True,
        32768,
        1,
    ),
)
