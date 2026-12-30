"""Engine configuration from environment variables (names only in repo).

Secrets (GITHUB_TOKEN, LLM_API_KEY, DEPLOYWATCH_ACCESS_KEY) live in the
hosting environment, never in code or chat.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# backend/ directory (parents: engine -> app -> backend)
_BACKEND_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class EngineSettings:
    # Imported snapshots are ephemeral on free-tier hosting; the default
    # matches the backend/data/imports/ entry in .gitignore.
    storage_dir: Path = _BACKEND_DIR / "data" / "imports"
    github_token: str | None = None
    access_key: str | None = None
    public_access: bool = False
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_timeout_seconds: float = 30.0
    cors_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )


@lru_cache
def get_engine_settings() -> EngineSettings:
    storage = os.environ.get("ENGINE_STORAGE_DIR", "").strip()
    origins = os.environ.get("CORS_ORIGINS", "").strip()
    try:
        timeout = float(os.environ.get("LLM_TIMEOUT_SECONDS", "30"))
    except ValueError:
        timeout = 30.0
    return EngineSettings(
        storage_dir=Path(storage) if storage else EngineSettings.storage_dir,
        github_token=os.environ.get("GITHUB_TOKEN") or None,
        access_key=os.environ.get("DEPLOYWATCH_ACCESS_KEY") or None,
        public_access=os.environ.get("DEPLOYWATCH_PUBLIC_ACCESS", "")
        .strip()
        .lower()
        in {"1", "true", "yes", "on"},
        llm_api_key=os.environ.get("LLM_API_KEY") or None,
        llm_model=os.environ.get("LLM_MODEL") or None,
        llm_base_url=os.environ.get("LLM_BASE_URL") or None,
        llm_timeout_seconds=timeout if timeout > 0 else 30.0,
        cors_origins=(
            tuple(origin.strip() for origin in origins.split(",") if origin.strip())
            if origins
            else EngineSettings.cors_origins
        ),
    )
