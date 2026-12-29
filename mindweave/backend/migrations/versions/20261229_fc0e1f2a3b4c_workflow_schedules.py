"""workflow scheduling columns

Revision ID: fc0e1f2a3b4c
Revises: eb9d0e1f2a3b
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fc0e1f2a3b4c"
down_revision: str | Sequence[str] | None = "eb9d0e1f2a3b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workflows", sa.Column("schedule_interval_minutes", sa.Integer(), nullable=True)
    )
    op.add_column(
        "workflows", sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "workflows",
        sa.Column("last_scheduled_run_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("workflows", "last_scheduled_run_at")
    op.drop_column("workflows", "next_run_at")
    op.drop_column("workflows", "schedule_interval_minutes")
