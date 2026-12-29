"""selective cross-session memory_facts table

Revision ID: eb9d0e1f2a3b
Revises: da8c9d0e1f2a
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "eb9d0e1f2a3b"
down_revision: str | Sequence[str] | None = "da8c9d0e1f2a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_facts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "category",
            sa.String(length=30),
            server_default="preference",
            nullable=False,
        ),
        sa.Column("content", sa.String(length=500), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_memory_facts_workspace_id"), "memory_facts", ["workspace_id"])
    op.create_index(op.f("ix_memory_facts_user_id"), "memory_facts", ["user_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_memory_facts_user_id"), table_name="memory_facts")
    op.drop_index(op.f("ix_memory_facts_workspace_id"), table_name="memory_facts")
    op.drop_table("memory_facts")
