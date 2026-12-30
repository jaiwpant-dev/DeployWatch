"""GitHub webhook handling: verify, store, deduplicate, then process.

Contract (docs/API-CONTRACT.md): HMAC-SHA256 signature
(X-Hub-Signature-256) verified over the raw body, deduplicated on
X-GitHub-Delivery, event stored before processing, responds
202 {"received": true}; invalid signature -> 401.

When GITHUB_WEBHOOK_SECRET is unset (local development only) unsigned
deliveries are accepted; a deployed instance must set the secret, after
which unsigned or badly signed deliveries are rejected.

Processed events:
- push to the repository's default branch -> deployment (source webhook)
- deployment_status with state "success" for a production environment
  -> deployment (source webhook)
Everything else is stored and acknowledged without creating a deployment.
A push and a deployment_status success for the same commit deduplicate
to one deployment (project + commit_sha); the second delivery creates
nothing and schedules no second smoke run.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.deploywatch.deployments import create_deployment
from app.deploywatch.models import Deployment, Project, WebhookEvent

_ZERO_SHA = "0" * 40


def verify_signature(raw_body: bytes, signature_header: str | None) -> bool:
    secret = settings.github_webhook_secret
    if not secret:
        return True  # local development only; see module docstring
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header.removeprefix("sha256="), expected)


def _matching_projects(db: Session, payload: dict) -> list[Project]:
    repo = payload.get("repository") or {}
    owner = ((repo.get("owner") or {}).get("login") or "").strip()
    name = (repo.get("name") or "").strip()
    if not owner or not name:
        full = (repo.get("full_name") or "").strip()
        if "/" in full:
            owner, name = full.split("/", 1)
    if not owner or not name:
        return []
    return list(
        db.scalars(
            select(Project).where(
                func.lower(Project.github_owner) == owner.lower(),
                func.lower(Project.github_repo) == name.lower(),
            )
        ).all()
    )


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _push_deployment(payload: dict) -> dict | None:
    if payload.get("deleted"):
        return None
    ref = payload.get("ref") or ""
    branch = ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else None
    if branch is None:
        return None
    default_branch = (payload.get("repository") or {}).get("default_branch")
    if default_branch and branch != default_branch:
        return None  # production deploys track the default branch
    sha = (payload.get("after") or "").strip().lower()
    if not sha or sha == _ZERO_SHA:
        return None
    head = payload.get("head_commit") or {}
    return {
        "commit_sha": sha,
        "branch": branch,
        "message": (head.get("message") or None),
        "deployed_at": _parse_time(head.get("timestamp")),
    }


def _deployment_status_deployment(payload: dict) -> dict | None:
    status = payload.get("deployment_status") or {}
    if (status.get("state") or "").lower() != "success":
        return None
    deployment = payload.get("deployment") or {}
    environment = (deployment.get("environment") or "").strip().lower()
    if environment and environment not in ("production", "prod"):
        return None  # preview/staging deploys do not smoke production
    sha = (deployment.get("sha") or "").strip().lower()
    if not sha or sha == _ZERO_SHA:
        return None
    ref = deployment.get("ref") or ""
    return {
        "commit_sha": sha,
        "branch": ref.removeprefix("refs/heads/") or None,
        "message": deployment.get("description") or None,
        "deployed_at": _parse_time(status.get("updated_at") or status.get("created_at")),
    }


def process_webhook(
    db: Session, event: str, delivery_id: str, payload: dict
) -> tuple[list[Deployment], bool]:
    """Store-then-process one delivery. Returns (deployments, duplicate)."""
    existing = db.scalar(
        select(WebhookEvent).where(WebhookEvent.delivery_id == delivery_id)
    )
    if existing is not None:
        return [], True
    record = WebhookEvent(delivery_id=delivery_id, event=event, payload=payload)
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        # Concurrent duplicate delivery won the unique constraint:
        # acknowledge as duplicate instead of 500 (report L5).
        db.rollback()
        return [], True  # stored before processing, per contract

    spec = None
    if event == "push":
        spec = _push_deployment(payload)
    elif event == "deployment_status":
        spec = _deployment_status_deployment(payload)

    deployments: list[Deployment] = []
    if spec is not None:
        for project in _matching_projects(db, payload):
            deployment, created = create_deployment(
                db, project, source="webhook", **spec
            )
            if created:
                deployments.append(deployment)
    record.processed_at = datetime.now(UTC)
    if spec is None:
        record.result = "ignored"
    elif deployments:
        record.result = f"created {len(deployments)} deployment(s)"
    else:
        record.result = "duplicate deployment (already recorded)"
    db.commit()
    return deployments, False
