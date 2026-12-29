"""The ORM models and the Alembic migration history must agree."""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

import mindweave.backend.models  # noqa: F401  (registers models on Base.metadata)
from mindweave.backend.database import Base, get_engine


def test_models_match_migrations() -> None:
    with get_engine().connect() as conn:
        context = MigrationContext.configure(
            conn, opts={"compare_type": True, "compare_server_default": True}
        )
        differences = compare_metadata(context, Base.metadata)
    assert differences == []
