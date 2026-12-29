"""Pure Phase 09 redaction and model-boundary tests."""

from __future__ import annotations

import pytest

from mindweave.gateway.models import SensitivityClass
from mindweave.security.policy import ModelBoundaryViolation, prepare_model_payload
from mindweave.security.redaction import redact_text, redact_value


def test_redaction_removes_common_identifiers_and_preserves_shape() -> None:
    result = redact_text("Contact alice@example.com or use bearer sk-test-abcdefghijkl.")
    assert result.redacted
    assert "alice@example.com" not in result.text
    assert "sk-test-abcdefghijkl" not in result.text
    assert result.entity_counts["email"] == 1

    nested = redact_value({"note": "Card 4111 1111 1111 1111", "items": ["x@y.test"]})
    assert "4111 1111 1111 1111" not in str(nested)
    assert "x@y.test" not in str(nested)


def test_sensitive_payload_is_rejected_remotely_and_redacted_locally() -> None:
    with pytest.raises(ModelBoundaryViolation):
        prepare_model_payload(
            {"text": "secret"},
            sensitivity=SensitivityClass.SENSITIVE,
            provider_is_local=False,
        )
    prepared = prepare_model_payload(
        {"text": "alice@example.com"},
        sensitivity=SensitivityClass.SENSITIVE,
        provider_is_local=True,
    )
    assert prepared.redacted
    assert "alice@example.com" not in prepared.payload["text"]
