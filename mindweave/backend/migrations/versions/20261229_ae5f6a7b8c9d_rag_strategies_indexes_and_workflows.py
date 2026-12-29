"""RAG strategies, persistent vector indexes, workflows and evaluation runs

Revision ID: ae5f6a7b8c9d
Revises: 9d4e5f6a7b8c
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ae5f6a7b8c9d"
down_revision: str | Sequence[str] | None = "9d4e5f6a7b8c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workspace_rag_configs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column(
            "embedding_provider",
            sa.String(length=30),
            server_default="local_tfidf",
            nullable=False,
        ),
        sa.Column(
            "embedding_model",
            sa.String(length=200),
            server_default="tfidf-hash-v1",
            nullable=False,
        ),
        sa.Column(
            "chunking_strategy",
            sa.String(length=30),
            server_default="section",
            nullable=False,
        ),
        sa.Column("chunk_size", sa.Integer(), server_default="1200", nullable=False),
        sa.Column("chunk_overlap", sa.Integer(), server_default="160", nullable=False),
        sa.Column("delimiter", sa.String(length=64), server_default="\n\n", nullable=False),
        sa.Column("section_pattern", sa.String(length=256), nullable=True),
        sa.Column(
            "retrieval_strategy",
            sa.String(length=30),
            server_default="hybrid",
            nullable=False,
        ),
        sa.Column("top_k", sa.Integer(), server_default="5", nullable=False),
        sa.Column("per_index_k", sa.Integer(), server_default="30", nullable=False),
        sa.Column("min_confidence", sa.Float(), server_default="0", nullable=False),
        sa.Column("rrf_k", sa.Integer(), server_default="60", nullable=False),
        sa.Column("semantic_weight", sa.Float(), server_default="0.5", nullable=False),
        sa.Column("lexical_weight", sa.Float(), server_default="0.5", nullable=False),
        sa.Column("rerank_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("local_only", sa.Boolean(), server_default=sa.true(), nullable=False),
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
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_workspace_rag_configs_workspace_id"),
        "workspace_rag_configs",
        ["workspace_id"],
        unique=True,
    )

    op.create_table(
        "rag_indexes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("embedding_provider", sa.String(length=30), nullable=False),
        sa.Column("embedding_model", sa.String(length=200), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), server_default="0", nullable=False),
        sa.Column("chunking_strategy", sa.String(length=30), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False),
        sa.Column("delimiter", sa.String(length=64), nullable=False),
        sa.Column("collection_version", sa.String(length=64), nullable=False),
        sa.Column("chunk_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("dataset_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duration_ms", sa.Float(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rag_indexes_workspace_id"), "rag_indexes", ["workspace_id"])

    op.create_table(
        "rag_chunk_vectors",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("index_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("table_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_id", sa.String(length=300), nullable=False),
        sa.Column("dataset_name", sa.String(length=120), nullable=False),
        sa.Column("table_name", sa.String(length=120), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("column_name", sa.String(length=200), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("chunk_start", sa.Integer(), nullable=False),
        sa.Column("chunk_end", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(length=300), nullable=True),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column("token_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column("embedding_blob", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["index_id"], ["rag_indexes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["table_id"], ["dataset_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rag_chunk_vectors_index_id"), "rag_chunk_vectors", ["index_id"])
    op.create_index(op.f("ix_rag_chunk_vectors_table_id"), "rag_chunk_vectors", ["table_id"])
    op.create_index(
        op.f("ix_rag_chunk_vectors_workspace_id"), "rag_chunk_vectors", ["workspace_id"]
    )
    op.create_index(
        "ix_rag_chunk_vectors_index_table", "rag_chunk_vectors", ["index_id", "table_id"]
    )

    op.create_table(
        "workflows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("steps", sa.JSON(), nullable=False),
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
    op.create_index(op.f("ix_workflows_workspace_id"), "workflows", ["workspace_id"])

    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("input_payload", sa.JSON(), nullable=False),
        sa.Column("step_results", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Float(), server_default="0", nullable=False),
        sa.Column("triggered_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["triggered_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_workflow_runs_workspace_id"), "workflow_runs", ["workspace_id"])
    op.create_index(op.f("ix_workflow_runs_workflow_id"), "workflow_runs", ["workflow_id"])

    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("collection_version", sa.String(length=64), nullable=False),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_evaluation_runs_workspace_id"), "evaluation_runs", ["workspace_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_evaluation_runs_workspace_id"), table_name="evaluation_runs")
    op.drop_table("evaluation_runs")
    op.drop_index(op.f("ix_workflow_runs_workflow_id"), table_name="workflow_runs")
    op.drop_index(op.f("ix_workflow_runs_workspace_id"), table_name="workflow_runs")
    op.drop_table("workflow_runs")
    op.drop_index(op.f("ix_workflows_workspace_id"), table_name="workflows")
    op.drop_table("workflows")
    op.drop_index("ix_rag_chunk_vectors_index_table", table_name="rag_chunk_vectors")
    op.drop_index(op.f("ix_rag_chunk_vectors_workspace_id"), table_name="rag_chunk_vectors")
    op.drop_index(op.f("ix_rag_chunk_vectors_table_id"), table_name="rag_chunk_vectors")
    op.drop_index(op.f("ix_rag_chunk_vectors_index_id"), table_name="rag_chunk_vectors")
    op.drop_table("rag_chunk_vectors")
    op.drop_index(op.f("ix_rag_indexes_workspace_id"), table_name="rag_indexes")
    op.drop_table("rag_indexes")
    op.drop_index(
        op.f("ix_workspace_rag_configs_workspace_id"), table_name="workspace_rag_configs"
    )
    op.drop_table("workspace_rag_configs")
