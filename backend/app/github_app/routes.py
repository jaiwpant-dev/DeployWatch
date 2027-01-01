"""One-click GitHub connect endpoints.

Flow: signed-in user opens the install URL from ``GET
/me/github/status`` -> installs the GitHub App on chosen repositories
-> GitHub redirects to ``GET /github/setup`` with a signed state ->
the installation is linked to that user -> ``GET
/me/github/repositories`` lists what they granted -> ``POST
/me/github/connect`` creates the project + monitor in one step.
Push/deployment_status webhooks then arrive automatically at the
existing signed ``/webhooks/github`` endpoint; the user never copies
a webhook secret.

Everything fails closed with 503 until the GitHub App environment
variables are set (docs/GITHUB-APP-SETUP.md), so merging this before
the app exists changes nothing for current users.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.routes import USER_PROJECT_LIMIT, _my_project_dict, _normalized_url
from app.core.auth import require_auth_configured, require_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.ssrf import UnsafeUrlError, validate_public_url
from app.deploywatch.models import Monitor, Project, User
from app.deploywatch.routes import monitor_dict
from app.engine.errors import RepositoryImportError
from app.engine.importer import GitHubEngineImporter
from app.github_app.client import (
    GitHubAppClient,
    github_app_configured,
    install_url,
    require_github_app_configured,
    verify_state,
)

router = APIRouter(tags=["github-app"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(require_current_user)]

# Module-level seams so tests can substitute fakes (no network).
github_client = GitHubAppClient()
repository_importer = GitHubEngineImporter


class GitHubConnect(BaseModel):
    full_name: str = Field(min_length=3, max_length=201)
    production_url: str = Field(min_length=4, max_length=500)
    name: str | None = Field(default=None, max_length=200)


def _status(user: User) -> dict:
    configured = github_app_configured()
    return {
        "configured": configured,
        "connected": user.github_installation_id is not None,
        "github_login": user.github_login,
        "install_url": install_url(user.id) if configured else None,
    }


@router.get("/me/github/status")
def github_status(user: CurrentUser) -> dict:
    require_auth_configured()
    return _status(user)


@router.get("/github/setup")
def github_setup(
    db: DbSession,
    installation_id: Annotated[int | None, Query()] = None,
    setup_action: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """GitHub App setup redirect target (browser navigation, no auth
    header — the signed state identifies the user who started)."""
    frontend = (settings.frontend_url or "https://deploy-watch-opal.vercel.app")
    target = f"{frontend.rstrip('/')}/#/account"
    # Organization installs may need admin approval first; GitHub
    # sends setup_action=request with no usable installation yet.
    if setup_action == "request" or installation_id is None:
        return RedirectResponse(target, status_code=302)
    require_github_app_configured()
    user_id = verify_state(state)
    if user_id is None:
        return RedirectResponse(target, status_code=302)
    user = db.get(User, user_id)
    if user is None:
        return RedirectResponse(target, status_code=302)
    installation = github_client.get_installation(installation_id)
    # The installation must belong to this app, not some other app a
    # crafted setup URL points at.
    if str(installation.get("app_id")) != str(settings.github_app_id):
        return RedirectResponse(target, status_code=302)
    other = db.scalar(
        select(User).where(
            User.github_installation_id == installation_id, User.id != user.id
        )
    )
    if other is not None:
        return RedirectResponse(target, status_code=302)
    user.github_installation_id = installation_id
    account = installation.get("account") or {}
    user.github_login = account.get("login")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
    return RedirectResponse(target, status_code=302)


@router.post("/me/github/disconnect")
def github_disconnect(user: CurrentUser, db: DbSession) -> dict:
    """Unlink locally; uninstalling the app itself happens on GitHub."""
    require_auth_configured()
    user.github_installation_id = None
    user.github_login = None
    db.commit()
    return _status(user)


def _require_installation(user: User) -> int:
    require_github_app_configured()
    if user.github_installation_id is None:
        raise ApiError(
            409,
            "github_not_connected",
            "Connect GitHub first, then choose a repository.",
        )
    return user.github_installation_id


def _repository_dict(repo: dict) -> dict:
    return {
        "full_name": repo.get("full_name"),
        "private": bool(repo.get("private")),
        "default_branch": repo.get("default_branch"),
        "html_url": repo.get("html_url"),
        "homepage": repo.get("homepage") or None,
    }


@router.get("/me/github/repositories")
def github_repositories(user: CurrentUser) -> dict:
    require_auth_configured()
    installation_id = _require_installation(user)
    repositories = github_client.list_repositories(installation_id)
    return {"repositories": [_repository_dict(repo) for repo in repositories]}


@router.post("/me/github/connect", status_code=201)
def github_connect(
    payload: GitHubConnect, user: CurrentUser, db: DbSession
) -> dict:
    """Create project + monitor for a granted repository in one step.

    The repository must be in the user's installation list (never
    trust the client-supplied name alone). Webhooks for it arrive
    automatically through the app. The code-map snapshot import is
    best-effort for public repositories; a private repository still
    gets monitoring + deployment webhooks, with the import honestly
    reported as not done instead of failing the whole connect.
    """
    require_auth_configured()
    installation_id = _require_installation(user)
    granted = {
        (repo.get("full_name") or "").lower(): repo
        for repo in github_client.list_repositories(installation_id)
    }
    repo = granted.get(payload.full_name.strip().lower())
    if repo is None:
        raise ApiError(
            422,
            "repository_not_granted",
            "That repository is not in your GitHub installation. "
            "Add it to the DeployWatch app on GitHub, then retry.",
        )
    owner, _, repo_name = (repo.get("full_name") or "").partition("/")

    url = payload.production_url.strip().rstrip("/")
    try:
        validate_public_url(url)
        normalized = _normalized_url(url)
    except (UnsafeUrlError, ValueError) as exc:
        raise ApiError(422, "unsafe_url", str(exc) or "URL is not valid.") from exc

    db.scalar(select(User).where(User.id == user.id).with_for_update())
    mine = list(db.scalars(select(Project).where(Project.owner_id == user.id)).all())
    if len(mine) >= USER_PROJECT_LIMIT:
        raise ApiError(
            409,
            "project_limit_reached",
            f"Free accounts can monitor up to {USER_PROJECT_LIMIT} sites; "
            "delete one before adding another.",
        )
    if any(_normalized_url(project.production_url) == normalized for project in mine):
        raise ApiError(409, "duplicate_project", "You already monitor this URL.")
    if any(
        (project.github_owner or "").lower() == owner.lower()
        and (project.github_repo or "").lower() == repo_name.lower()
        for project in mine
    ):
        raise ApiError(
            409, "duplicate_project", "You already monitor this repository."
        )

    imported = None
    code_map_imported = False
    if not repo.get("private"):
        try:
            imported = repository_importer().import_repository(owner, repo_name)
            code_map_imported = True
        except RepositoryImportError:
            imported = None  # monitoring + webhooks still connect

    name = (payload.name or "").strip() or repo_name
    project = Project(
        name=name[:200],
        owner_id=user.id,
        github_owner=owner,
        github_repo=repo_name,
        repository_id=imported.repository_id if imported else None,
        production_url=url,
        imported_commit_sha=imported.imported_commit_sha if imported else None,
    )
    monitor = Monitor(
        project=project, name=name[:200], url=url, expected_status=200, keyword=None
    )
    db.add(project)
    db.add(monitor)
    try:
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
    body["code_map_imported"] = code_map_imported
    body["webhook"] = "automatic via GitHub App"
    return body
