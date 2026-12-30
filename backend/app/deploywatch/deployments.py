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

Execution starts as a FastAPI background task in the same process: the
recording request returns immediately with smoke_status "pending". That
task alone is not durable — a restart or sleep through the delay window
loses it — so the internal checker run also sweeps: deployments still
"pending" past the sweep age (default 60s, aligned with the initial
delay) are picked up by ``sweep_pending_smoke`` in bounded batches.
Every attempt, from either path, is first claimed as a durable
``smoke_attempts`` row (unique deployment + attempt number); a claim
older than the stale timeout (default 600s) is presumed abandoned and
reclaimed. Background task, sweep, and concurrent sweeps therefore
never run the same attempt twice, and a lost run resumes from the
recorded attempt count instead of starting over or staying pending
forever. Smoke checks are recorded as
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
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import SessionLocal
from app.deploywatch.checker import run_monitor_check
from app.deploywatch.models import Check, Deployment, Monitor, Project, SmokeAttempt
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


def _previous_latency(db: Session, monitor_id: str) -> int | None:
    """Latency of the monitor's latest check before this deployment's smoke."""
    return db.scalar(
        select(Check.latency_ms)
        .where(
            Check.monitor_id == monitor_id,
            # Regular-checker evidence only: deployment_id is stamped on
            # ordinary checks too, so it cannot identify smoke checks.
            Check.is_smoke.is_(False),
        )
        .order_by(Check.checked_at.desc())
        .limit(1)
    )


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _attempt_rows(db: Session, deployment_id: str) -> list[SmokeAttempt]:
    return list(
        db.scalars(
            select(SmokeAttempt)
            .where(SmokeAttempt.deployment_id == deployment_id)
            .order_by(SmokeAttempt.attempt_number)
        ).all()
    )


def _completed_attempts(deployment: Deployment, rows: list[SmokeAttempt]) -> int:
    """Attempts that produced a verdict (passed/failed rows).

    ``deployment.smoke_attempts`` is the pre-claim-table counter; taking
    the max keeps deployments recorded before smoke_attempts existed
    (pending with attempts already spent) on their remaining budget
    instead of restarting it.
    """
    finished = sum(1 for row in rows if row.status in ("passed", "failed"))
    return max(finished, deployment.smoke_attempts or 0)


def _claim_attempt(
    db: Session,
    deployment: Deployment,
    *,
    source: str,
    now: datetime,
    stale_after_seconds: float,
) -> SmokeAttempt | None:
    """Claim the next smoke attempt, or return None if someone owns it.

    The claim is the inserted "running" row: its unique
    (deployment_id, attempt_number) constraint means exactly one
    claimant wins, across background task and sweeps alike. A fresh
    running claim blocks everyone; a stale one (claimer presumed dead)
    is flipped to "abandoned" with a conditional update so only one
    reclaimer proceeds, then a fresh attempt number is claimed.
    Abandoned attempts do not consume the attempt budget.
    """
    rows = _attempt_rows(db, deployment.id)
    running = [row for row in rows if row.status == "running"]
    for row in running:
        if _aware(row.claimed_at) > now - timedelta(seconds=stale_after_seconds):
            return None  # a live attempt is in progress
        reclaimed = db.execute(
            update(SmokeAttempt)
            .where(SmokeAttempt.id == row.id, SmokeAttempt.status == "running")
            .values(status="abandoned", finished_at=now)
        ).rowcount
        db.commit()
        if not reclaimed:
            return None  # another sweeper reclaimed it first
    next_number = max(
        [row.attempt_number for row in rows] + [deployment.smoke_attempts or 0]
    ) + 1
    claim = SmokeAttempt(
        deployment_id=deployment.id,
        attempt_number=next_number,
        status="running",
        source=source,
        claimed_at=now,
        results=[],
    )
    db.add(claim)
    try:
        db.commit()
    except IntegrityError:
        # Lost the race for this attempt number: the winner owns it.
        db.rollback()
        return None
    db.refresh(claim)
    return claim


