"""DeployWatch API entry point.

Phase 1 slice 1: projects, monitors, checker, incidents. Product
endpoints follow docs/API-CONTRACT.md.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.db import init_db
from app.core.errors import register_error_handlers
from app.deploywatch.routes import router as deploywatch_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="DeployWatch API", version="0.1.0", lifespan=lifespan)
register_error_handlers(app)
app.include_router(deploywatch_router)


@app.get("/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "service": "deploywatch", "phase": 1}
