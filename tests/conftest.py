"""Shared pytest fixtures.

Integration tests run against a real PostgreSQL database (``mindweave_test``)
that is recreated from the Alembic migrations once per session. Tables are
truncated after every test, so tests are independent and order does not matter.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get(
    "MINDWEAVE_TEST_DATABASE_URL",
    "postgresql+psycopg://mindweave:mindweave@localhost:5432/mindweave_test",
)

# Configure the application for tests BEFORE importing application modules.
os.environ["MINDWEAVE_ENVIRONMENT"] = "test"
os.environ["MINDWEAVE_DATABASE_URL"] = TEST_DATABASE_URL
os.environ["MINDWEAVE_JWT_SECRET"] = "test-secret-for-mindweave-integration-tests-0123456789"

from mindweave.backend.config import get_settings  # noqa: E402
from mindweave.backend.database import get_engine, get_session_factory  # noqa: E402
from mindweave.backend.main import app  # noqa: E402

_TABLES = ("datasets", "auth_sessions", "workspace_members", "workspaces", "users")


@pytest.fixture(scope="session", autouse=True)
def _migrated_database() -> Iterator[None]:
    """Recreate the test schema from the Alembic migrations once per session."""
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_session_factory.cache_clear()

    admin_engine = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    admin_engine.dispose()

    alembic_cfg = Config(str(REPO_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option(
        "script_location", str(REPO_ROOT / "mindweave" / "backend" / "migrations")
    )
    command.upgrade(alembic_cfg, "head")
    yield
    get_engine().dispose()


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    yield
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {', '.join(_TABLES)} RESTART IDENTITY CASCADE"))


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_session() -> Iterator[Session]:
    factory = get_session_factory()
    with factory() as session:
        yield session
