"""DeployWatch API routes (Phase 1 slices 1-2).

Projects, monitors, checks, incidents, deployments with smoke checks,
the GitHub webhook, and the internal checker trigger, following the
frozen contract in docs/API-CONTRACT.md. GET /projects (list) is an
additive read the dashboard needs; it changes no frozen shape.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlparse

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    Query,
    Request,
    Response,
)
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import optional_current_user
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import require_access_key, require_cron_secret
from app.core.ssrf import UnsafeUrlError, validate_public_url
from app.deploywatch.checker import run_due_checks
from app.deploywatch.deployments import (
    create_deployment,
    smoke_in_background,
    sweep_pending_smoke,
)
from app.deploywatch.engine_hook import RepositoryImportError, engine_importer
from app.deploywatch.models import (
    Check,
    Deployment,
    Incident,
    Investigation,
    Monitor,
    Project,
    SmokeAttempt,
)
from app.deploywatch.schemas import (
    DeploymentCreate,
    MonitorCreate,
    ProjectCreate,
    ProjectUpdate,
    iso,
)
from app.deploywatch.services import deployment_dict, project_health
from app.deploywatch.timeline import project_timeline
from app.deploywatch.webhooks import process_webhook, verify_signature

_GITHUB_CACHE: dict[str, tuple[float, object]] = {}

def _cached(key: str, loader):
    now = time.monotonic()
    hit = _GITHUB_CACHE.get(key)
    if hit and now - hit[0] < 600:
        return hit[1]
    value = loader()
    _GITHUB_CACHE[key] = (now, value)
    return value


router = APIRouter()


def _schedule_smoke(background: BackgroundTasks, deployment_id: str) -> None:
    background.add_task(smoke_in_background, deployment_id)

DbSession = Annotated[Session, Depends(get_db)]
OptionalUser = Annotated[object | None, Depends(optional_current_user)]

_GITHUB_PATH = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def parse_github_url(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != "github.com":
        raise ApiError(
            422, "invalid_github_url", "github_url must be an https://github.com/owner/repo URL."
        )
    match = _GITHUB_PATH.match(parsed.path)
    if not match:
        raise ApiError(
            422, "invalid_github_url", "github_url must be an https://github.com/owner/repo URL."
        )
    return match.group(1), match.group(2)


def project_dict(project: Project) -> dict:
    return {
        "id": project.id,
        "name": project.name,
        "github_owner": project.github_owner,
        "github_repo": project.github_repo,
        "repository_id": project.repository_id,
        "production_url": project.production_url,
        "imported_commit_sha": project.imported_commit_sha,
        "created_at": iso(project.created_at),
    }


def monitor_dict(monitor: Monitor) -> dict:
    return {
        "id": monitor.id,
        "project_id": monitor.project_id,
        "name": monitor.name,
        "url": monitor.url,
        "expected_status": monitor.expected_status,
        "keyword": monitor.keyword,
        "current_state": monitor.current_state,
        "last_checked_at": iso(monitor.last_checked_at),
        "consecutive_failures": monitor.consecutive_failures,
        "consecutive_successes": monitor.consecutive_successes,
    }


def _get_project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    return project


def _get_visible_project(db: Session, project_id: str, user) -> Project:
    """Demo (owner-null) projects are public view-only; a user-added
    website is private to its owner. To everyone else it is simply
    "not found", so existence, name, URL and health never leak."""
    project = _get_project(db, project_id)
    if project.owner_id is not None and (
        user is None or user.id != project.owner_id
    ):
        raise ApiError(404, "not_found", "Project not found.")
    return project


def _reject_private_host(url: str) -> None:
    """Production URLs are displayed, not fetched; reject literal
    private/localhost hosts without DNS resolution (a not-yet-live
    deployment URL must still be recordable)."""
    import ipaddress

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ApiError(422, "invalid_production_url", "production_url must be http(s).")
    host = parsed.hostname.lower()
    if host in ("localhost",) or host.endswith(".local"):
        raise ApiError(422, "unsafe_url", "production_url must be a public URL.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not ip.is_global:
            raise ApiError(422, "unsafe_url", "production_url must be a public URL.")
    if host in ("github.com", "www.github.com"):
        raise ApiError(
            422,
            "invalid_production_url",
            "production_url must be the deployed site, not the GitHub repo.",
        )


@router.post("/projects", status_code=201, dependencies=[Depends(require_access_key)])
def create_project(payload: ProjectCreate, db: DbSession) -> dict:
    owner, repo = parse_github_url(payload.github_url)
    # One project per GitHub repository (case-insensitive): re-adding the
    # same repo created duplicate dashboard entries with split monitors.
    existing = db.scalar(
        select(Project).where(
            func.lower(Project.github_owner) == owner.lower(),
            func.lower(Project.github_repo) == repo.lower(),
        )
    )
    if existing is not None:
        raise ApiError(
            409,
            "duplicate_project",
            f"Project for {owner}/{repo} already exists (id {existing.id}).",
        )
    _reject_private_host(payload.production_url)
    try:
        result = engine_importer.import_repository(owner, repo)
    except RepositoryImportError as exc:
        raise ApiError(
            422, "repository_import_failed", str(exc) or "Repository import failed."
        ) from exc
    project = Project(
        name=payload.name,
        github_owner=owner,
        github_repo=repo,
        production_url=payload.production_url.strip().rstrip("/"),
        imported_commit_sha=result.imported_commit_sha,
    )
    # The wired engine importer returns the snapshot's repository_id;
    # imported_commit_sha is null only in the contract's unresolved-SHA
    # state (snapshot imported, exact SHA unknown). The conditional keeps
    # the model default if an importer ever returns no id.
    if result.repository_id:
        project.repository_id = result.repository_id
    db.add(project)
    db.commit()
    db.refresh(project)
    return project_dict(project)


@router.get("/projects")
def list_projects(
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    projects = db.scalars(
        select(Project)
        .where(Project.owner_id.is_(None))
        .order_by(Project.created_at)
        .limit(limit)
        .offset(offset)
    ).all()
    items = []
    for project in projects:
        body = project_dict(project)
        body["health"] = project_health(db, project)
        items.append(body)
    return {"projects": items}


@router.get("/projects/{project_id}")
def get_project(project_id: str, db: DbSession, user: OptionalUser) -> dict:
    project = _get_visible_project(db, project_id, user)
    latest = db.scalar(
        select(Deployment)
        .where(Deployment.project_id == project.id)
        .order_by(Deployment.created_at.desc(), Deployment.id.desc())
        .limit(1)
    )
    body = project_dict(project)
    body["health"] = project_health(db, project)
    body["latest_deployment"] = deployment_dict(latest) if latest else None
    return body


def delete_project_cascade(db: Session, project: Project) -> dict:
    """Delete a project and its owned rows; return removal counts.

    Manual cascade in FK order; no DB-level ON DELETE exists. Shared
    by the access-key admin delete and the owner delete
    (DELETE /me/projects/{id}) so both remove exactly the same rows.
    The caller owns authorization; this only deletes.
    """
    monitor_ids = list(
        db.scalars(select(Monitor.id).where(Monitor.project_id == project.id)).all()
    )
    deployment_ids = list(
        db.scalars(
            select(Deployment.id).where(Deployment.project_id == project.id)
        ).all()
    )
    incident_ids = (
        list(
            db.scalars(
                select(Incident.id).where(Incident.monitor_id.in_(monitor_ids))
            ).all()
        )
        if monitor_ids
        else []
    )
    counts = {}
    if incident_ids:
        counts["investigations"] = db.execute(
            sql_delete(Investigation).where(
                Investigation.incident_id.in_(incident_ids)
            )
        ).rowcount
    if deployment_ids:
        counts["investigations"] = counts.get("investigations", 0) + db.execute(
            sql_delete(Investigation).where(
                Investigation.suspected_deployment_id.in_(deployment_ids)
            )
        ).rowcount
        counts["smoke_attempts"] = db.execute(
            sql_delete(SmokeAttempt).where(
                SmokeAttempt.deployment_id.in_(deployment_ids)
            )
        ).rowcount
    if monitor_ids:
        counts["checks"] = db.execute(
            sql_delete(Check).where(Check.monitor_id.in_(monitor_ids))
        ).rowcount
        counts["incidents"] = db.execute(
            sql_delete(Incident).where(Incident.monitor_id.in_(monitor_ids))
        ).rowcount
    counts["deployments"] = db.execute(
        sql_delete(Deployment).where(Deployment.project_id == project.id)
    ).rowcount
    counts["monitors"] = db.execute(
        sql_delete(Monitor).where(Monitor.project_id == project.id)
    ).rowcount
    db.delete(project)
    db.commit()
    return counts


@router.delete(
    "/projects/{project_id}", dependencies=[Depends(require_access_key)]
)
def delete_project(project_id: str, db: DbSession) -> dict:
    """Delete a project and its owned rows (duplicate cleanup path).

    Access-key admin path, unchanged by user accounts: it can delete
    demo (owner-null) and user-owned projects alike. Returns what was
    removed so cleanup is auditable, never silent.
    """
    project = _get_project(db, project_id)
    counts = delete_project_cascade(db, project)
    return {"deleted": project_id, "removed": counts}


@router.patch(
    "/projects/{project_id}", dependencies=[Depends(require_access_key)]
)
def update_project(project_id: str, payload: ProjectUpdate, db: DbSession) -> dict:
    """Correct a project's name/production URL (demo-data cleanup path)."""
    project = _get_project(db, project_id)
    if payload.name is not None:
        if not payload.name.strip():
            raise ApiError(422, "validation_error", "name: must not be blank")
        project.name = payload.name.strip()
    if payload.production_url is not None:
        _reject_private_host(payload.production_url)
        project.production_url = payload.production_url
    db.commit()
    db.refresh(project)
    return project_dict(project)


