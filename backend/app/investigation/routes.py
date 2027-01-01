"""Investigation endpoints — frozen contract, real service.

- ``POST /incidents/{id}/investigate`` -> 201 investigation (write).
  The project owner (bearer token) may run it for their own
  incident; demo incidents stay access-key only, and another
  user's incident answers 404 so ownership is never leaked.
  Runs correlation: incident ->
  suspected deployment -> compare previous..suspected on GitHub ->
  changed files mapped on the engine flow graph -> snapshot citations
  -> honest confidence -> optional citation-validated LLM hypothesis.
  The result is persisted; re-running creates a new investigation.
- ``GET /incidents/{id}/investigation`` -> latest investigation, or
  404 ``investigation_not_found`` when none has run yet (unknown
  incident: 404 ``not_found``).

Suspected is suspicion, never blame. Compare failures surface in the
error envelope with their own code; they are never disguised as a
low-confidence result. Snapshot access is driven from the durable
Project row (``ensure_project_snapshot``) so an ephemeral-storage
wipe re-imports before the graph is built; if the snapshot cannot be
restored the investigation still runs on compare evidence alone, with
no affected mapping or citations claimed.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.auth import optional_current_user
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import has_valid_access_key, require_access_key
from app.deploywatch.engine_hook import ensure_project_snapshot
from app.deploywatch.models import Deployment, Incident, Investigation, Monitor, Project
from app.engine.config import get_engine_settings
from app.engine.storage import (
    list_repository_files,
    read_map_contents,
    repository_path,
)
from app.investigation.compare import CompareError, fetch_compare
from app.investigation.explanation import generate_explanation
from app.investigation.service import build_investigation

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]
OptionalUser = Annotated[object | None, Depends(optional_current_user)]

# Injectable seams for tests (mocked network / snapshot / LLM).
compare_fetcher = fetch_compare
explanation_generator = generate_explanation


def _get_incident(db: Session, incident_id: str) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise ApiError(404, "not_found", "Incident not found.")
    return incident


def _serialize(row: Investigation) -> dict[str, Any]:
    created = row.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return {
        "id": row.id,
        "incident_id": row.incident_id,
        "suspected_deployment_id": row.suspected_deployment_id,
        "compare_range": {"base_sha": row.base_sha, "head_sha": row.head_sha},
        "confidence": row.confidence,
        "changed_files": row.changed_files,
        "affected_modules": row.affected_modules,
        "check_first": row.check_first,
        "explanation": row.explanation,
        "citations": row.citations,
        "llm_available": row.llm_available,
        "created_at": created.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }


def _previous_sha(db: Session, suspected: Deployment) -> str | None:
    """Previous deployment commit: stored chain, else creation order."""
    if suspected.previous_sha:
        return suspected.previous_sha
    previous = db.scalar(
        select(Deployment)
        .where(
            Deployment.project_id == suspected.project_id,
            Deployment.id != suspected.id,
        )
        .where(
            (Deployment.created_at < suspected.created_at)
            | (
                (Deployment.created_at == suspected.created_at)
                & (Deployment.id < suspected.id)
            )
        )
        .order_by(Deployment.created_at.desc(), Deployment.id.desc())
        .limit(1)
    )
    return previous.commit_sha if previous else None


def _snapshot_contents(project) -> tuple[dict[str, str] | None, list[str] | None]:
    """Snapshot contents from the durable Project row, or (None, None)."""
    try:
        result = ensure_project_snapshot(project)
        root = repository_path(get_engine_settings().storage_dir, result.repository_id)
        paths = [str(item["path"]) for item in list_repository_files(root)]
        return read_map_contents(root, paths), paths
    except Exception:  # noqa: BLE001 - compare evidence still stands
        return None, None


# Injectable seam for tests.
snapshot_loader = _snapshot_contents


def _build(db: Session, incident: Incident) -> dict[str, Any]:
    monitor = db.get(Monitor, incident.monitor_id)
    project = monitor.project if monitor else None
    suspected = (
        db.get(Deployment, incident.suspected_deployment_id)
        if incident.suspected_deployment_id
        else None
    )
    head_sha = suspected.commit_sha if suspected else None
    base_sha = _previous_sha(db, suspected) if suspected else None
    contents = paths = None
    if project is not None and base_sha and head_sha:
        contents, paths = snapshot_loader(project)
    return build_investigation(
        incident_id=incident.id,
        suspected_deployment_id=incident.suspected_deployment_id,
        base_sha=base_sha,
        head_sha=head_sha,
        owner=project.github_owner if project else "",
        repo=project.github_repo if project else "",
        imported_commit_sha=project.imported_commit_sha if project else None,
        repository_id=project.repository_id if project else None,
        snapshot_contents=contents,
        file_paths=paths,
        compare_fetcher=compare_fetcher,
        investigation_id=str(uuid.uuid4()),
        now=datetime.now(UTC),
    )


@router.get("/incidents/{incident_id}/investigation")
def get_investigation(incident_id: str, db: DbSession, user: OptionalUser) -> dict:
    incident = _get_incident(db, incident_id)
    # A user-added website's incidents are private to its owner;
    # demo incidents stay public view-only.
    monitor = db.get(Monitor, incident.monitor_id)
    project = db.get(Project, monitor.project_id) if monitor else None
    if project is not None and project.owner_id is not None and (
        user is None or user.id != project.owner_id
    ):
        raise ApiError(404, "not_found", "Incident not found.")
    row = db.scalar(
        select(Investigation)
        .where(Investigation.incident_id == incident_id)
        .order_by(Investigation.created_at.desc(), Investigation.id.desc())
        .limit(1)
    )
    if row is None:
        raise ApiError(
            404,
            "investigation_not_found",
            "No investigation has run for this incident yet.",
        )
    return _serialize(row)


# Owner-run investigations do a GitHub compare, a possible snapshot
# re-import, and an optional LLM call, so they get a small per-user
# budget (access-key/admin runs are exempt). In-memory like the
# repo-import budget: enough for real incidents, not a bulk runner.
_OWNER_RUN_LIMIT = 6
_OWNER_RUN_WINDOW_SECONDS = 600.0
_owner_runs: dict[str, list[float]] = {}


def _check_owner_run_budget(user_id: str) -> None:
    now = time.monotonic()
    bucket = [
        t for t in _owner_runs.get(user_id, [])
        if now - t < _OWNER_RUN_WINDOW_SECONDS
    ]
    if len(bucket) >= _OWNER_RUN_LIMIT:
        retry_after = max(
            1, int(_OWNER_RUN_WINDOW_SECONDS - (now - bucket[0])) + 1
        )
        raise ApiError(
            429,
            "rate_limited",
            "Too many investigation runs; retry in a few minutes.",
            headers={"Retry-After": str(retry_after)},
        )
    bucket.append(now)
    _owner_runs[user_id] = bucket


def _authorize_investigate(db, incident, user, x_access_key) -> None:
    monitor = db.get(Monitor, incident.monitor_id)
    project = db.get(Project, monitor.project_id) if monitor else None
    if project is not None and project.owner_id is not None:
        if user is not None and user.id == project.owner_id:
            _check_owner_run_budget(user.id)
            return
        if has_valid_access_key(x_access_key):
            return
        # Another user's incident is "not found", exactly like the
        # GET above: never leak that the incident exists.
        raise ApiError(404, "not_found", "Incident not found.")
    # Demo (owner-null) incidents keep the original access-key rule,
    # including local-dev pass and public-mode 503 fail-closed.
    require_access_key(x_access_key)


@router.post("/incidents/{incident_id}/investigate", status_code=201)
async def investigate(
    incident_id: str,
    db: DbSession,
    user: OptionalUser,
    x_access_key: str | None = Header(default=None, alias="X-Access-Key"),
) -> dict:
    incident = db.get(Incident, incident_id)
    if incident is None:
        # Preserve the old ordering for unknown ids: unauthorised
        # callers get 401/503, authorised/local callers get 404.
        require_access_key(x_access_key)
        raise ApiError(404, "not_found", "Incident not found.")
    _authorize_investigate(db, incident, user, x_access_key)
    try:
        evidence = await run_in_threadpool(_build, db, incident)
    except CompareError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message) from None
    explanation = await explanation_generator(evidence)
    if explanation:
        evidence["explanation"] = explanation
        evidence["llm_available"] = True
    row = Investigation(
        id=evidence["id"],
        incident_id=evidence["incident_id"],
        suspected_deployment_id=evidence["suspected_deployment_id"],
        base_sha=evidence["compare_range"]["base_sha"],
        head_sha=evidence["compare_range"]["head_sha"],
        confidence=evidence["confidence"],
        changed_files=evidence["changed_files"],
        affected_modules=evidence["affected_modules"],
        check_first=evidence["check_first"],
        explanation=evidence["explanation"],
        citations=evidence["citations"],
        llm_available=evidence["llm_available"],
        created_at=datetime.fromisoformat(evidence["created_at"]),
    )
    db.add(row)
    db.commit()
    return _serialize(row)
