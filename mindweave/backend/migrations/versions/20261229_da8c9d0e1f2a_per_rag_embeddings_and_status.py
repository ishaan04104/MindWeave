"""per-RAG embedding configuration, index ownership, and per-document status snapshot

Revision ID: da8c9d0e1f2a
Revises: ca7b8c9d0e1f
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "da8c9d0e1f2a"
down_revision: str | Sequence[str] | None = "ca7b8c9d0e1f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("rag_indexes", sa.Column("agent_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_rag_indexes_agent_id"), "rag_indexes", ["agent_id"])
    op.create_foreign_key(
        "fk_rag_indexes_agent_id_deployed_agents",
        "rag_indexes",
        "deployed_agents",
        ["agent_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.add_column(
        "rag_indexes",
        sa.Column("indexed_sources", sa.JSON(), server_default="[]", nullable=False),
    )
    op.alter_column("rag_indexes", "indexed_sources", server_default=None)

    op.add_column(
        "deployed_agents",
        sa.Column(
            "embedding_provider",
            sa.String(length=30),
            server_default="local_tfidf",
            nullable=False,
        ),
    )
    op.add_column(
        "deployed_agents",
        sa.Column(
            "embedding_model",
            sa.String(length=200),
            server_default="tfidf-hash-v1",
            nullable=False,
        ),
    )
    op.add_column(
        "deployed_agents",
        sa.Column(
            "chunking_strategy",
            sa.String(length=30),
            server_default="section",
            nullable=False,
        ),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("chunk_size", sa.Integer(), server_default="1200", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("chunk_overlap", sa.Integer(), server_default="160", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("delimiter", sa.String(length=64), server_default="\n\n", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("section_pattern", sa.String(length=256), nullable=True),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("per_index_k", sa.Integer(), server_default="30", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("semantic_weight", sa.Float(), server_default="0.5", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("lexical_weight", sa.Float(), server_default="0.5", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("rerank_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("deployed_agents", "rerank_enabled")
    op.drop_column("deployed_agents", "lexical_weight")
    op.drop_column("deployed_agents", "semantic_weight")
    op.drop_column("deployed_agents", "per_index_k")
    op.drop_column("deployed_agents", "section_pattern")
    op.drop_column("deployed_agents", "delimiter")
    op.drop_column("deployed_agents", "chunk_overlap")
    op.drop_column("deployed_agents", "chunk_size")
    op.drop_column("deployed_agents", "chunking_strategy")
    op.drop_column("deployed_agents", "embedding_model")
    op.drop_column("deployed_agents", "embedding_provider")
    op.drop_column("rag_indexes", "indexed_sources")
    op.drop_constraint(
        "fk_rag_indexes_agent_id_deployed_agents", "rag_indexes", type_="foreignkey"
    )
    op.drop_index(op.f("ix_rag_indexes_agent_id"), table_name="rag_indexes")
    op.drop_column("rag_indexes", "agent_id")
