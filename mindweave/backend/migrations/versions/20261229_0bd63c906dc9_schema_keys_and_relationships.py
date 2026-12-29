"""schema keys and relationships

Revision ID: 0bd63c906dc9
Revises: 066c6feaab73
Create Date: 2026-12-29 13:45:10.445823
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0bd63c906dc9"
down_revision: str | Sequence[str] | None = "066c6feaab73"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "table_keys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("table_id", sa.Uuid(), nullable=False),
        sa.Column("columns", sa.JSON(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("approved_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "approved_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["approved_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["table_id"], ["dataset_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("table_id", "fingerprint", name="uq_table_keys_table_fingerprint"),
    )
    op.create_index(op.f("ix_table_keys_table_id"), "table_keys", ["table_id"], unique=False)
    op.create_index(
        op.f("ix_table_keys_workspace_id"), "table_keys", ["workspace_id"], unique=False
    )

    op.create_table(
        "table_relationships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("from_table_id", sa.Uuid(), nullable=False),
        sa.Column("to_table_id", sa.Uuid(), nullable=False),
        sa.Column("from_columns", sa.JSON(), nullable=False),
        sa.Column("to_columns", sa.JSON(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "cardinality",
            sa.Enum(
                "one_to_one",
                "many_to_one",
                "one_to_many",
                "many_to_many",
                name="relationship_cardinality_enum",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "join_type",
            sa.Enum(
                "inner",
                "left",
                "right",
                "full",
                name="relationship_join_type_enum",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="left",
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "proposed",
                "approved",
                "rejected",
                name="relationship_status_enum",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="proposed",
            nullable=False,
        ),
        sa.Column("ambiguous", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("ambiguity_reason", sa.Text(), nullable=True),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("decided_by_id", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(length=500), nullable=True),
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
        sa.ForeignKeyConstraint(["decided_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["from_table_id"], ["dataset_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["to_table_id"], ["dataset_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "from_table_id",
            "to_table_id",
            "fingerprint",
            name="uq_table_relationships_pair_columns",
        ),
    )
    op.create_index(
        op.f("ix_table_relationships_from_table_id"),
        "table_relationships",
        ["from_table_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_table_relationships_to_table_id"),
        "table_relationships",
        ["to_table_id"],
        unique=False,
    )
    op.create_index(
        "ix_table_relationships_workspace_status",
        "table_relationships",
        ["workspace_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_table_relationships_workspace_status", table_name="table_relationships")
    op.drop_index(op.f("ix_table_relationships_to_table_id"), table_name="table_relationships")
    op.drop_index(
        op.f("ix_table_relationships_from_table_id"), table_name="table_relationships"
    )
    op.drop_table("table_relationships")
    op.drop_index(op.f("ix_table_keys_workspace_id"), table_name="table_keys")
    op.drop_index(op.f("ix_table_keys_table_id"), table_name="table_keys")
    op.drop_table("table_keys")
