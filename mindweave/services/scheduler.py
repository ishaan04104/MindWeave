"""Lightweight asyncio scheduler for recurring workflow runs (no APScheduler dep)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from mindweave.backend.config import Settings
from mindweave.backend.database import get_session_factory
from mindweave.backend.models import Workflow

logger = logging.getLogger(__name__)


def run_due_workflows(
    db: Session,
    *,
    settings: Settings,
    workspace_id: UUID | None = None,
) -> list[str]:
    """Execute workflows whose ``next_run_at`` timestamp has passed."""
    from mindweave.backend.workflows.router import execute_workflow_steps

    now = datetime.now(UTC)
    stmt = select(Workflow).where(
        Workflow.schedule_interval_minutes.is_not(None),
        Workflow.next_run_at.is_not(None),
        Workflow.next_run_at <= now,
    )
    if workspace_id is not None:
        stmt = stmt.where(Workflow.workspace_id == workspace_id)
    due = list(db.scalars(stmt))
    executed: list[str] = []
    for wf in due:
        interval = int(wf.schedule_interval_minutes or 60)
        wf.last_scheduled_run_at = now
        wf.next_run_at = now + timedelta(minutes=max(1, interval))
        db.commit()
        try:
            execute_workflow_steps(
                db,
                workflow=wf,
                inputs={},
                user_id=wf.created_by_id,
                settings=settings,
            )
            executed.append(str(wf.id))
        except Exception:
            logger.exception("Scheduled workflow %s failed", wf.id)
    return executed


async def scheduler_loop(settings: Settings, interval_seconds: int = 60) -> None:
    """Background loop checking due workflows every ``interval_seconds``."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            with get_session_factory()() as db:
                ran = run_due_workflows(db, settings=settings)
                if ran:
                    logger.info("Executed %d scheduled workflow(s)", len(ran))
        except Exception:
            logger.exception("Workflow scheduler tick failed")
