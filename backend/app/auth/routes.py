"""User account endpoints: register, login, and add-own-URL projects.

- ``POST /auth/register`` / ``POST /auth/login`` -> bearer token.
- ``GET /auth/me`` (alias ``GET /me``) -> the current user.
- ``POST /me/projects`` {name, url} -> creates a URL-only project
  (``owner_id`` set, GitHub fields null) plus its monitor atomically.
- ``GET /me/projects`` -> only the caller's projects, with health.
- ``PATCH /me/projects/{id}`` {name?, url?} -> owner-only edit.
- ``DELETE /me/projects/{id}`` -> owner-only delete (404 for demo or
  other users' projects, so ownership is never leaked or bypassed).
- ``POST /me/projects/{id}/deployments`` -> owner records a deployment
  of their own website (the access-key route stays admin/demo only);
  without it a user project could never have a suspected deployment
  for failure investigation to compare.

Everything here fails closed with 503 until DEPLOYWATCH_AUTH_SECRET
is configured (see app/core/auth.py). Public reads and the access-key
admin paths are untouched: demo (owner-null) projects stay publicly
readable (view-only) and admin-managed exactly as before. User-added
websites are private: they never appear in public reads and are only
visible to their owner with a valid bearer token.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import UTC
from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import (
    hash_password,
    issue_token,
    require_auth_configured,
    require_current_user,
    verify_dummy_password,
    verify_password,
)
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.ssrf import UnsafeUrlError, validate_public_url
from app.deploywatch.deployments import create_deployment, smoke_in_background
from app.deploywatch.models import Monitor, Project, User
from app.deploywatch.routes import (
    delete_project_cascade,
    monitor_dict,
    project_dict,
)
from app.deploywatch.schemas import (
    AuthLogin,
    AuthRegister,
    DeploymentCreate,
    MyProjectCreate,
    MyProjectUpdate,
    RepositoryConnect,
    iso,
)
from app.deploywatch.services import deployment_dict, project_health
from app.engine.importer import GitHubEngineImporter

router = APIRouter(tags=["auth"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(require_current_user)]

# Phase 1 free-tier guardrail: each user project adds a monitor the
# 5-minute checker must fetch, so accounts are capped. Demo/admin
# projects do not count against anyone.
USER_PROJECT_LIMIT = 3

# Failed-login throttle per account email: credential stuffing
# against one account slows to a crawl, while other accounts are
# unaffected. Keyed by email only because the client IP seen behind
# the hosting proxy rotates between requests (live-verified: an
# IP-keyed bucket never filled), which made the limit a no-op in
# production. Trade-off: an attacker can lock an account for the
# 15-minute window; that is preferable to unlimited guessing.
# In-process state matches the single-instance free-tier
# deployment (same assumption as the write rate limit in main.py).
_LOGIN_FAILURE_LIMIT = 5
_LOGIN_FAILURE_WINDOW_SECONDS = 900.0
_login_failures: dict[tuple[str, str], deque] = defaultdict(deque)


def _user_dict(user: User) -> dict:
    return {"id": user.id, "email": user.email, "created_at": iso(user.created_at)}


def _auth_response(user: User) -> dict:
    token, expires_in = issue_token(user.id, user.email, user.token_version or 0)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": _user_dict(user),
    }


def _login_throttle_key(request: Request, email: str) -> tuple[str, str]:
    # Email only: proxy client IPs rotate per request in production.
    return ("account", email.strip().lower())


def _check_login_throttle(key: tuple[str, str]) -> None:
    now = time.monotonic()
    if len(_login_failures) > 5_000:
        stale = [
            stale_key
            for stale_key, bucket in _login_failures.items()
            if not bucket or now - bucket[-1] > _LOGIN_FAILURE_WINDOW_SECONDS
        ]
        for stale_key in stale:
            del _login_failures[stale_key]
    bucket = _login_failures[key]
    while bucket and now - bucket[0] > _LOGIN_FAILURE_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= _LOGIN_FAILURE_LIMIT:
        retry_after = max(1, int(_LOGIN_FAILURE_WINDOW_SECONDS - (now - bucket[0])) + 1)
        raise ApiError(
            429,
            "rate_limited",
            "Too many failed login attempts. Try again in 15 minutes.",
            headers={"Retry-After": str(retry_after)},
        )


@router.post("/auth/register", status_code=201)
def register(payload: AuthRegister, db: DbSession) -> dict:
    require_auth_configured()
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise ApiError(
            409, "email_taken", "An account with this email already exists."
        )
    user = User(email=payload.email, password_hash=hash_password(payload.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:  # concurrent register of same email
        db.rollback()
        raise ApiError(
            409, "email_taken", "An account with this email already exists."
        ) from exc
    db.refresh(user)
    return _auth_response(user)


@router.post("/auth/login")
def login(payload: AuthLogin, request: Request, db: DbSession) -> dict:
    require_auth_configured()
    key = _login_throttle_key(request, payload.email)
    _check_login_throttle(key)
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None:
        # Same scrypt cost as a real verify: timing must not reveal
        # whether the email is registered. Message is identical too.
        verify_dummy_password(payload.password)
        _login_failures[key].append(time.monotonic())
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect.")
    if not verify_password(payload.password, user.password_hash):
        _login_failures[key].append(time.monotonic())
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect.")
    _login_failures.pop(key, None)
    return _auth_response(user)


@router.post("/auth/logout")
def logout(user: CurrentUser, db: DbSession) -> dict:
    """Revoke every outstanding token for this user (server-side)."""
    user.token_version = (user.token_version or 0) + 1
    db.commit()
    return {"ok": True}


@router.get("/auth/me")
@router.get("/me")
def me(user: CurrentUser) -> dict:
    return {"user": _user_dict(user)}


def _normalized_url(url: str) -> str:
    """Canonical form for per-user duplicate detection.

    Scheme/host are case-insensitive and default ports carry no
    meaning; path/query keep their case. A trailing slash on the
    path is ignored so https://example.com and https://example.com/
    are the same site.
    """
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if (scheme, port) in (("http", 80), ("https", 443)):
        port = None
    authority = f"{host}:{port}" if port else host
    path = parsed.path.rstrip("/")
    normalized = f"{scheme}://{authority}{path}"
    if parsed.query:
        normalized = f"{normalized}?{parsed.query}"
    return normalized


def _my_project_dict(db: Session, project: Project) -> dict:
    body = project_dict(project)
    # Owner identity is only ever returned to the owner themself.
    body["owner_id"] = project.owner_id
    body["health"] = project_health(db, project)
    monitors = db.scalars(
        select(Monitor)
        .where(Monitor.project_id == project.id)
        .order_by(Monitor.created_at)
    ).all()
    body["monitors"] = [monitor_dict(monitor) for monitor in monitors]
    return body


@router.post("/me/projects", status_code=201)
def create_my_project(payload: MyProjectCreate, user: CurrentUser, db: DbSession) -> dict:
    url = payload.url.strip().rstrip("/")
    # Same SSRF guard the checker/monitor paths use: only public
    # http/https targets, DNS-resolved, no private/loopback hosts.
    try:
        validate_public_url(url)
        normalized = _normalized_url(url)
    except (UnsafeUrlError, ValueError) as exc:
        # ValueError: urlparse rejects malformed hosts/ports that the
        # SSRF guard does not itself inspect (e.g. port 99999).
        raise ApiError(422, "unsafe_url", str(exc) or "URL is not valid.") from exc

    # Lock the user row (Postgres) so concurrent creates cannot both
    # slip past the limit/duplicate checks; SQLite ignores FOR UPDATE
    # and is single-writer locally anyway.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    mine = list(
        db.scalars(select(Project).where(Project.owner_id == user.id)).all()
    )
    if len(mine) >= USER_PROJECT_LIMIT:
        raise ApiError(
            409,
            "project_limit_reached",
            f"Free accounts can monitor up to {USER_PROJECT_LIMIT} sites; "
            "delete one before adding another.",
        )
    if any(_normalized_url(project.production_url) == normalized for project in mine):
        raise ApiError(
            409, "duplicate_project", "You already monitor this URL."
        )

    imported = None
    if payload.github_url:
        _check_repo_import_budget(user.id)
        imported = repository_importer().import_github_url(
            payload.github_url
        )
    project = Project(
        name=payload.name,
        owner_id=user.id,
        github_owner=imported.github_owner if imported else None,
        github_repo=imported.github_repo if imported else None,
        repository_id=imported.repository_id if imported else None,
        production_url=url,
        imported_commit_sha=(
            imported.imported_commit_sha if imported else None
        ),
    )
    monitor = Monitor(
        project=project,
        name=payload.name,
        url=url,
        expected_status=200,
        keyword=None,
    )
    db.add(project)
    db.add(monitor)
    try:
        # One commit: the project and its monitor appear together or
        # not at all, so the checker never sees a monitor-less shell
        # and the dashboard never shows a project that is not checked.
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(
            409, "duplicate_project", "You already monitor this URL."
        ) from exc
    db.refresh(project)
    db.refresh(monitor)
    body = _my_project_dict(db, project)
    body["monitor"] = monitor_dict(monitor)
    return body


@router.get("/me/projects")
def list_my_projects(user: CurrentUser, db: DbSession) -> dict:
    projects = db.scalars(
        select(Project)
        .where(Project.owner_id == user.id)
        .order_by(Project.created_at)
    ).all()
    return {
        "projects": [_my_project_dict(db, project) for project in projects],
        "limit": USER_PROJECT_LIMIT,
    }


@router.patch("/me/projects/{project_id}")
def update_my_project(
    project_id: str, payload: MyProjectUpdate, user: CurrentUser, db: DbSession
) -> dict:
    project = db.scalar(
        select(Project).where(
            Project.id == project_id, Project.owner_id == user.id
        )
    )
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    monitors = db.scalars(
        select(Monitor).where(Monitor.project_id == project.id)
        .order_by(Monitor.created_at)
    ).all()
    if payload.url is not None:
        url = payload.url.strip().rstrip("/")
        try:
            validate_public_url(url)
            normalized = _normalized_url(url)
        except (UnsafeUrlError, ValueError) as exc:
            raise ApiError(422, "unsafe_url", str(exc) or "URL is not valid.") from exc
        mine = db.scalars(
            select(Project).where(
                Project.owner_id == user.id, Project.id != project.id
            )
        ).all()
        if any(_normalized_url(p.production_url) == normalized for p in mine):
            raise ApiError(409, "duplicate_project", "You already monitor this URL.")
        if _normalized_url(project.production_url) != normalized:
            project.production_url = url
            for monitor in monitors:
                monitor.url = url
                # New target: old verdict must not carry over.
                monitor.current_state = "unknown"
                monitor.last_checked_at = None
                monitor.consecutive_failures = 0
                monitor.consecutive_successes = 0
    if payload.name is not None:
        project.name = payload.name
        for monitor in monitors:
            monitor.name = payload.name
    db.commit()
    db.refresh(project)
    return _my_project_dict(db, project)


@router.delete("/me/projects/{project_id}")
def delete_my_project(project_id: str, user: CurrentUser, db: DbSession) -> dict:
    project = db.scalar(
        select(Project).where(
            Project.id == project_id, Project.owner_id == user.id
        )
    )
    if project is None:
        # Demo (owner-null) and other users' projects are equally
        # "not found" here: owners can only ever delete their own.
        raise ApiError(404, "not_found", "Project not found.")
    counts = delete_project_cascade(db, project)
    return {"deleted": project_id, "removed": counts}



# Module-level seam so tests can substitute a fake importer.
repository_importer = GitHubEngineImporter

# Repository import downloads a whole public repo ZIP, so it gets a
# small per-user budget on top of the generic /me write limit:
# enough to connect/retry a few repos, not a bulk downloader.
_REPO_IMPORT_LIMIT = 6
_REPO_IMPORT_WINDOW_SECONDS = 600.0
_repo_imports: dict[str, deque] = defaultdict(deque)


def _check_repo_import_budget(user_id: str) -> None:
    now = time.monotonic()
    bucket = _repo_imports[user_id]
    while bucket and now - bucket[0] > _REPO_IMPORT_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= _REPO_IMPORT_LIMIT:
        retry_after = max(
            1, int(_REPO_IMPORT_WINDOW_SECONDS - (now - bucket[0])) + 1
        )
        raise ApiError(
            429,
            "rate_limited",
            "Too many repository imports; retry in a few minutes.",
            headers={"Retry-After": str(retry_after)},
        )
    bucket.append(now)


@router.post("/me/projects/{project_id}/repository")
def connect_my_repository(
    project_id: str, payload: RepositoryConnect, user: CurrentUser, db: DbSession
) -> dict:
    """Import a GitHub repo and connect it to the caller's project.

    Owner-only: demo and other users' projects answer 404. The
    imported snapshot then powers the CodeSense dependency map and
    search for this project, visible only to the owner (enforced in
    the engine map/search routes).
    """
    project = db.scalar(
        select(Project).where(
            Project.id == project_id, Project.owner_id == user.id
        )
    )
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    _check_repo_import_budget(user.id)
    result = repository_importer().import_github_url(payload.github_url.strip())
    project.github_owner = result.github_owner
    project.github_repo = result.github_repo
    project.repository_id = result.repository_id
    project.imported_commit_sha = result.imported_commit_sha
    db.commit()
    db.refresh(project)
    body = _my_project_dict(db, project)
    body["file_count"] = result.file_count
    return body


@router.post("/me/projects/{project_id}/deployments", status_code=201)
def record_my_deployment(
    project_id: str,
    payload: DeploymentCreate,
    background: BackgroundTasks,
    response: Response,
    user: CurrentUser,
    db: DbSession,
) -> dict:
    """Record a deployment of the caller's own website.

    Owner-only (demo/other users' projects answer 404, like every
    /me route). Same dedup + smoke behaviour as the access-key
    route: re-recording the same SHA returns the existing
    deployment with 200 and schedules no second smoke run. The
    source is forced to "manual" — a user cannot forge webhook
    provenance for their deployment record.
    """
    project = db.scalar(
        select(Project).where(
            Project.id == project_id, Project.owner_id == user.id
        )
    )
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    deployed_at = payload.deployed_at
    if deployed_at is not None and deployed_at.tzinfo is None:
        deployed_at = deployed_at.replace(tzinfo=UTC)
    deployment, created = create_deployment(
        db,
        project,
        commit_sha=payload.commit_sha,
        source="manual",
        branch=payload.branch,
        note=payload.note,
        message=payload.message,
        deployed_at=deployed_at,
    )
    if created:
        background.add_task(smoke_in_background, deployment.id)
    else:
        response.status_code = 200
    return deployment_dict(deployment)
