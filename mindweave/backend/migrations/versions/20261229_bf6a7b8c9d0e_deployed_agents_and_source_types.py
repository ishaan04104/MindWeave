"""deployed agents and extended source types (docx, sqlite, txt)

Revision ID: bf6a7b8c9d0e
Revises: ae5f6a7b8c9d
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "bf6a7b8c9d0e"
down_revision: str | Sequence[str] | None = "ae5f6a7b8c9d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("source_type_enum", "dataset_versions", type_="check")
    op.alter_column(
        "dataset_versions",
        "source_type",
        existing_type=sa.String(length=4),
        type_=sa.String(length=6),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "source_type_enum",
        "dataset_versions",
        "source_type IN ('xlsx', 'csv', 'pdf', 'docx', 'sqlite', 'txt')",
    )

    op.create_table(
        "deployed_agents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("system_prompt", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(length=30), server_default="ollama", nullable=False),
        sa.Column(
            "model", sa.String(length=200), server_default="qwen2.5:1.5b", nullable=False
        ),
        sa.Column("temperature", sa.Float(), server_default="0.2", nullable=False),
        sa.Column("local_only", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("use_rag", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("rag_strategy", sa.String(length=30), server_default="hybrid", nullable=False),
        sa.Column("top_k", sa.Integer(), server_default="5", nullable=False),
        sa.Column("min_confidence", sa.Float(), server_default="0", nullable=False),
        sa.Column("allowed_tools", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="deployed", nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_deployed_agents_workspace_id"), "deployed_agents", ["workspace_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_deployed_agents_workspace_id"), table_name="deployed_agents")
    op.drop_table("deployed_agents")
    op.drop_constraint("source_type_enum", "dataset_versions", type_="check")
    op.alter_column(
        "dataset_versions",
        "source_type",
        existing_type=sa.String(length=6),
        type_=sa.String(length=4),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "source_type_enum",
        "dataset_versions",
        "source_type IN ('xlsx', 'csv', 'pdf')",
    )
