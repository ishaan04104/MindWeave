"""per-asset evaluation configuration, quality gate thresholds, and agent_id FK

Revision ID: fd1f2a3b4c5d
Revises: fc0e1f2a3b4c
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fd1f2a3b4c5d"
down_revision: str | Sequence[str] | None = "fc0e1f2a3b4c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("evaluation_runs", sa.Column("agent_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_evaluation_runs_agent_id"), "evaluation_runs", ["agent_id"])
    op.create_foreign_key(
        "fk_evaluation_runs_agent_id_deployed_agents",
        "evaluation_runs",
        "deployed_agents",
        ["agent_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.add_column(
        "evaluation_runs",
        sa.Column("passed", sa.Boolean(), server_default=sa.true(), nullable=False),
    )

    op.add_column(
        "deployed_agents",
        sa.Column("eval_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column(
            "eval_evaluators",
            sa.JSON(),
            server_default='["builtin", "ragas", "deepeval"]',
            nullable=False,
        ),
    )
    op.alter_column("deployed_agents", "eval_evaluators", server_default=None)
    op.add_column(
        "deployed_agents",
        sa.Column("eval_min_faithfulness", sa.Float(), server_default="0.5", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("eval_min_relevance", sa.Float(), server_default="0.4", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("eval_min_safety", sa.Float(), server_default="0.8", nullable=False),
    )
    op.add_column(
        "deployed_agents",
        sa.Column("eval_min_overall", sa.Float(), server_default="0.5", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("deployed_agents", "eval_min_overall")
    op.drop_column("deployed_agents", "eval_min_safety")
    op.drop_column("deployed_agents", "eval_min_relevance")
    op.drop_column("deployed_agents", "eval_min_faithfulness")
    op.drop_column("deployed_agents", "eval_evaluators")
    op.drop_column("deployed_agents", "eval_enabled")
    op.drop_column("evaluation_runs", "passed")
    op.drop_constraint(
        "fk_evaluation_runs_agent_id_deployed_agents", "evaluation_runs", type_="foreignkey"
    )
    op.drop_index(op.f("ix_evaluation_runs_agent_id"), table_name="evaluation_runs")
    op.drop_column("evaluation_runs", "agent_id")
