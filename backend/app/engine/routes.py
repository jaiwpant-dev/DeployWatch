"""Engine endpoints (added to the API contract in the spike PR).

- ``POST /engine/import`` — synchronous GitHub import; write endpoint,
  requires ``X-Access-Key``; public demo mode never opens writes.
- ``GET /engine/repositories/{repository_id}/map`` — flowchart map
  (nodes/edges/groups) plus structure. If the snapshot was wiped but
  its metadata sidecar remains, it is re-imported on demand from the
  stored commit SHA before the map is built.
- ``GET /engine/repositories/{repository_id}/search?q=`` — line search
  over the snapshot, the deterministic evidence source for citations.

Imported code is read as data only and never executed.
"""

from __future__ import annotations

import logging
import secrets
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field

from app.core.auth import optional_current_user
from app.core.db import get_db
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

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/engine", tags=["engine"])

MAX_SEARCH_MATCHES = 500
DEFAULT_SEARCH_MATCHES = 100


class EngineImportRequest(BaseModel):
    github_url: str = Field(min_length=1, max_length=500)
    ref: str | None = Field(default=None, max_length=200)


def _require_access_key(x_access_key: str | None) -> None:
    engine_settings = get_engine_settings()
    expected = engine_settings.access_key
    if not expected:
        if engine_settings.public_access:
            raise EngineError(
                "Writes are disabled until DEPLOYWATCH_ACCESS_KEY is set.",
                status_code=503,
            )
        return
    if x_access_key is None or not secrets.compare_digest(x_access_key, expected):
        raise EngineError("A valid X-Access-Key header is required.", status_code=401)


def _project_snapshot_source(repository_id: str):
    """(owner, repo, sha) from the durable Project row, or None.

    A full ephemeral wipe takes the snapshot and its metadata sidecar;
    the Project row in Postgres survives, so it is the fallback source
    for re-import. Imported lazily to keep the engine module free of a
    hard dependency on DeployWatch models at import time.
    """
    try:
        from sqlalchemy import select

        from app.core.db import SessionLocal
        from app.deploywatch.models import Project
    except Exception:  # noqa: BLE001 - DB fallback is best-effort
        return None
    db = SessionLocal()
    try:
        project = db.scalar(
            select(Project).where(Project.repository_id == repository_id)
        )
        if project is None or not project.github_owner or not project.github_repo:
            # URL-only projects have no repository snapshot source.
            return None
        return (
            project.github_owner,
            project.github_repo,
            project.imported_commit_sha,
        )
    except Exception:  # noqa: BLE001 - DB fallback is best-effort
        return None
    finally:
        db.close()


def _demo_project_source(repository_id: str):
    """(owner, repo) when this snapshot belongs to a demo project.

    Demo projects (``owner_id IS NULL``) are the public showcase, so
    their snapshot is kept fresh automatically (see
    ``_maybe_refresh_stale_demo``). User-connected repositories return
    None here: their owners reconnect explicitly, and a public GET
    must never trigger downloads for someone else's repository.
    """
    try:
        from sqlalchemy import select

        from app.core.db import SessionLocal
        from app.deploywatch.models import Project
    except Exception:  # noqa: BLE001 - best-effort, like the heal path
        return None
    db = SessionLocal()
    try:
        project = db.scalar(
            select(Project).where(Project.repository_id == repository_id)
        )
        if (
            project is None
            or project.owner_id is not None
            or not project.github_owner
            or not project.github_repo
        ):
            return None
        return (project.github_owner, project.github_repo)
    except Exception:  # noqa: BLE001 - best-effort, like the heal path
        return None
    finally:
        db.close()


def _require_repository_visible(repository_id: str, user, db=None) -> None:
    """Owner-only guard for user-connected repositories.

    Demo (owner-null) projects stay public read-only. A repository
    connected to a signed-in user's project is visible only to that
    owner; everyone else gets the same 404 as a missing repository,
    so existence, file names, and code never leak. Snapshots with no
    project row are admin imports and keep their existing behaviour.
    """
    try:
        from sqlalchemy import select

        from app.core.db import SessionLocal
        from app.deploywatch.models import Project
    except Exception:  # noqa: BLE001
        return
    own_session = db is None
    if own_session:
        db = SessionLocal()
    try:
        project = db.scalar(
            select(Project).where(Project.repository_id == repository_id)
        )
    except Exception:  # noqa: BLE001 - fall through to snapshot lookup
        return
    finally:
        if own_session:
            db.close()
    if (
        project is not None
        and project.owner_id is not None
        and (user is None or getattr(user, "id", None) != project.owner_id)
    ):
        raise RepositoryNotFoundError