def run_smoke_checks(
    db: Session,
    deployment: Deployment,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
    initial_delay: float | None = None,
    retry_delay: float | None = None,
    max_attempts: int | None = None,
    source: str = "background",
    now: datetime | None = None,
    stale_after_seconds: float | None = None,
) -> Deployment:
    """Run the delay + bounded-retry smoke rule for one deployment.

    Delays/attempts default to settings; tests inject zero delays.
    Each attempt is claimed durably before checking (see
    ``_claim_attempt``); if another runner owns the current attempt
    this call returns the deployment unchanged rather than doubling
    the run. Attempts already recorded (e.g. by a background task
    that later died) count against the budget, so a sweep resumes
    instead of restarting. The initial delay applies only before the
    first-ever attempt: a sweep passes ``initial_delay=0`` because
    the deployment has already aged past it.
    """
    delay = settings.smoke_initial_delay_seconds if initial_delay is None else initial_delay
    spacing = settings.smoke_retry_delay_seconds if retry_delay is None else retry_delay
    attempts_allowed = max(1, settings.smoke_max_attempts if max_attempts is None else max_attempts)
    stale_after = (
        settings.smoke_claim_stale_seconds
        if stale_after_seconds is None
        else stale_after_seconds
    )

    db.refresh(deployment)
    if deployment.smoke_status in ("passed", "failed"):
        return deployment

    monitors = list(
        db.scalars(
            select(Monitor)
            .where(Monitor.project_id == deployment.project_id)
            .order_by(Monitor.created_at)
        ).all()
    )
    if not monitors:
        # Nothing to verify against: stay honestly pending, never fake
        # a pass, and claim no attempt — a monitor added later lets a
        # later sweep verify this deployment for real.
        deployment.smoke_status = "pending"
        db.commit()
        db.refresh(deployment)
        return deployment

    completed = _completed_attempts(deployment, _attempt_rows(db, deployment.id))
    if completed >= attempts_allowed:
        # Budget spent by an earlier runner that died before writing
        # the verdict: the recorded attempts all failed (a pass would
        # have set the status), so settle honestly as failed.
        deployment.smoke_status = "failed"
        deployment.smoke_attempts = completed
        db.commit()
        db.refresh(deployment)
        return deployment

    prev_latency = {m.id: _previous_latency(db, m.id) for m in monitors}
    if completed == 0 and delay > 0:
        sleep(delay)

    while completed < attempts_allowed:
        claim = _claim_attempt(
            db,
            deployment,
            source=source,
            now=now or datetime.now(UTC),
            stale_after_seconds=stale_after,
        )
        if claim is None:
            db.refresh(deployment)
            return deployment  # another runner owns this attempt
        results: list[dict] = []
        for monitor in monitors:
            check, _, _ = run_monitor_check(
                db,
                monitor,
                client=client,
                deployment_id=deployment.id,
                drive_incidents=False,
                is_smoke=True,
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
        passed = all(r["ok"] for r in results)
        completed += 1
        claim.status = "passed" if passed else "failed"
        claim.results = results
        claim.finished_at = datetime.now(UTC)
        deployment.smoke_attempts = completed
        deployment.smoke_checks = results
        deployment.smoke_checked_at = claim.finished_at
        if passed:
            deployment.smoke_status = "passed"
        elif completed >= attempts_allowed:
            deployment.smoke_status = "failed"
        else:
            deployment.smoke_status = "pending"
        db.commit()
        if deployment.smoke_status != "pending":
            break
        if spacing > 0:
            sleep(spacing)
    db.refresh(deployment)
    return deployment


def _sweep_eligible(
    db: Session,
    deployment: Deployment,
    *,
    now: datetime,
    after_seconds: float,
    retry_delay_seconds: float,
    stale_after_seconds: float,
) -> bool:
    """Whether a pending deployment is due for a swept smoke run.

    Timing rule, as far as recorded state allows: a deployment with no
    attempt yet is due once it has aged past the sweep age (aligned
    with the initial delay, so the background task gets first chance);
    one between retries is due once the retry spacing has elapsed
    since the last finished attempt; one whose claim went stale is
    due immediately (its runner is presumed dead, and the spacing was
    already served before that claim). A fresh running claim is never
    eligible — that attempt is owned.
    """
    rows = _attempt_rows(db, deployment.id)
    running = [row for row in rows if row.status == "running"]
    if running:
        return all(
            _aware(row.claimed_at) <= now - timedelta(seconds=stale_after_seconds)
            for row in running
        )
    finished = [row for row in rows if row.finished_at is not None]
    if finished:
        last = max(_aware(row.finished_at) for row in finished)
        return last <= now - timedelta(seconds=retry_delay_seconds)
    if deployment.smoke_checked_at is not None:
        # Pre-claim-table record: last attempt time is all we have.
        return _aware(deployment.smoke_checked_at) <= now - timedelta(
            seconds=retry_delay_seconds
        )
    return _aware(deployment.created_at) <= now - timedelta(seconds=after_seconds)


def sweep_pending_smoke(
    db: Session,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    sleep: Callable[[float], None] = time.sleep,
    after_seconds: float | None = None,
    batch_size: int | None = None,
    retry_delay: float | None = None,
    stale_after_seconds: float | None = None,
) -> dict[str, int]:
    """Rescue deployments stuck "pending" by a lost background task.

    Runs from the internal checker trigger, so the same external cron
    that wakes the backend for due checks also settles smoke verdicts.
    Bounded batch, oldest first; deployments whose project has no
    monitors stay honestly pending and do not consume batch slots.
    Idempotent: settled deployments are never re-swept, and attempt
    claims stop concurrent sweeps double-running. Smoke still never
    drives incidents or monitor state.
    """
    moment = now or datetime.now(UTC)
    after = settings.smoke_sweep_after_seconds if after_seconds is None else after_seconds
    batch = max(1, settings.smoke_sweep_batch_size if batch_size is None else batch_size)
    spacing = settings.smoke_retry_delay_seconds if retry_delay is None else retry_delay
    stale_after = (
        settings.smoke_claim_stale_seconds
        if stale_after_seconds is None
        else stale_after_seconds
    )

    pending = list(
        db.scalars(
            select(Deployment)
            .where(Deployment.smoke_status == "pending")
            .order_by(Deployment.created_at, Deployment.id)
        ).all()
    )
    counts = {
        "swept": 0,
        "passed": 0,
        "failed": 0,
        "still_pending": 0,
        "skipped_no_monitors": 0,
    }
    for deployment in pending:
        if counts["swept"] >= batch:
            break
        if not _sweep_eligible(
            db,
            deployment,
            now=moment,
            after_seconds=after,
            retry_delay_seconds=spacing,
            stale_after_seconds=stale_after,
        ):
            continue
        has_monitors = db.scalar(
            select(func.count())
            .select_from(Monitor)
            .where(Monitor.project_id == deployment.project_id)
        )
        if not has_monitors:
            counts["skipped_no_monitors"] += 1
            continue
        result = run_smoke_checks(
            db,
            deployment,
            client=client,
            sleep=sleep,
            initial_delay=0,  # already aged past the initial delay
            retry_delay=spacing,
            source="sweep",
            now=moment,
            stale_after_seconds=stale_after,
        )
        counts["swept"] += 1
        if result.smoke_status == "passed":
            counts["passed"] += 1
        elif result.smoke_status == "failed":
            counts["failed"] += 1
        else:
            counts["still_pending"] += 1
    return counts


def smoke_in_background(deployment_id: str) -> None:
    """Background-task entry point: own session, default timing rule.

    If this task is lost (restart/sleep), the internal checker sweep
    settles the deployment later; claims keep the two paths from ever
    running the same attempt twice.
    """
    db = SessionLocal()
    try:
        deployment = db.get(Deployment, deployment_id)
        if deployment is not None and deployment.smoke_status == "pending":
            run_smoke_checks(db, deployment, source="background")
    finally:
        db.close()
