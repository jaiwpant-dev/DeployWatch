"""Health summaries computed from recorded checks.

Uptime is computed only from regular checker checks that actually ran;
gaps are no-data, never silently counted as up or down. Smoke checks
(``is_smoke``) are deployment evidence, not monitoring samples, so they
never enter uptime, latency, or the derived state — a failed smoke run
must not drag uptime down, and a project with only smoke checks is
honestly ``unknown`` with null uptime/latency. Latency is a median/p95
band over the last 24 hours excluding cold-start checks.
"""

from __future__ import annotations

import math
import statistics
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deploywatch.models import Check, Deployment, Incident, Monitor, Project
from app.deploywatch.schemas import iso


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def project_health(db: Session, project: Project, now: datetime | None = None) -> dict:
    moment = now or datetime.now(UTC)
    monitor_ids = db.scalars(
        select(Monitor.id).where(Monitor.project_id == project.id)
    ).all()
    checks: list[Check] = []
    if monitor_ids:
        # Only the 7d window is ever reported; never load all history.
        checks = list(
            db.scalars(
                select(Check)
                .where(
                    Check.monitor_id.in_(monitor_ids),
                    Check.is_smoke.is_(False),
                    Check.checked_at >= moment - timedelta(days=7),
                )
                .order_by(Check.checked_at)
            ).all()
        )

    def uptime(hours: int) -> float | None:
        window = [c for c in checks if _aware(c.checked_at) >= moment - timedelta(hours=hours)]
        if not window:
            return None
        return round(100.0 * sum(1 for c in window if c.ok) / len(window), 2)

    latencies = sorted(
        c.latency_ms
        for c in checks
        if c.latency_ms is not None
        and not c.cold_start
        and _aware(c.checked_at) >= moment - timedelta(hours=24)
    )
    median = int(statistics.median(latencies)) if latencies else None
    p95 = None
    if latencies:
        rank = max(1, math.ceil(0.95 * len(latencies)))
        p95 = int(latencies[rank - 1])

    open_incidents = 0
    if monitor_ids:
        open_incidents = len(
            db.scalars(
                select(Incident.id).where(
                    Incident.monitor_id.in_(monitor_ids),
                    Incident.closed_at.is_(None),
                )
            ).all()
        )
    # State follows the latest regular check per monitor, and only
    # while it is fresh (2 checker intervals + grace). A stale or
    # failed latest check must never render as operational.
    latest_by_monitor: dict[str, Check] = {}
    for check in checks:
        latest_by_monitor[check.monitor_id] = check
    fresh_cutoff = moment - timedelta(minutes=20)
    fresh = [
        c for c in latest_by_monitor.values() if _aware(c.checked_at) >= fresh_cutoff
    ]
    if open_incidents or (fresh and not all(c.ok for c in fresh)):
        state = "down"
    elif fresh:
        state = "up"
    else:
        state = "unknown"
    return {
        "state": state,
        "uptime_24h": uptime(24),
        "uptime_7d": uptime(24 * 7),
        "latency_median_ms": median,
        "latency_p95_ms": p95,
        "open_incidents": open_incidents,
    }


def deployment_dict(deployment: Deployment) -> dict:
    return {
        "id": deployment.id,
        "project_id": deployment.project_id,
        "commit_sha": deployment.commit_sha,
        "previous_sha": deployment.previous_sha,
        "branch": deployment.branch,
        "note": deployment.note,
        "message": deployment.message,
        "source": deployment.source,
        "deployed_at": iso(deployment.deployed_at),
        "smoke_status": deployment.smoke_status,
        "smoke_checked_at": iso(deployment.smoke_checked_at),
        "smoke_attempts": deployment.smoke_attempts,
        "smoke_checks": deployment.smoke_checks or [],
    }
