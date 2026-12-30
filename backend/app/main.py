"""DeployWatch API entry point.

Phase 1: projects, monitors, checker, incidents, deployments, smoke
checks, GitHub webhook. Product endpoints follow docs/API-CONTRACT.md.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.db import init_db
from app.core.errors import register_error_handlers
from app.deploywatch.routes import router as deploywatch_router
from app.investigation.routes import router as investigation_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="DeployWatch API", version="0.2.0", lifespan=lifespan)
# Dashboard runs on its own origin; origins are explicit, never "*".
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Access-Key"],
)
register_error_handlers(app)
app.include_router(deploywatch_router)
# Honest 501 stub until Neeraj's investigation service is wired in;
# the contract paths exist so the dashboard never guesses.
app.include_router(investigation_router)


@app.get("/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "service": "deploywatch", "phase": 1}
