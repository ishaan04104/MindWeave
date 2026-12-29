"""Shared schema bases."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class StrictRequest(BaseModel):
    """Base class for request bodies: unknown fields are rejected with 422."""

    model_config = ConfigDict(extra="forbid")
