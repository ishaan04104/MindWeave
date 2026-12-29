"""Deterministic local redaction for model payloads, logs and audit metadata."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)),
    ("card", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    ("phone", re.compile(r"(?<!\w)(?:\+?\d[\s().-]?){8,15}\d(?!\w)")),
    ("secret", re.compile(r"\b(?:sk|rk|ghp|xox[baprs])-[A-Za-z0-9_-]{12,}\b")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    ("ssn", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")),
)


@dataclass(frozen=True, slots=True)
class RedactionResult:
    text: str
    redacted: bool
    entity_counts: dict[str, int]


def redact_text(text: str, *, redact_all: bool = False) -> RedactionResult:
    """Replace common identifiers without changing surrounding sentence structure."""
    if redact_all and text:
        return RedactionResult("[REDACTED]", True, {"sensitive": 1})
    counts: dict[str, int] = {}
    result = text
    for entity, pattern in _PATTERNS:
        result, count = pattern.subn(f"[REDACTED_{entity.upper()}]", result)
        if count:
            counts[entity] = count
    return RedactionResult(result, bool(counts), counts)


def redact_value(value: Any, *, redact_all: bool = False) -> Any:
    """Recursively redact strings in JSON-like payloads."""
    if isinstance(value, str):
        return redact_text(value, redact_all=redact_all).text
    if isinstance(value, list):
        return [redact_value(item, redact_all=redact_all) for item in value]
    if isinstance(value, dict):
        return {str(key): redact_value(item, redact_all=redact_all) for key, item in value.items()}
    return value