@router.delete(
    "/projects/{project_id}/monitors/{monitor_id}",
    dependencies=[Depends(require_access_key)],
)
def delete_monitor(project_id: str, monitor_id: str, db: DbSession) -> dict:
    """Delete one monitor and its checks/incidents (duplicate cleanup)."""
    _get_project(db, project_id)
    monitor = db.get(Monitor, monitor_id)
    if monitor is None or monitor.project_id != project_id:
        raise ApiError(404, "not_found", "Monitor not found.")
    incident_ids = list(
        db.scalars(select(Incident.id).where(Incident.monitor_id == monitor.id)).all()
    )
    counts = {}
    if incident_ids:
        counts["investigations"] = db.execute(
            sql_delete(Investigation).where(
                Investigation.incident_id.in_(incident_ids)
            )
        ).rowcount
    counts["checks"] = db.execute(
        sql_delete(Check).where(Check.monitor_id == monitor.id)
    ).rowcount
    counts["incidents"] = db.execute(
        sql_delete(Incident).where(Incident.monitor_id == monitor.id)
    ).rowcount
    db.delete(monitor)
    db.commit()
    return {"deleted": monitor_id, "removed": counts}


@router.post(
    "/projects/{project_id}/monitors",
    status_code=201,
    dependencies=[Depends(require_access_key)],
)
def create_monitor(
    project_id: str, payload: MonitorCreate, db: DbSession
) -> dict:
    project = _get_project(db, project_id)
    try:
        validate_public_url(payload.url)
    except UnsafeUrlError as exc:
        raise ApiError(422, "unsafe_url", str(exc)) from exc
    duplicate = db.scalar(
        select(Monitor).where(
            Monitor.project_id == project.id,
            func.rtrim(func.lower(Monitor.url), "/") == payload.url.strip().lower().rstrip("/"),
        )
    )
    if duplicate is not None:
        raise ApiError(
            409,
            "duplicate_monitor",
            f"A monitor for this URL already exists (id {duplicate.id}).",
        )
    monitor = Monitor(
        project_id=project.id,
        name=payload.name,
        url=payload.url,
        expected_status=payload.expected_status,
        keyword=payload.keyword,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)
    return monitor_dict(monitor)


