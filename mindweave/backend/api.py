"""Aggregates all version 1 API routers."""

from __future__ import annotations

from fastapi import APIRouter

from mindweave.backend.agents.deployed_router import router as deployed_agents_router
from mindweave.backend.agents.router import router as agents_router
from mindweave.backend.analytics.router import router as analytics_router
from mindweave.backend.auth.router import router as auth_router
from mindweave.backend.datasets.router import router as datasets_router
from mindweave.backend.demo.router import router as demo_router
from mindweave.backend.evaluations.router import router as evaluations_router
from mindweave.backend.health import router as health_router
from mindweave.backend.memory.router import router as memory_router
from mindweave.backend.ml.router import router as ml_router
from mindweave.backend.providers.router import router as providers_router
from mindweave.backend.relationships.router import router as relationships_router
from mindweave.backend.retrieval.router import router as retrieval_router
from mindweave.backend.runs.router import router as runs_router
from mindweave.backend.security.router import router as security_router
from mindweave.backend.versions.router import router as versions_router
from mindweave.backend.workflows.router import router as workflows_router
from mindweave.backend.workspaces.router import router as workspaces_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(workspaces_router)
api_router.include_router(datasets_router)
api_router.include_router(versions_router)
api_router.include_router(relationships_router)
api_router.include_router(analytics_router)
api_router.include_router(retrieval_router)
api_router.include_router(agents_router)
api_router.include_router(deployed_agents_router)
api_router.include_router(demo_router)
api_router.include_router(evaluations_router)
api_router.include_router(memory_router)
api_router.include_router(security_router)
api_router.include_router(providers_router)
api_router.include_router(workflows_router)
api_router.include_router(runs_router)
api_router.include_router(ml_router)