# Heal attempts are rate-limited per repository, so a public GET can
# never turn into repeated downloads, but a failed attempt (e.g.
# GitHub API rate limit) does not block healing for the whole process
# lifetime: it retries after the cooldown.
HEAL_RETRY_COOLDOWN_SECONDS = 900.0
_heal_attempted: dict[str, float] = {}
_backfilled: set[str] = set()

# Demo snapshots are freshness-checked at most once per cooldown per
# repository, so public map/search traffic can never turn into
# repeated GitHub downloads. The check itself is one SHA resolution;
# a download happens only when the default branch actually moved.
FRESHNESS_CHECK_COOLDOWN_SECONDS = 300.0
_freshness_checked: dict[str, float] = {}


def _heal_null_sha(repository_id: str, settings) -> None:
    """Self-heal a held snapshot whose exact commit SHA is unknown.

    Snapshots imported before SHA resolution existed sit on disk with
    ``imported_commit_sha=null`` in metadata and on the Project row.
    The importer's ensure_snapshot already re-imports the exact
    resolved commit in that state, but this route used to return the
    existing snapshot without ever calling it, so the SHA stayed null
    (and investigation confidence stayed capped) until a developer ran
    the access-key refresh. Heal at most once per cooldown; on
    any failure the existing snapshot is still served honestly with a null SHA.
    """
    last_attempt = _heal_attempted.get(repository_id)
    if (
        last_attempt is not None
        and time.monotonic() - last_attempt < HEAL_RETRY_COOLDOWN_SECONDS
    ):
        return
    _heal_attempted[repository_id] = time.monotonic()
    metadata = read_metadata(settings.storage_dir, repository_id) or {}
    if metadata.get("github_owner") and metadata.get("github_repo"):
        owner = str(metadata["github_owner"])
        repo = str(metadata["github_repo"])
    else:
        source = _project_snapshot_source(repository_id)
        if source is None:
            return
        owner, repo, _sha = source
    try:
        result = GitHubEngineImporter(settings).ensure_snapshot(
            owner, repo, None, repository_id=repository_id
        )
    except Exception:  # serve held snapshot on failure
        logger.warning(
            "Null-SHA heal failed for repository %s",
            repository_id,
            exc_info=True,
        )
        return
    if result.imported_commit_sha:
        _backfill_project_sha(repository_id, result.imported_commit_sha)
        _backfilled.add(repository_id)


def _maybe_refresh_stale_demo(repository_id: str, settings, held_sha: str) -> None:
    """Keep a demo project's snapshot on the latest default-branch commit.

    The demo code map used to freeze at import time: new deployments
    merged for days while the map/search kept describing the old
    commit, and only an access-key refresh could fix it. Now the
    first map/search after the cooldown resolves the latest SHA and
    re-imports only when it moved. Any failure serves the held
    snapshot honestly with its real (stale) SHA; the next check
    retries after the cooldown.
    """
    last_check = _freshness_checked.get(repository_id)
    if (
        last_check is not None
        and time.monotonic() - last_check < FRESHNESS_CHECK_COOLDOWN_SECONDS
    ):
        return
    _freshness_checked[repository_id] = time.monotonic()
    source = _demo_project_source(repository_id)
    if source is None:
        return
    owner, repo = source
    try:
        result = GitHubEngineImporter(settings).refresh_snapshot(
            owner, repo, repository_id
        )
    except Exception:  # serve held snapshot on failure
        logger.warning(
            "Demo snapshot freshness refresh failed for repository %s",
            repository_id,
            exc_info=True,
        )
        return
    if result.imported_commit_sha and result.imported_commit_sha != held_sha:
        _backfill_project_sha(repository_id, result.imported_commit_sha)
        _backfilled.add(repository_id)


