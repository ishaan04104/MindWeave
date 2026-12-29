"""add agent_type, sql_enabled, selected_datasets and rrf_k to deployed_agents

Revision ID: ca7b8c9d0e1f
Revises: bf6a7b8c9d0e
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ca7b8c9d0e1f"
down_revision: str | Sequence[str] | None = "bf6a7b8c9d0e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deployed_agents",
        sa.Column("agent_type", sa.String(length=30), server_default="agent", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("sql_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("selected_datasets", sa.JSON(), server_default="[]", nullable=False),
    )
    op.alter_column("deployed_agents", "selected_datasets", server_default=None)
    op.add_column(
        "deployed_agents",
        sa.Column("rrf_k", sa.Integer(), server_default="60", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("deployed_agents", "rrf_k")
    op.drop_column("deployed_agents", "selected_datasets")
    op.drop_column("deployed_agents", "sql_enabled")
    op.drop_column("deployed_agents", "agent_type")
