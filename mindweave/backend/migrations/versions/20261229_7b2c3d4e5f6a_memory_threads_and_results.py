"""conversation threads and invalidatable result references

Revision ID: 7b2c3d4e5f6a
Revises: 6a1f2e3d4c5b
Create Date: 2026-12-29 16:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7b2c3d4e5f6a"
down_revision: str | Sequence[str] | None = "6a1f2e3d4c5b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversation_threads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_conversation_threads_workspace_id"), "conversation_threads", ["workspace_id"])
    op.create_index(op.f("ix_conversation_threads_owner_user_id"), "conversation_threads", ["owner_user_id"])

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "user",
                "assistant",
                "system",
                "tool",
                name="thread_message_role_enum",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["thread_id"], ["conversation_threads.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_conversation_messages_thread_id"), "conversation_messages", ["thread_id"])

    op.create_table(
        "result_references",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("source_versions", sa.JSON(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "valid",
                "invalidated",
                name="result_reference_status_enum",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
            server_default="valid",
        ),
        sa.Column("invalidation_reason", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["thread_id"], ["conversation_threads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_result_references_workspace_id"), "result_references", ["workspace_id"])
    op.create_index(op.f("ix_result_references_thread_id"), "result_references", ["thread_id"])
    op.create_index(op.f("ix_result_references_created_by_id"), "result_references", ["created_by_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_result_references_created_by_id"), table_name="result_references")
    op.drop_index(op.f("ix_result_references_thread_id"), table_name="result_references")
    op.drop_index(op.f("ix_result_references_workspace_id"), table_name="result_references")
    op.drop_table("result_references")
    op.drop_index(op.f("ix_conversation_messages_thread_id"), table_name="conversation_messages")
    op.drop_table("conversation_messages")
    op.drop_index(op.f("ix_conversation_threads_owner_user_id"), table_name="conversation_threads")
    op.drop_index(op.f("ix_conversation_threads_workspace_id"), table_name="conversation_threads")
    op.drop_table("conversation_threads")
