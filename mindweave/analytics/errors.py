"""Error types shared by the analytics plan validator and execution engines.

The API maps them to HTTP responses without leaking internal details:

- ``PlanValidationError`` → ``422`` (the plan is structurally valid but cannot
  be applied to the active schema, or names an operation/type/relationship that
  is not allowed);
- ``PlanLimitError`` → ``422`` (row, memory or time bounds were exceeded);
- ``PlanDataError`` → ``409`` (stored data conflicts with the approved plan,
  e.g. null join keys or a failed cardinality validation);
- ``AnalyticsTargetNotFound`` → ``404`` (dataset/table not in this workspace).
"""

from __future__ import annotations


class PlanError(Exception):
    """Base class for analytics plan failures."""


class PlanValidationError(PlanError):
    """The plan is not applicable to the active schema or uses a forbidden operation."""


class PlanLimitError(PlanError):
    """A row, memory or time bound was exceeded during execution."""


class PlanDataError(PlanError):
    """Stored data violates an execution invariant (null keys, cardinality, drift)."""


class AnalyticsTargetNotFound(PlanError):
    """The referenced dataset does not exist in the caller's workspace."""
