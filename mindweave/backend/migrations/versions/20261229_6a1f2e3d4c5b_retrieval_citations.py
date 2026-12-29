"""retrieval citation pointers

Revision ID: 6a1f2e3d4c5b
Revises: 0bd63c906dc9
Create Date: 2026-12-29 15:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6a1f2e3d4c5b"
down_revision: str | Sequence[str] | None = "0bd63c906dc9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "retrieval_citations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("table_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("column_name", sa.String(length=200), nullable=False),
        sa.Column("chunk_start", sa.Integer(), nullable=False),
        sa.Column("chunk_end", sa.Integer(), nullable=False),
        sa.Column("query_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["table_id"], ["dataset_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_retrieval_citations_workspace_id"),
        "retrieval_citations",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_retrieval_citations_table_id"),
        "retrieval_citations",
        ["table_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_retrieval_citations_table_id"), table_name="retrieval_citations")
    op.drop_index(op.f("ix_retrieval_citations_workspace_id"), table_name="retrieval_citations")
    op.drop_table("retrieval_citations")
