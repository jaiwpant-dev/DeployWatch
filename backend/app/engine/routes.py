"""Engine endpoints (added to the API contract in the spike PR).

- ``POST /engine/import`` — synchronous GitHub import; write endpoint,
  requires ``X-Access-Key`` when ``DEPLOYWATCH_ACCESS_KEY`` is set.
- ``GET /engine/repositories/{repository_id}/map`` — flowchart map
  (nodes/edges/groups) plus structure. If the snapshot was wiped but
  its metadata sidecar remains, it is re-imported on demand from the
  stored commit SHA before the map is built.
- ``GET /engine/repositories/{repository_id}/search?q=`` — line search
  over the snapshot, the deterministic evidence source for citations.

Imported code is read as data only and never executed.
"""

from __future__ import annotations

from fastapi import APIRouter, Header, Query
from pydantic import BaseModel, Field

from app.engine.config import get_engine_settings
from app.engine.errors import EngineError, RepositoryNotFoundError
from app.engine.importer import GitHubEngineImporter
from app.engine.repository_map import build_repository_map
from app.engine.schemas import RepositoryMapResponse
from app.engine.storage import (
    list_repository_files,
    read_map_contents,
    read_metadata,
    repository_path,
    snapshot_exists,
)

router = APIRouter(prefix="/engine", tags=["engine"])

MAX_SEARCH_MATCHES = 500


class EngineImportRequest(BaseModel):
    github_url: str = Field(min_length=1, max_length=500)
    ref: str | None = Field(default=None, max_length=200)


def _require_access_key(x_access_key: str | None) -> None:
    expected = get_engine_settings().access_key
    if expected and x_access_key != expected:
        raise EngineError("A valid X-Access-Key header is required.", status_code=401)


def _ensure_snapshot(repository_id: str):
    """Snapshot root, re-importing on demand if storage was wiped."""
    settings = get_engine_settings()
    if snapshot_exists(settings.storage_dir, repository_id):
        return repository_path(settings.storage_dir, repository_id)
    metadata = read_metadata(settings.storage_dir, repository_id)
    if not metadata:
        raise RepositoryNotFoundError
    importer = GitHubEngineImporter(settings)
    importer.ensure_snapshot(
        str(metadata["github_owner"]),
        str(metadata["github_repo"]),
        metadata.get("imported_commit_sha"),
        repository_id=repository_id,
    )
    return repository_path(settings.storage_dir, repository_id)


@router.post("/import", status_code=201)
def import_repository(
    payload: EngineImportRequest,
    x_access_key: str | None = Header(default=None),
) -> dict[str, object]:
    _require_access_key(x_access_key)
    result = GitHubEngineImporter().import_github_url(payload.github_url, payload.ref)
    return {
        "repository_id": result.repository_id,
        "github_owner": result.github_owner,
        "github_repo": result.github_repo,
        "imported_commit_sha": result.imported_commit_sha,
        "file_count": result.file_count,
        "total_bytes": result.total_bytes,
    }


@router.get("/repositories/{repository_id}/map", response_model=RepositoryMapResponse)
def get_repository_map(repository_id: str) -> RepositoryMapResponse:
    root = _ensure_snapshot(repository_id)
    file_paths = [str(item["path"]) for item in list_repository_files(root)]
    contents = read_map_contents(root, file_paths)
    return build_repository_map(repository_id, file_paths, contents)


@router.get("/repositories/{repository_id}/search")
def search_repository(
    repository_id: str,
    q: str = Query(min_length=1, max_length=200),
    context_lines: int = Query(default=0, ge=0, le=20),
) -> dict[str, object]:
    root = _ensure_snapshot(repository_id)
    needle = q.casefold()
    matches: list[dict[str, object]] = []
    truncated = False

    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        lines = content.splitlines()
        for line_number, line in enumerate(lines, start=1):
            if needle in line.casefold():
                if len(matches) == MAX_SEARCH_MATCHES:
                    truncated = True
                    break
                match: dict[str, object] = {
                    "path": path.relative_to(root).as_posix(),
                    "line_number": line_number,
                    "line": line[:1_000],
                }
                if context_lines:
                    start = max(1, line_number - context_lines)
                    end = min(len(lines), line_number + context_lines)
                    match["context_start_line"] = start
                    match["context_end_line"] = end
                    match["context"] = "\n".join(lines[start - 1 : end])[:4_000]
                matches.append(match)
        if truncated:
            break

    return {
        "repository_id": repository_id,
        "query": q,
        "matches": matches,
        "truncated": truncated,
    }
