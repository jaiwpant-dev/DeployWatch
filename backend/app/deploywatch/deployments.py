"""Deployment recording and post-deployment smoke checks.

Smoke-check timing rule (decided before Phase 2, recorded in
docs/DECISIONS.md): a push webhook does not mean the new deployment is
live yet. Smoke checks therefore wait an initial delay (default 60s),
then run every monitor of the project; a failed attempt is retried up to
a bounded number of attempts (default 3 total) spaced by a retry delay
(default 30s) before the deployment is marked smoke-failed. A slow pass
(cold start) still counts as a pass. Only a smoke failure after all
attempts is the definite red on the deployment chart; an incident that
merely follows a deployment stays "suspected".

Execution is a FastAPI background task in the same process for the MVP:
the recording request returns immediately with smoke_status "pending".
Honest limitation: if the process restarts or sleeps through the delay
window, the smoke run is lost and the deployment stays "pending" until a
later slice adds a durable worker/sweep. Smoke checks are recorded as
checks against the deployment but do not drive the incident state
machine and do not touch monitor state (current_state, last_checked_at,
consecutive counters): a smoke failure against a deployment that may not
be live yet must not show the dashboard "down". The regular checker
governs monitor state and incidents.

Deployments are deduplicated on project + commit_sha: a push webhook and
a deployment_status success for the same commit (or a manual re-record)
are one deployment, one timeline node, one smoke run. previous_sha
chains by record creation order (created_at), never by deployed_at —
head-commit timestamps can arrive out of order and would invert the
chain investigation compare_range depends on.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import SessionLocal
from app.deploywatch.checker import run_monitor_check
from app.deploywatch.models import Check, Deployment, Monitor, Project
from app.deploywatch.schemas import iso


def create_deployment(
    db: Session,
    project: Project,
    *,
    commit_sha: str,
    source: str = "manual",
    branch: str | None = None,
    note: str | None = None,
    message: str | None = None,
    deployed_at: datetime | None = None,
) -> tuple[Deployment, bool]:
    """Record a deployment; return (deployment, created).

    Deduplicated on project + commit_sha: if that deployment already
    exists (push webhook + deployment_status for one commit, or a manual
    re-record), the existing row is returned with created=False and no
    second smoke run is scheduled by callers. previous_sha is the last
    deployment recorded for the project (creation order), regardless of
    deployed_at.
    """
    sha = commit_sha.lower()
    existing = db.scalar(
        select(Deployment).where(
            Deployment.project_id == project.id, Deployment.commit_sha == sha
        )
    )
    if existing is not None:
        return existing, False
    previous = db.scalar(
        select(Deployment)
        .where(Deployment.project_id == project.id)
        .order_by(Deployment.created_at.desc(), Deployment.id.desc())
        .limit(1)
    )
    created_at = datetime.now(UTC)
    if previous is not None:
        prev_created = previous.created_at
        if prev_created.tzinfo is None:
            prev_created = prev_created.replace(tzinfo=UTC)
        if created_at <= prev_created:
            # Keep created_at strictly increasing per project so creation
            # order (and the previous_sha chain) is unambiguous even when
            # records land within the same clock tick.
            created_at = prev_created + timedelta(microseconds=1)
    deployment = Deployment(
        project_id=project.id,
        commit_sha=sha,
        previous_sha=previous.commit_sha if previous else None,
        branch=branch,
        note=note,
        message=message,
        source=source,
        deployed_at=deployed_at or created_at,
        smoke_status="pending",
        smoke_checks=[],
        created_at=created_at,
    )
    db.add(deployment)
    try:
        db.commit()
    except IntegrityError:
        # Concurrent duplicate (unique project+sha): acknowledge existing.
        db.rollback()
        existing = db.scalar(
            select(Deployment).where(
                Deployment.project_id == project.id, Deployment.commit_sha == sha
            )
        )
        if existing is not None:
            return existing, False
        raise
    db.refresh(deployment)
    return deployment, True


def _previous_latency(db: Session, monitor_id: str, deployment_id: str) -> int | None:
    """Latency of the monitor's latest check before this deployment's smoke."""
    return db.scalar(
        select(Check.latency_ms)
        .where(
            Check.monitor_id == monitor_id,
            or_(Check.deployment_id.is_(None), Check.deployment_id != deployment_id),
        )
        .order_by(Check.checked_at.desc())
        .limit(1)
    )


def run_smoke_checks(
    db: Session,
    deployment: Deployment,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
    initial_delay: float | None = None,
    retry_delay: float | None = None,
    max_attempts: int | None = None,
) -> Deployment:
    """Run the delay + bounded-retry smoke rule for one deployment.

    Delays/attempts default to settings; tests inject zero delays.
    """
    delay = settings.smoke_initial_delay_seconds if initial_delay is None else initial_delay
    spacing = settings.smoke_retry_delay_seconds if retry_delay is None else retry_delay
    attempts_allowed = max(1, settings.smoke_max_attempts if max_attempts is None else max_attempts)

    monitors = list(
        db.scalars(
            select(Monitor)
            .where(Monitor.project_id == deployment.project_id)
            .order_by(Monitor.created_at)
        ).all()
    )
    if not monitors:
        # Nothing to verify against: stay honestly pending, never fake a pass.
        deployment.smoke_status = "pending"
        deployment.smoke_checks = []
        deployment.smoke_attempts = 0
        db.commit()
        db.refresh(deployment)
        return deployment

    prev_latency = {m.id: _previous_latency(db, m.id, deployment.id) for m in monitors}
    if delay > 0:
        sleep(delay)

    results: list[dict] = []
    for attempt in range(1, attempts_allowed + 1):
        results = []
        for monitor in monitors:
            check, _, _ = run_monitor_check(
                db,
                monitor,
                client=client,
                deployment_id=deployment.id,
                drive_incidents=False,
            )
            results.append(
                {
                    "monitor_id": monitor.id,
                    "ok": check.ok,
                    "status_code": check.status_code,
                    "latency_ms": check.latency_ms,
                    "prev_latency_ms": prev_latency.get(monitor.id),
                    "cold_start": check.cold_start,
                    "error_type": check.error_type,
                    "checked_at": iso(check.checked_at),
                }
            )
        deployment.smoke_attempts = attempt
        deployment.smoke_checks = results
        deployment.smoke_checked_at = datetime.now(UTC)
        if all(r["ok"] for r in results):
            deployment.smoke_status = "passed"
            break
        deployment.smoke_status = "pending" if attempt < attempts_allowed else "failed"
        db.commit()
        if attempt < attempts_allowed and spacing > 0:
            sleep(spacing)
    db.commit()
    db.refresh(deployment)
    return deployment


def smoke_in_background(deployment_id: str) -> None:
    """Background-task entry point: own session, default timing rule."""
    db = SessionLocal()
    try:
        deployment = db.get(Deployment, deployment_id)
        if deployment is not None and deployment.smoke_status == "pending":
            run_smoke_checks(db, deployment)
    finally:
        db.close()
