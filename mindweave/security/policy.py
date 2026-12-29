"""Model-boundary data policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mindweave.gateway.models import SensitivityClass
from mindweave.security.redaction import redact_value


class ModelBoundaryViolation(Exception):
    """A payload cannot cross the selected provider boundary."""


@dataclass(frozen=True, slots=True)
class PreparedModelPayload:
    payload: Any
    redacted: bool
    local_only: bool


def prepare_model_payload(
    payload: Any,
    *,
    sensitivity: SensitivityClass,
    provider_is_local: bool,
    local_only: bool = False,
) -> PreparedModelPayload:
    """Redact uncertain content and block restricted data from remote providers."""
    if local_only and not provider_is_local:
        raise ModelBoundaryViolation("Local-only policy blocks a remote provider")
    if not provider_is_local and sensitivity in {
        SensitivityClass.RESTRICTED,
        SensitivityClass.SENSITIVE,
    }:
        raise ModelBoundaryViolation("Restricted data cannot be sent to a remote provider")
    redact_all = sensitivity is SensitivityClass.SENSITIVE
    safe_payload = redact_value(payload, redact_all=redact_all)
    return PreparedModelPayload(
        payload=safe_payload,
        redacted=redact_all or sensitivity is SensitivityClass.RESTRICTED,
        local_only=local_only,
    )
