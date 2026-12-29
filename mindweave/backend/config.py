"""Application configuration, loaded from environment variables / `.env`.

All settings use the ``MINDWEAVE_`` prefix (for example ``MINDWEAVE_DATABASE_URL``).
Real environment variables take precedence over values in `.env`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repository root: mindweave/backend/config.py -> parents[2]
REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_JWT_SECRET = "dev-insecure-secret-change-me-0123456789abcdef"
MIN_JWT_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_prefix="MINDWEAVE_",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "MindWeave"
    version: str = "0.8.0"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    database_url: str = "postgresql+psycopg://mindweave:mindweave@localhost:5432/mindweave"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "mindweave"
    access_token_ttl_minutes: int = Field(default=30, ge=1, le=24 * 60)
    refresh_token_ttl_days: int = Field(default=14, ge=1, le=90)
    credential_encryption_key: str | None = None

    # Ingestion / storage (Phase 02).
    # Local filesystem root for original uploads and Parquet partitions.
    storage_dir: Path = REPO_ROOT / "var" / "storage"
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=1024 * 1024 * 512)
    max_workbook_sheets: int = Field(default=50, ge=1, le=500)
    max_rows_per_table: int = Field(default=50_000, ge=1, le=10_000_000)
    max_columns_per_table: int = Field(default=200, ge=1, le=2000)
    max_pdf_pages: int = Field(default=500, ge=1, le=10_000)

    # Analytics (Phase 04). These bounds keep a local 8 GB profile predictable.
    analytics_max_input_rows: int = Field(default=100_000, ge=1_000, le=1_000_000)
    analytics_max_intermediate_rows: int = Field(default=250_000, ge=1_000, le=2_000_000)
    analytics_max_result_rows: int = Field(default=100_000, ge=1_000, le=1_000_000)
    analytics_max_memory_mb: int = Field(default=512, ge=64, le=4096)
    analytics_max_steps: int = Field(default=20, ge=1, le=50)
    analytics_sql_max_bytes: int = Field(default=200_000, ge=10_000, le=2_000_000)
    # Retrieval (Phase 06): bounded local indexing of approved workspace content.
    retrieval_max_chunks: int = Field(default=50_000, ge=100, le=500_000)
    retrieval_max_query_chars: int = Field(default=1_000, ge=20, le=10_000)
    retrieval_chunk_chars: int = Field(default=1_536, ge=128, le=8_192)
    retrieval_chunk_overlap_chars: int = Field(default=192, ge=0, le=2_048)
    retrieval_max_top_k: int = Field(default=20, ge=1, le=100)

    # Streamlit (8501) for the first UI; Vite/React dev server (5173) later.
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:8501",
            "http://127.0.0.1:8501",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    @field_validator("jwt_secret")
    @classmethod
    def _validate_jwt_secret_length(cls, value: str) -> str:
        if len(value) < MIN_JWT_SECRET_LENGTH:
            msg = f"MINDWEAVE_JWT_SECRET must be at least {MIN_JWT_SECRET_LENGTH} characters long"
            raise ValueError(msg)
        return value

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            msg = "MINDWEAVE_DATABASE_URL must use the 'postgresql+psycopg://' scheme"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _forbid_insecure_production_defaults(self) -> Settings:
        if self.environment == "production":
            if self.jwt_secret == DEFAULT_JWT_SECRET:
                msg = "MINDWEAVE_JWT_SECRET must be overridden in production"
                raise ValueError(msg)
            if self.debug:
                msg = "MINDWEAVE_DEBUG must be false in production"
                raise ValueError(msg)
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings (cached)."""
    return Settings()
