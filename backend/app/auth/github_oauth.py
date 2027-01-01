"""One-click GitHub setup via a GitHub OAuth App.

Flow: signed-in user clicks Connect GitHub -> GitHub authorize
(scope admin:repo_hook + read:user only, no code-read scope) ->
callback exchanges the code and stores the access token encrypted
on the user row (never plaintext, never sent to the browser), so
the connection persists across logins until the user disconnects
(POST /me/github/disconnect revokes at GitHub and clears it). The
user picks a repo + website URL and POST /me/github/setup creates
project + monitor, imports the repo for Code Maps, and auto-creates
the webhook, reusing the stored token with no re-authorize.

Fails closed with 503 until GITHUB_OAUTH_CLIENT_ID and
GITHUB_OAUTH_CLIENT_SECRET are set in the environment.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import require_auth_configured, require_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.ssrf import UnsafeUrlError, validate_public_url
from app.core.token_crypto import decrypt_token, encrypt_token
from app.deploywatch.models import Monitor, Project, User

router = APIRouter(tags=["github-oauth"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(require_current_user)]

_STATE_TTL = 600
_SESSION_TTL = 600
# session_id -> {user_id, token, repos, exp}; memory only by design.
_sessions: dict[str, dict] = {}


def _configured() -> tuple[str, str]:
    cid, secret = settings.github_oauth_client_id, settings.github_oauth_client_secret
    if not cid or not secret:
        raise ApiError(
            503,
            "github_oauth_not_configured",
            "One-click GitHub setup is not enabled on this deployment yet.",
        )
    return cid, secret


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _sign_state(user_id: str) -> str:
    secret = require_auth_configured()
    payload = _b64(json.dumps(
        {"sub": user_id, "exp": int(time.time()) + _STATE_TTL,
         "nonce": secrets.token_urlsafe(12)}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def _verify_state(state: str) -> str:
    secret = require_auth_configured()
    try:
        payload, sig = state.split(".", 1)
        expected = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise ValueError
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if data["exp"] <= time.time() or not data["sub"]:
            raise ValueError
        return data["sub"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ApiError(400, "invalid_state", "GitHub sign-in expired. Please retry.") from exc


def _github(method: str, url: str, token: str | None = None, **kw) -> httpx.Response:
    headers = {"Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        return httpx.request(method, url, headers=headers, timeout=20, **kw)
    except httpx.HTTPError as exc:
        raise ApiError(502, "github_unreachable", "GitHub could not be reached. Please retry.") from exc


@router.get("/auth/github/status")
def github_status() -> dict:
    return {"configured": bool(settings.github_oauth_client_id
                                 and settings.github_oauth_client_secret)}


@router.post("/auth/github/start")
def github_start(user: CurrentUser, request: Request) -> dict:
    cid, _ = _configured()
    params = urlencode({
        "client_id": cid,
        "redirect_uri": f"{str(request.base_url).rstrip('/')}/auth/github/callback",
        "scope": "admin:repo_hook read:user",
        "state": _sign_state(user.id),
    })
    return {"authorize_url": f"https://github.com/login/oauth/authorize?{params}"}


@router.get("/auth/github/callback")
def github_callback(code: str, state: str, request: Request,
                    db: DbSession) -> RedirectResponse:
    cid, secret = _configured()
    user_id = _verify_state(state)
    resp = _github("POST", "https://github.com/login/oauth/access_token", json={
        "client_id": cid, "client_secret": secret, "code": code,
        "redirect_uri": f"{str(request.base_url).rstrip('/')}/auth/github/callback",
    })
    token = resp.json().get("access_token") if resp.status_code == 200 else None
    if not token:
        raise ApiError(400, "github_oauth_failed", "GitHub sign-in failed. Please retry.")
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(400, "invalid_state", "GitHub sign-in expired. Please retry.")
    me = _github("GET", "https://api.github.com/user", token=token)
    login = me.json().get("login") if me.status_code == 200 else None
    user.github_token_encrypted = encrypt_token(token)
    user.github_login = login
    user.github_connected_at = datetime.now(UTC)
    db.commit()
    frontend = settings.frontend_url.rstrip("/")
    return RedirectResponse(f"{frontend}/#/account?github=connected", status_code=302)


def _stored_token(user: User, db: Session) -> str:
    """Decrypt the persistent token; clear + honest error if unusable."""
    if not user.github_token_encrypted:
        raise ApiError(400, "github_not_connected",
                       "GitHub is not connected. Click Connect GitHub first.")
    token = decrypt_token(user.github_token_encrypted)
    if not token:
        _clear_connection(user, db)
        raise ApiError(400, "github_reconnect_needed",
                       "GitHub connection could not be read. Please reconnect GitHub.")
    return token


def _clear_connection(user: User, db: Session) -> None:
    user.github_token_encrypted = None
    user.github_login = None
    user.github_connected_at = None
    db.commit()


def _fetch_repos(token: str) -> list[dict]:
    resp = _github(
        "GET",
        "https://api.github.com/user/repos?per_page=100&sort=updated"
        "&affiliation=owner,collaborator,organization_member",
        token=token,
    )
    if resp.status_code == 401:
        raise ApiError(400, "github_reconnect_needed",
                       "GitHub access was revoked. Please reconnect GitHub.")
    repos = []
    if resp.status_code == 200:
        for repo in resp.json():
            if repo.get("permissions", {}).get("admin"):
                repos.append({
                    "full_name": repo["full_name"],
                    "html_url": repo["html_url"],
                    "private": bool(repo.get("private")),
                    "homepage": repo.get("homepage") or "",
                })
    return repos


@router.get("/me/github/status")
def github_connection_status(user: CurrentUser) -> dict:
    return {"connected": bool(user.github_token_encrypted),
            "login": user.github_login if user.github_token_encrypted else None}


@router.post("/me/github/disconnect")
def github_disconnect(user: CurrentUser, db: DbSession) -> dict:
    token = (decrypt_token(user.github_token_encrypted)
             if user.github_token_encrypted else None)
    if token:
        # Best-effort revoke at GitHub; local clear happens regardless.
        try:
            cid, secret = _configured()
            _github("DELETE", f"https://api.github.com/applications/{cid}/grant",
                    json={"access_token": token},
                    auth=(cid, secret))
        except ApiError:
            pass
    _clear_connection(user, db)
    return {"connected": False, "login": None}


def _session(session_id: str, user: User) -> dict:
    entry = _sessions.get(session_id)
    if not entry or entry["exp"] <= time.time() or entry["user_id"] != user.id:
        _sessions.pop(session_id, None)
        raise ApiError(400, "github_session_expired",
                       "GitHub connection expired. Click Connect GitHub again.")
    return entry


@router.get("/me/github/repos")
def github_repos(user: CurrentUser, db: DbSession,
                 session_id: str | None = None) -> dict:
    if session_id and session_id != "connected":
        return {"repos": _session(session_id, user)["repos"]}
    token = _stored_token(user, db)
    try:
        return {"repos": _fetch_repos(token)}
    except ApiError as exc:
        if exc.code == "github_reconnect_needed":
            _clear_connection(user, db)
        raise


class GitHubSetup(BaseModel):
    session_id: str | None = None
    repo_full_name: str = Field(min_length=3, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=500)


def _ensure_webhook(token: str, full_name: str, payload_url: str) -> str:
    """Create the DeployWatch webhook unless one already points here."""
    hooks = _github("GET", f"https://api.github.com/repos/{full_name}/hooks", token=token)
    if hooks.status_code == 200:
        for hook in hooks.json():
            if hook.get("config", {}).get("url") == payload_url:
                return "existing"
    created = _github("POST", f"https://api.github.com/repos/{full_name}/hooks",
                      token=token, json={
                          "name": "web", "active": True,
                          "events": ["push", "deployment_status"],
                          "config": {"url": payload_url, "content_type": "json",
                                     "secret": settings.github_webhook_secret or "",
                                     "insecure_ssl": "0"},
                      })
    if created.status_code not in (200, 201):
        raise ApiError(502, "webhook_create_failed",
                       "Project created, but GitHub refused the webhook. "
                       "Check you are an admin of this repository, then retry setup.")
    return "created"


@router.post("/me/github/setup", status_code=201)
def github_setup(payload: GitHubSetup, user: CurrentUser,
                 db: DbSession, request: Request) -> dict:
    _configured()
    if payload.session_id and payload.session_id != "connected":
        entry = _session(payload.session_id, user)
        token, repos = entry["token"], entry["repos"]
    else:
        token = _stored_token(user, db)
        try:
            repos = _fetch_repos(token)
        except ApiError as exc:
            if exc.code == "github_reconnect_needed":
                _clear_connection(user, db)
            raise
    repo = next((r for r in repos
                 if r["full_name"] == payload.repo_full_name), None)
    if repo is None:
        raise ApiError(422, "repo_not_available",
                       "That repository is not in your GitHub list (admin access needed).")
    url = payload.url.strip().rstrip("/")
    try:
        validate_public_url(url)
    except (UnsafeUrlError, ValueError) as exc:
        raise ApiError(422, "unsafe_url", str(exc) or "URL is not valid.") from exc

    from app.auth.routes import (
        USER_PROJECT_LIMIT,
        _check_repo_import_budget,
        _my_project_dict,
        _normalized_url,
        repository_importer,
    )

    mine = list(db.scalars(select(Project).where(Project.owner_id == user.id)).all())
    if len(mine) >= USER_PROJECT_LIMIT:
        raise ApiError(409, "project_limit_reached",
                       f"Free accounts can monitor up to {USER_PROJECT_LIMIT} sites; "
                       "delete one before adding another.")
    if any(_normalized_url(p.production_url) == _normalized_url(url) for p in mine):
        raise ApiError(409, "duplicate_project", "You already monitor this URL.")

    _check_repo_import_budget(user.id)
    imported = repository_importer().import_github_url(repo["html_url"])
    project = Project(
        name=payload.name.strip(), owner_id=user.id,
        github_owner=imported.github_owner, github_repo=imported.github_repo,
        repository_id=imported.repository_id, production_url=url,
        imported_commit_sha=imported.imported_commit_sha,
    )
    db.add(project)
    db.add(Monitor(project=project, name=payload.name.strip(), url=url,
                   expected_status=200, keyword=None))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "duplicate_project", "You already monitor this URL.") from exc
    db.refresh(project)

    payload_url = f"{str(request.base_url).rstrip('/')}/webhooks/github"
    webhook_status = _ensure_webhook(token, repo["full_name"], payload_url)
    if payload.session_id:
        _sessions.pop(payload.session_id, None)  # legacy session only; persistent token stays
    body = _my_project_dict(db, project)
    body["webhook"] = webhook_status
    return body