def _ensure_snapshot(repository_id: str):
    """Snapshot root, re-importing on demand if storage was wiped."""
    settings = get_engine_settings()
    if snapshot_exists(settings.storage_dir, repository_id):
        metadata = read_metadata(settings.storage_dir, repository_id) or {}
        sha = metadata.get("imported_commit_sha")
        if sha:
            # Snapshot knows its commit; make sure the durable Project
            # row does too (it may predate SHA backfill), and keep demo
            # snapshots on the latest commit instead of import-time code.
            if repository_id not in _backfilled:
                _backfill_project_sha(repository_id, str(sha))
                _backfilled.add(repository_id)
            _maybe_refresh_stale_demo(repository_id, settings, str(sha))
        else:
            _heal_null_sha(repository_id, settings)
        return repository_path(settings.storage_dir, repository_id)
    metadata = read_metadata(settings.storage_dir, repository_id)
    if metadata:
        owner = str(metadata["github_owner"])
        repo = str(metadata["github_repo"])
        sha = metadata.get("imported_commit_sha")
    else:
        source = _project_snapshot_source(repository_id)
        if source is None:
            raise RepositoryNotFoundError
        owner, repo, sha = source
    importer = GitHubEngineImporter(settings)
    importer.ensure_snapshot(owner, repo, sha, repository_id=repository_id)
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
def get_repository_map(
    repository_id: str,
    user: Annotated[object | None, Depends(optional_current_user)] = None,
    db: Annotated[object, Depends(get_db)] = None,
) -> RepositoryMapResponse:
    _require_repository_visible(repository_id, user, db)
    root = _ensure_snapshot(repository_id)
    file_paths = [str(item["path"]) for item in list_repository_files(root)]
    contents = read_map_contents(root, file_paths)
    response = build_repository_map(repository_id, file_paths, contents)
    # Surface which exact commit this map describes (null = unresolved,
    # snapshot may be stale) instead of hiding snapshot age.
    settings = get_engine_settings()
    metadata = read_metadata(settings.storage_dir, repository_id) or {}
    sha = metadata.get("imported_commit_sha")
    response.imported_commit_sha = str(sha) if sha else None
    return response


@router.post("/repositories/{repository_id}/refresh")
def refresh_repository(
    repository_id: str,
    x_access_key: str | None = Header(default=None),
) -> dict[str, object]:
    """Force re-import of the latest commit (stale-snapshot fix).

    Write endpoint, same access-key rule as import. Also backfills
    the durable Project row's imported_commit_sha when a project owns
    this repository_id, so investigation confidence is no longer
    capped by a stale/null SHA.
    """
    _require_access_key(x_access_key)
    settings = get_engine_settings()
    metadata = read_metadata(settings.storage_dir, repository_id)
    if metadata:
        owner = str(metadata["github_owner"])
        repo = str(metadata["github_repo"])
    else:
        source = _project_snapshot_source(repository_id)
        if source is None:
            raise RepositoryNotFoundError
        owner, repo, _sha = source
    result = GitHubEngineImporter(settings).refresh_snapshot(
        owner, repo, repository_id
    )
    _backfill_project_sha(repository_id, result.imported_commit_sha)
    return {
        "repository_id": result.repository_id,
        "github_owner": result.github_owner,
        "github_repo": result.github_repo,
        "imported_commit_sha": result.imported_commit_sha,
        "file_count": result.file_count,
        "total_bytes": result.total_bytes,
    }


def _backfill_project_sha(repository_id: str, sha: str | None) -> None:
    if not sha:
        return
    try:
        from sqlalchemy import select

        from app.core.db import SessionLocal
        from app.deploywatch.models import Project
    except Exception:  # noqa: BLE001 - best-effort backfill
        return
    db = SessionLocal()
    try:
        project = db.scalar(
            select(Project).where(Project.repository_id == repository_id)
        )
        if project is not None and project.imported_commit_sha != sha:
            project.imported_commit_sha = sha
            db.commit()
    except Exception:  # noqa: BLE001 - best-effort backfill
        db.rollback()
    finally:
        db.close()


@router.get("/repositories/{repository_id}/search")
def search_repository(
    repository_id: str,
    user: Annotated[object | None, Depends(optional_current_user)] = None,
    db: Annotated[object, Depends(get_db)] = None,
    q: str = Query(min_length=1, max_length=200),
    context_lines: int = Query(default=0, ge=0, le=20),
    limit: int = Query(default=DEFAULT_SEARCH_MATCHES, ge=1, le=MAX_SEARCH_MATCHES),
) -> dict[str, object]:
    _require_repository_visible(repository_id, user, db)
    query = q.strip()
    if not query:
        raise EngineError(
            "Search query must not be blank.", status_code=422
        )
    root = _ensure_snapshot(repository_id)
    needle = query.casefold()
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
                if len(matches) == limit:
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
        "query": query,
        "matches": matches,
        "truncated": truncated,
    }
