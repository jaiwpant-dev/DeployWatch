"""DeployWatch API entry point.

Phase 1: DeployWatch core (projects, monitors, checker, incidents,
deployments, smoke checks, GitHub webhook) plus the CodeSense engine
module endpoints (``/engine/import``, map, search).
Product endpoints follow docs/API-CONTRACT.md.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.auth.github_oauth import router as github_oauth_router
from app.auth.routes import router as auth_router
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
    # Production only (cron secret set): self-schedule due checks so a
    # missed external cron slot cannot skip a checking window.
    if settings.cron_secret:
        from app.deploywatch.checker import start_self_scheduler, stop_self_scheduler

        start_self_scheduler()
        try:
            yield
        finally:
            stop_self_scheduler()
        return
    yield


app = FastAPI(
    title="DeployWatch API",
    version="1.0.0",
    lifespan=lifespan,
    # Interactive docs advertise the internal surface; keep them for
    # local development only, not on the public demo deployment.
    docs_url=None if settings.public_access else "/docs",
    redoc_url=None if settings.public_access else "/redoc",
    openapi_url=None if settings.public_access else "/openapi.json",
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
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-Access-Key", "Authorization"],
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


# Simple per-IP rate limit on write/import/investigate paths (M1) and
# security headers on every response (M3). In-process state is fine for
# the single-instance free-tier deployment; revisit if workers scale.
# Buckets are per surface (admin writes / auth / user projects) so
# login spam cannot consume the project-write budget or vice versa;
# failed logins additionally throttle per account in app/auth/routes.py.
_WRITE_PATHS = ("/projects", "/engine/import", "/incidents/")
_RATE_LIMITS = {"write": 120, "auth": 60, "me": 120}
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
RATE_LIMIT = 120
RATE_WINDOW_SECONDS = 60.0


def _rate_limit_group(path: str) -> str | None:
    if path.startswith("/auth/"):
        return "auth"
    if path.startswith("/me/"):
        return "me"
    if path.startswith(_WRITE_PATHS):
        return "write"
    return None


@app.middleware("http")
async def guardrails(request: Request, call_next):
    group = (
        _rate_limit_group(request.url.path)
        if request.method in ("POST", "PATCH", "DELETE")
        else None
    )
    if group is not None:
        client = request.client.host if request.client else "unknown"
        now = time.monotonic()
        bucket = _hits[(client, group)]
        while bucket and now - bucket[0] > RATE_WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= _RATE_LIMITS[group]:
            return _envelope(429, "rate_limited", "Too many write requests; retry shortly.")
        bucket.append(now)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    return response


app.include_router(deploywatch_router)
app.include_router(auth_router)
app.include_router(github_oauth_router)
app.include_router(engine_router)
# Investigation service: correlation + cited evidence per contract.
app.include_router(investigation_router)


@app.get("/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "service": "deploywatch"}
