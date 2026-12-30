"""DeployWatch API entry point.

Phase 1: health endpoint plus the engine module endpoints
(``/engine/import``, map, search) from the engine-integration spike.
DeployWatch core endpoints land in their own slice following
docs/API-CONTRACT.md.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.engine.config import get_engine_settings
from app.engine.errors import EngineError
from app.engine.llm_service import LLMServiceError
from app.engine.repository_search import RepositorySearchError
from app.engine.routes import router as engine_router
from app.engine.schemas import ErrorDetail, ErrorResponse

logger = logging.getLogger(__name__)

app = FastAPI(title="DeployWatch API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(get_engine_settings().cors_origins),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message)).model_dump()
    return JSONResponse(status_code=status_code, content=body)


@app.exception_handler(EngineError)
async def handle_engine_error(request: Request, exc: EngineError) -> JSONResponse:
    return _error_response(exc.status_code, exc.code, exc.message)


@app.exception_handler(LLMServiceError)
async def handle_llm_error(request: Request, exc: LLMServiceError) -> JSONResponse:
    return _error_response(exc.status_code, exc.code, exc.message)


@app.exception_handler(RepositorySearchError)
async def handle_search_error(
    request: Request, exc: RepositorySearchError
) -> JSONResponse:
    return _error_response(exc.status_code, exc.code, exc.message)


@app.exception_handler(HTTPException)
async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
    if exc.status_code < 500 and isinstance(exc.detail, str) and exc.detail:
        message = exc.detail
    elif exc.status_code == 404:
        message = "Not found."
    else:
        message = "Request failed."
    return _error_response(exc.status_code, "http_error", message)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = exc.errors()
    if errors:
        first = errors[0]
        location = ".".join(
            str(part) for part in first.get("loc", ()) if part != "body"
        )
        detail = str(first.get("msg") or "Invalid value")
        message = f"{location}: {detail}" if location else detail
    else:
        message = "Request validation failed."
    return _error_response(422, "validation_error", message[:500])


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled application error")
    return _error_response(500, "internal_error", "Internal server error.")


@app.get("/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "service": "deploywatch", "phase": 0}


app.include_router(engine_router)