@router.get("/projects/{project_id}/monitors")
def list_monitors(
    project_id: str,
    db: DbSession,
    user: OptionalUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    project = _get_visible_project(db, project_id, user)
    monitors = db.scalars(
        select(Monitor)
        .where(Monitor.project_id == project.id)
        .order_by(Monitor.created_at)
        .limit(limit)
        .offset(offset)
    ).all()
    return {"monitors": [monitor_dict(m) for m in monitors]}


@router.get("/monitors/{monitor_id}/checks")
def list_checks(
    monitor_id: str,
    db: DbSession,
    user: OptionalUser,
    range_: str = Query(default="24h", alias="range", pattern="^(1h|24h|7d|30d)$"),
) -> dict:
    monitor = db.get(Monitor, monitor_id)
    if monitor is None:
        raise ApiError(404, "not_found", "Monitor not found.")
    try:
        _get_visible_project(db, monitor.project_id, user)
    except ApiError:
        raise ApiError(404, "not_found", "Monitor not found.") from None
    hours = {"1h": 1, "24h": 24, "7d": 24 * 7, "30d": 24 * 30}[range_]
    since = datetime.now(UTC) - timedelta(hours=hours)
    checks = db.scalars(
        select(Check)
        .where(Check.monitor_id == monitor.id, Check.checked_at >= since)
        .order_by(Check.checked_at.desc())
        .limit(2000)
    ).all()
    checks = list(reversed(checks))  # newest last, gaps preserved
    return {
        "checks": [
            {
                "checked_at": iso(c.checked_at),
                "ok": c.ok,
                "status_code": c.status_code,
                "latency_ms": c.latency_ms,
                "cold_start": c.cold_start,
                "is_smoke": c.is_smoke,
                "error_type": c.error_type,
                "deployment_id": c.deployment_id,
            }
            for c in checks
        ]
    }


@router.get("/projects/{project_id}/incidents")
def list_incidents(
    project_id: str,
    db: DbSession,
    user: OptionalUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    project = _get_visible_project(db, project_id, user)
    monitor_ids = db.scalars(
        select(Monitor.id).where(Monitor.project_id == project.id)
    ).all()
    incidents: list[Incident] = []
    if monitor_ids:
        incidents = list(
            db.scalars(
                select(Incident)
                .where(Incident.monitor_id.in_(monitor_ids))
                .order_by(Incident.closed_at.is_not(None), Incident.opened_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
    return {
        "incidents": [
            {
                "id": i.id,
                "monitor_id": i.monitor_id,
                "opened_at": iso(i.opened_at),
                "closed_at": iso(i.closed_at),
                "suspected_deployment_id": i.suspected_deployment_id,
                "opening_check": i.opening_check,
                "closing_check": i.closing_check,
            }
            for i in incidents
        ]
    }


@router.post(
    "/projects/{project_id}/deployments",
    status_code=201,
    dependencies=[Depends(require_access_key)],
)
def record_deployment(
    project_id: str,
    payload: DeploymentCreate,
    background: BackgroundTasks,
    response: Response,
    db: DbSession,
) -> dict:
    """Record a deployment, deduplicated on project + commit_sha.

    Re-recording the same SHA returns the existing deployment with 200
    and schedules no second smoke run; a new deployment returns 201.
    """
    project = _get_project(db, project_id)
    deployed_at = payload.deployed_at
    if deployed_at is not None and deployed_at.tzinfo is None:
        deployed_at = deployed_at.replace(tzinfo=UTC)
    deployment, created = create_deployment(
        db,
        project,
        commit_sha=payload.commit_sha,
        source=payload.source,
        branch=payload.branch,
        note=payload.note,
        message=payload.message,
        deployed_at=deployed_at,
    )
    if created:
        _schedule_smoke(background, deployment.id)
    else:
        response.status_code = 200
    return deployment_dict(deployment)


@router.get("/projects/{project_id}/deployments")
def list_deployments(
    project_id: str,
    db: DbSession,
    user: OptionalUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    project = _get_visible_project(db, project_id, user)
    deployments = db.scalars(
        select(Deployment)
        .where(Deployment.project_id == project.id)
        .order_by(Deployment.created_at.desc(), Deployment.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {"deployments": [deployment_dict(d) for d in deployments]}


@router.get("/projects/{project_id}/timeline")
def get_timeline(
    project_id: str,
    db: DbSession,
    user: OptionalUser,
    range_: str = Query(default="24h", alias="range", pattern="^(1h|24h|7d|30d)$"),
) -> dict:
    """Deployment chart data in one read (additive; no frozen shape changes).

    Deployments as timeline nodes, incidents as markers, and latency as
    median/p95 buckets with cold-start marks and gaps preserved as null
    buckets. See deploywatch/timeline.py for the labelling rules.
    """
    project = _get_visible_project(db, project_id, user)
    return project_timeline(db, project, range_)


@router.get("/projects/{project_id}/deployments/{deployment_id}/changed-files")
def get_deployment_changed_files(
    project_id: str, deployment_id: str, db: DbSession, user: OptionalUser
) -> dict:
    project = _get_visible_project(db, project_id, user)
    deployment = db.get(Deployment, deployment_id)
    if deployment is None or deployment.project_id != project.id:
        raise ApiError(404, "not_found", "Deployment not found.")
    base = {
        "compare_range": {
            "base_sha": deployment.previous_sha,
            "head_sha": deployment.commit_sha,
        },
        "changed_files": [],
        "truncated": False,
    }
    if not project.github_owner or not project.github_repo:
        return {**base, "reason": "No repository is connected to this project."}
    if not deployment.previous_sha or not deployment.commit_sha:
        return {
            **base,
            "reason": "Previous deployment commit is unknown, "
            "so changed files cannot be compared.",
        }
    if deployment.previous_sha == deployment.commit_sha:
        return base
    from app.investigation.compare import CompareError, fetch_compare
    try:
        key = (
            f"compare:{project.github_owner}/{project.github_repo}:"
            f"{deployment.previous_sha}...{deployment.commit_sha}"
        )
        result = _cached(
            key,
            lambda: fetch_compare(
                project.github_owner,
                project.github_repo,
                deployment.previous_sha,
                deployment.commit_sha,
            ),
        )
    except CompareError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message) from None
    return {
        **base,
        "changed_files": result.changed_paths,
        "truncated": result.truncated,
        "status": result.status,
    }


@router.get("/projects/{project_id}/commits")
def get_project_commits(
    project_id: str,
    db: DbSession,
    user: OptionalUser,
    limit: int = Query(default=10, ge=1, le=30),
) -> dict:
    project = _get_visible_project(db, project_id, user)
    if not project.github_owner or not project.github_repo:
        return {"commits": [], "reason": "No repository is connected to this project."}
    from app.investigation.compare import CompareError, fetch_commits
    try:
        commits = _cached(
            f"commits:{project.github_owner}/{project.github_repo}:{limit}",
            lambda: fetch_commits(
                project.github_owner, project.github_repo, limit=limit
            ),
        )
    except CompareError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message) from None
    return {"commits": commits}


@router.post("/webhooks/github", status_code=202)
async def github_webhook(
    request: Request,
    background: BackgroundTasks,
    db: DbSession,
    x_github_event: str | None = Header(default=None, alias="X-GitHub-Event"),
    x_github_delivery: str | None = Header(default=None, alias="X-GitHub-Delivery"),
    x_hub_signature_256: str | None = Header(
        default=None, alias="X-Hub-Signature-256"
    ),
) -> dict:
    raw = await request.body()
    if not verify_signature(raw, x_hub_signature_256):
        raise ApiError(401, "unauthorized", "Invalid webhook signature.")
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError as exc:
        raise ApiError(422, "invalid_payload", "Webhook body must be JSON.") from exc
    if not isinstance(payload, dict):
        raise ApiError(422, "invalid_payload", "Webhook body must be a JSON object.")
    deployments, duplicate = process_webhook(
        db,
        event=x_github_event or "unknown",
        delivery_id=x_github_delivery or str(uuid.uuid4()),
        payload=payload,
    )
    for deployment in deployments:
        _schedule_smoke(background, deployment.id)
    return {"received": True, "duplicate": duplicate, "deployments": len(deployments)}


@router.post("/internal/run-due-checks", dependencies=[Depends(require_cron_secret)])
def internal_run_due_checks(db: DbSession) -> dict:
    """External cron trigger: due monitor checks + durable smoke sweep.

    Due checks run FIRST: they drive monitor state and incidents, and
    the sweep (batch of deployments, each with retry delays and up to
    the per-check timeout) could otherwise delay or, if the trigger
    client times out, effectively skip a whole checking cycle — a new
    down website then stays unchecked and no incident opens. The
    sweep still runs in the same trigger, after the checks; a sweep
    failure must not mask the completed check results. The response
    keeps the frozen contract shape exactly; sweep counts are
    internal for now.
    """
    result = run_due_checks(db)
    try:
        sweep_pending_smoke(db)
    except Exception:  # noqa: BLE001 - sweep is rescue work; checks already committed
        db.rollback()
    return result
