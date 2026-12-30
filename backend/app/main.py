"""DeployWatch API entry point.

Phase 1: DeployWatch core (projects, monitors, checker, incidents,
deployments, smoke checks, GitHub webhook) plus the CodeSense engine
module endpoints (``/engine/import``, map, search).
Product endpoints follow docs/API-CONTRACT.md.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.db import init_db
from app.core.errors import register_error_handlers
from app.deploywatch.routes import router as deploywatch_router
from app.engine.config import get_engine_settings
from app.engine.errors import EngineError
from app.engine.llm_service import LLMServiceError
from app.engine.repository_search import RepositorySearchError
from app.engine.routes import router as engine_router

logger = logging.getLogger(__name__)
from app.investigation.routes import router as investigation_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(
    title="DeployWatch API",
    version="1.0.0",
    lifespan=lifespan,
    # Interactive docs advertise the internal surface; keep them for
    # local development only, not on the public demo deployment.
    docs_url=None if settings.public_access else "/docs",
    redoc_url=None if settings.public_access else "/redoc",
)

# Dashboard and engine page run on their own origin; origins are
# explicit, never "*". Both env names are honoured during the
# transition: DEPLOYWATCH_CORS_ORIGINS (core) and CORS_ORIGINS (engine).
_cors_origins = sorted(
    set(settings.cors_origins) | set(get_engine_settings().cors_origins)
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-Access-Key"],
)

# Core handlers cover ApiError, validation errors, and HTTP errors with
# the contract envelope {"error": {"code", "message"}}.
register_error_handlers(app)


def _envelope(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


# Engine errors carry their own status/code/message and use the same
# envelope; they are not ApiError subclasses, so they register separately.
@app.exception_handler(EngineError)
async def handle_engine_error(_: Request, exc: EngineError) -> JSONResponse:
    return _envelope(exc.status_code, exc.code, exc.message)


@app.exception_handler(LLMServiceError)
async def handle_llm_error(_: Request, exc: LLMServiceError) -> JSONResponse:
    return _envelope(exc.status_code, exc.code, exc.message)


@app.exception_handler(RepositorySearchError)
async def handle_search_error(
    _: Request, exc: RepositorySearchError
) -> JSONResponse:
    return _envelope(exc.status_code, exc.code, exc.message)


@app.exception_handler(Exception)
async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled application error")
    return _envelope(500, "internal_error", "Internal server error.")


app.include_router(deploywatch_router)
app.include_router(engine_router)
# Investigation service: correlation + cited evidence per contract.
app.include_router(investigation_router)


@app.get("/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "service": "deploywatch", "phase": 1}
