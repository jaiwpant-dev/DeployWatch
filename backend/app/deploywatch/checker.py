"""Monitor checker and incident state machine.

One check = one HTTP GET through the SSRF guard (re-validated on every
redirect hop), a configurable timeout (default 75s via
DEPLOYWATCH_CHECK_TIMEOUT_SECONDS), 256 KB response cap, no stored
credentials sent to targets. A check passes when the status matches
expected_status and the optional keyword is present in the body.

Cold-start heuristic (documented): a passing check whose latency is at
least the configured threshold (default 10s) is flagged cold_start —
free-tier hosts waking from sleep answer slowly but successfully. The
timeout must stay well above that threshold (a sleeping site can take
30-60s to wake), otherwise wakes become timeout failures, two of them
open a false incident, and cold_start can never trigger. Such checks are
excluded from the latency median/p95 band. A timeout is a failure with
error_type "timeout", distinguished from HTTP errors.

Incidents open after 2 consecutive failures and close after 2
consecutive successes. On opening, suspected_deployment_id is the
project's latest deployment if it landed within the documented window
(default 24h) before the incident opened — suspicion, never blame.

On an open/close transition only (never per check, never for smoke
checks), the project owner is emailed via deploywatch/alerts.py when
the project carries an owner_email and SMTP is configured. Alerting
runs after the incident commit and can never break checking.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.ssrf import UnsafeUrlError, validate_public_url
from app.deploywatch import alerts
from app.deploywatch.models import Check, Deployment, Incident, Monitor
from app.deploywatch.schemas import iso

MAX_REDIRECTS = 3
MAX_BODY_BYTES = 256 * 1024
FAILURE_THRESHOLD = 2
logger = logging.getLogger(__name__)
# One checker run at a time per process: overlapping cron + manual runs
# would double-check monitors and race incident counters.
_run_lock = threading.Lock()
# Stop starting new checks after this budget; monitors not reached stay
# due and are picked up by the next run. Keeps one trigger call bounded
# well inside the workflow curl timeout even with sleeping targets.
RUN_BUDGET_SECONDS = 240.0
SUCCESS_THRESHOLD = 2
# Self-scheduler: external cron (QStash) slots occasionally miss/delay,
# which used to skip a whole 5-minute window (10-21 min gaps). While the
# process is awake (QStash keepalive hits it every ~5 min), this thread
# wakes every 30s and runs due checks itself, so a missed external slot
# no longer skips checks. run_due_checks' lock + due-window guard make
# overlap with the external trigger harmless (no duplicates).
_scheduler_stop = threading.Event()
_scheduler_thread: threading.Thread | None = None


def _scheduler_loop() -> None:
    from app.core.db import SessionLocal

    while not _scheduler_stop.wait(30):
        try:
            with SessionLocal() as db:
                run_due_checks(db)
        except Exception:
            logger.exception("self-scheduler checker run failed")


def start_self_scheduler() -> None:
    global _scheduler_thread
    if _scheduler_thread and _scheduler_thread.is_alive():
        return
    _scheduler_stop.clear()
    _scheduler_thread = threading.Thread(
        target=_scheduler_loop, name="checker-self-scheduler", daemon=True
    )
    _scheduler_thread.start()
    logger.info("checker self-scheduler started (30s tick)")


def stop_self_scheduler() -> None:
    _scheduler_stop.set()


def _snapshot(check: Check) -> dict:
    return {
        "checked_at": iso(check.checked_at),
        "status_code": check.status_code,
        "error_type": check.error_type,
        "latency_ms": check.latency_ms,
    }


def _fetch(monitor: Monitor, client: httpx.Client) -> tuple[bool, int | None, str | None]:
    """Return (ok, status_code, error_type) for one monitor request."""
    url = monitor.url
    for _ in range(MAX_REDIRECTS + 1):
        validate_public_url(url)
        with client.stream("GET", url, follow_redirects=False) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if not location:
                    return False, response.status_code, "http"
                url = str(httpx.URL(url).join(location))
                continue
            body = b""
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) >= MAX_BODY_BYTES:
                    break
            if response.status_code != monitor.expected_status:
                return False, response.status_code, "http"
            if monitor.keyword and monitor.keyword.encode() not in body:
                return False, response.status_code, "keyword"
            return True, response.status_code, None
    return False, None, "too_many_redirects"


def run_monitor_check(
    db: Session,
    monitor: Monitor,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    deployment_id: str | None = None,
    drive_incidents: bool = True,
    is_smoke: bool = False,
) -> tuple[Check, bool, bool]:
    """Run one check; return (check, incident_opened, incident_closed).

    Smoke checks pass drive_incidents=False: they are recorded as evidence
    against their deployment only. Retry attempts against a deployment
    that may not be live yet must not open/close incidents, move the
    consecutive counters, or touch monitor current_state/last_checked_at
    (a smoke failure must not show the dashboard "down" before the
    deployment is live). The regular checker governs monitor state.
    """
    checked_at = now or datetime.now(UTC)
    own_client = client is None
    client = client or httpx.Client(timeout=settings.check_timeout_seconds, trust_env=False)
    started = time.monotonic()
    try:
        ok, status_code, error_type = _fetch(monitor, client)
    except httpx.TimeoutException:
        ok, status_code, error_type = False, None, "timeout"
    except UnsafeUrlError:
        ok, status_code, error_type = False, None, "unsafe_url"
    except httpx.HTTPError:
        ok, status_code, error_type = False, None, "network"
    finally:
        if own_client:
            client.close()
    latency_ms = int((time.monotonic() - started) * 1000)
    cold_start = ok and latency_ms >= settings.cold_start_threshold_ms

    latest_deployment = db.scalar(
        select(Deployment)
        .where(Deployment.project_id == monitor.project_id)
        .order_by(Deployment.created_at.desc(), Deployment.id.desc())
        .limit(1)
    )
    check = Check(
        monitor_id=monitor.id,
        checked_at=checked_at,
        ok=ok,
        status_code=status_code,
        latency_ms=latency_ms,
        cold_start=cold_start,
        is_smoke=is_smoke,
        error_type=error_type,
        deployment_id=deployment_id
        or (latest_deployment.id if latest_deployment else None),
    )
    db.add(check)

    if drive_incidents:
        monitor.last_checked_at = checked_at
        monitor.current_state = "up" if ok else "down"
        if ok:
            monitor.consecutive_successes += 1
            monitor.consecutive_failures = 0
        else:
            monitor.consecutive_failures += 1
            monitor.consecutive_successes = 0

    opened = closed = False
    transition_incident: Incident | None = None
    open_incident = db.scalar(
        select(Incident)
        .where(Incident.monitor_id == monitor.id, Incident.closed_at.is_(None))
        .order_by(Incident.opened_at.desc())
        .limit(1)
    )
    if (
        drive_incidents
        and not ok
        and open_incident is None
        and monitor.consecutive_failures >= FAILURE_THRESHOLD
    ):
        suspected_id = None
        if latest_deployment is not None:
            deployed_at = latest_deployment.deployed_at
            if deployed_at.tzinfo is None:
                deployed_at = deployed_at.replace(tzinfo=UTC)
            window = timedelta(hours=settings.suspected_deployment_window_hours)
            if checked_at - window <= deployed_at <= checked_at:
                suspected_id = latest_deployment.id
        transition_incident = Incident(
            monitor_id=monitor.id,
            opened_at=checked_at,
            suspected_deployment_id=suspected_id,
            opening_check=_snapshot(check),
            closing_check=None,
        )
        db.add(transition_incident)
        opened = True
    elif (
        drive_incidents
        and ok
        and open_incident is not None
        and monitor.consecutive_successes >= SUCCESS_THRESHOLD
    ):
        open_incident.closed_at = checked_at
        open_incident.closing_check = _snapshot(check)
        transition_incident = open_incident
        closed = True

    db.commit()
    db.refresh(check)
    if transition_incident is not None:
        # Transition-only alert, after the commit: an SMTP failure (or a
        # missing owner_email / unconfigured SMTP no-op) must never
        # roll back or break the check that opened/closed the incident.
        try:
            alerts.send_incident_alert(
                transition=alerts.OPENED if opened else alerts.CLOSED,
                project=monitor.project,
                monitor=monitor,
                incident=transition_incident,
                check=check,
            )
        except Exception:  # alerts already never raise; belt and braces
            logger.warning("incident alert failed unexpectedly", exc_info=True)
    return check, opened, closed


def run_due_checks(
    db: Session,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Run every due monitor once, sequentially (MVP: no concurrency).

    Idempotent: a second immediate run finds nothing due and checks zero
    monitors. Overlapping runs are skipped via a process lock, and a
    time budget stops starting new checks so one trigger call stays
    bounded; unreached monitors remain due for the next run.
    """
    if not _run_lock.acquire(blocking=False):
        logger.info("checker run skipped: another run is in progress")
        return {"checked": 0, "opened_incidents": 0, "closed_incidents": 0}
    try:
        moment = now or datetime.now(UTC)
        # Due-window guard: a monitor is due once it is within 60s of
        # its interval, so a trigger landing a few seconds early still
        # checks it (strict interval made early triggers skip, causing
        # 10-minute gaps), while a duplicate trigger inside the same
        # window finds nothing due (no duplicate checks).
        due_after = max(60, settings.checker_interval_seconds - 60)
        cutoff = moment - timedelta(seconds=due_after)
        monitors = db.scalars(select(Monitor)).all()
        due = []
        for monitor in monitors:
            last = monitor.last_checked_at
            if last is None:
                due.append(monitor)
                continue
            if last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            if last <= cutoff:
                due.append(monitor)
        # Fairness under the run budget: never-checked monitors first,
        # then the longest-waiting. The due list was previously in
        # unspecified DB order, so when slow monitors exhausted the
        # budget the same tail monitors were deferred every run and a
        # new user's down website could stay unchecked (no incident)
        # indefinitely while older monitors stayed fresh.
        def _wait_key(monitor: Monitor) -> tuple[bool, datetime]:
            last = monitor.last_checked_at
            if last is None:
                return (False, datetime.min.replace(tzinfo=UTC))
            if last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            return (True, last)

        due.sort(key=_wait_key)
        opened = closed = checked = 0
        started = time.monotonic()
        for monitor in due:
            if checked and time.monotonic() - started > RUN_BUDGET_SECONDS:
                logger.info(
                    "checker budget reached: %d of %d due monitors deferred",
                    len(due) - checked, len(due),
                )
                break
            _, did_open, did_close = run_monitor_check(
                db, monitor, client=client, now=moment
            )
            checked += 1
            opened += int(did_open)
            closed += int(did_close)
        return {
            "checked": checked,
            "opened_incidents": opened,
            "closed_incidents": closed,
        }
    finally:
        _run_lock.release()
