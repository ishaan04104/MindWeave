"""Pure memory invalidation behavior."""

from __future__ import annotations

from mindweave.backend.models import ResultReferenceStatus


def test_result_status_values_are_explicit() -> None:
    assert ResultReferenceStatus.VALID.value == "valid"
    assert ResultReferenceStatus.INVALIDATED.value == "invalidated"
