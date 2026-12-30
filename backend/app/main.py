"""DeployWatch API entry point.

Phase 1: DeployWatch core (projects, monitors, checker, incidents) plus
the CodeSense engine module endpoints (``/engine/import``, map, search).
Product endpoints follow docs/API-CONTRACT.md.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.db import init_db
from app.core.errors import register_error_handlers
from app.deploywatch.routes import router as deploywatch_router
from app.engine.config import get_engine_settings
from app.engine.errors import EngineError
from app.engine.llm_service import LLMServiceError
from app.engine.repository_search import RepositorySearchError
from app.engine.routes import router as engine_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="DeployWatch API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(get_engine_settings().cors_origins),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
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


@app.get("/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "service": "deploywatch", "phase": 1}
