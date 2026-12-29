"""FastAPI application factory.

Run locally with:
    .venv/bin/uvicorn mindweave.backend.main:app --reload --port 8000
(port 5000 is avoided because macOS AirPlay Receiver listens there by default).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from mindweave import __version__
from mindweave.backend.api import api_router
from mindweave.backend.config import Settings, get_settings
from mindweave.services.metrics import metrics_summary, record_request, render_prometheus
from mindweave.services.scheduler import scheduler_loop


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        task: asyncio.Task[None] | None = None
        if app_settings.environment != "test":
            task = asyncio.create_task(scheduler_loop(app_settings, interval_seconds=60))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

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
            # Development often uses localhost, 127.0.0.1, or the Mac's LAN
            # address depending on how the browser was opened. Production
            # continues to use the explicit allowlist above.
            r"^https?://[^/]+$" if app_settings.environment == "development" else None
        ),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def _track_metrics(request: Request, call_next: object) -> Response:
        started = time.perf_counter()
        response: Response = await call_next(request)  # type: ignore[operator]
        duration_ms = (time.perf_counter() - started) * 1000.0
        route = request.scope.get("route")
        path = getattr(route, "path", request.url.path)
        record_request(request.method, path, response.status_code, duration_ms)
        return response

    app.include_router(api_router, prefix=app_settings.api_v1_prefix)

    @app.get("/metrics", tags=["observability"], response_class=Response)
    def prometheus_metrics() -> Response:
        """Prometheus text exposition endpoint (latency p50/p95/p99, cache hits, 429s)."""
        return Response(
            content=render_prometheus(redis_url=app_settings.redis_url),
            media_type="text/plain; version=0.0.4",
        )

    @app.get(f"{app_settings.api_v1_prefix}/metrics/summary", tags=["observability"])
    def metrics_json() -> dict[str, object]:
        return metrics_summary(redis_url=app_settings.redis_url)

    @app.get("/", tags=["root"])
    def root() -> dict[str, str]:
        return {
            "name": app_settings.app_name,
            "version": __version__,
            "docs": "/docs",
            "health": f"{app_settings.api_v1_prefix}/health",
        }

    @app.get("/health", tags=["root"])
    def root_health() -> dict[str, str]:
        """Simple process check for local tooling; detailed health is under /api/v1."""
        return {"status": "ok", "health": f"{app_settings.api_v1_prefix}/health"}

    return app


app = create_app()
