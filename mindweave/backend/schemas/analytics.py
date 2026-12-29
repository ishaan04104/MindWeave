"""API schemas for the Phase 04 Pandas analytics engine."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mindweave.analytics.plan import AnalyticsPlan


class AnalyticsExecuteRequest(BaseModel):
    """Strict request wrapper so the endpoint has room for execution options later."""

    model_config = ConfigDict(extra="forbid")

    plan: AnalyticsPlan


class AnalyticsResult(BaseModel):
    """Immutable, sanitised result of one validated plan execution."""

    model_config = ConfigDict(extra="forbid")

    result_id: UUID
    engine: str
    dataset: str
    source: str
    source_version: int
    relationship_ids: list[UUID]
    columns: list[dict[str, str]]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool = False
    join_stats: list[dict[str, Any]] = Field(default_factory=list)
    chart: dict[str, Any] | None = None
    started_at: datetime
    duration_ms: float = Field(ge=0)


class AnalyticsParity(BaseModel):
    """Proof metadata for a SQL result reconciled with the Pandas engine."""

    model_config = ConfigDict(extra="forbid")

    checked: bool
    matches: bool
    pandas_result_id: UUID
    compared_rows: int = Field(ge=0)
    compared_columns: int = Field(ge=0)


class SQLAnalyticsResult(AnalyticsResult):
    """SQL result plus the generated read-only query and parity proof."""

    sql: str
    parity: AnalyticsParity
