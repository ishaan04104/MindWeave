"""FastAPI application factory.

Run locally with:
    .venv/bin/uvicorn mindweave.backend.main:app --reload --port 8000
(port 5000 is avoided because macOS AirPlay Receiver listens there by default).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from mindweave import __version__
from mindweave.backend.api import api_router
from mindweave.backend.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Schema management is owned by Alembic (`make migrate`), not startup.
        yield

    app = FastAPI(
        title=app_settings.app_name,
        version=__version__,
        description="MindWeave API - from a question to a verifiable answer.",
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_origin_regex=(
            r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
            if app_settings.environment == "development"
            else None
        ),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=app_settings.api_v1_prefix)

    @app.get("/", tags=["root"])
    def root() -> dict[str, str]:
        return {
            "name": app_settings.app_name,
            "version": __version__,
            "docs": "/docs",
            "health": f"{app_settings.api_v1_prefix}/health",
        }

    return app


app = create_app()
