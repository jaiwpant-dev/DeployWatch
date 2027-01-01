"""Deployment chart data: one timeline, three honest layers.

The chart answers "when did what happen" above the code map's "where did
it land". This module serves that view in one additive read (the frozen
contract already names the ingredients: deployment nodes, incident
markers from opening/closing check timestamps, and a median/p95 latency
band with cold starts marked and gaps preserved).

Rules that must not drift:
- Latency is a median/p95 band, never a raw line. Buckets with no usable
  samples stay null — a gap is a gap, never interpolated.
- Cold-start checks are excluded from the band and returned as marks.
- Smoke checks (explicit ``is_smoke`` marker) do not enter the band;
  the regular checker is the latency evidence. ``deployment_id`` is
  stamped on ordinary checks too and must not be used for this.
- A deployment is green only on smoke pass and definite red only on
  smoke failure. An incident that follows a deployment marks it
  "suspected" — suspicion, never blame.
"""

from __future__ import annotations

import math
import statistics
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deploywatch.models import Check, Deployment, Incident, Monitor, Project
from app.deploywatch.schemas import iso

# range -> (window hours, bucket seconds): 96 fifteen-minute buckets
# over a day (the checker runs about every five minutes, so the live
# edge of the graph gains a fresh point every few checks instead of
# sitting inside one hourly bucket), 28 six-hour buckets over a week,
# or 30 daily buckets over a month.
RANGES: dict[str, tuple[int, int]] = {
    "24h": (24, 15 * 60),
    "7d": (24 * 7, 6 * 3600),
    "30d": (24 * 30, 24 * 3600),
}


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _median_p95(latencies: list[int]) -> tuple[int | None, int | None]:
    if not latencies:
        return None, None
    ordered = sorted(latencies)
    median = int(statistics.median(ordered))
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return median, int(ordered[rank - 1])


def project_timeline(
    db: Session,
    project: Project,
    range_: str = "24h",
    now: datetime | None = None,
) -> dict:
    hours, bucket_seconds = RANGES[range_]
    window_end = _aware(now) if now else datetime.now(UTC)
    window_start = window_end - timedelta(hours=hours)
    bucket_count = hours * 3600 // bucket_seconds

    monitor_ids = db.scalars(
        select(Monitor.id).where(Monitor.project_id == project.id)
    ).all()

    checks: list[Check] = []
    if monitor_ids:
        checks = list(
            db.scalars(
                select(Check)
                .where(
                    Check.monitor_id.in_(monitor_ids),
                    Check.checked_at >= window_start,
                    Check.checked_at <= window_end,
                    # Smoke evidence belongs to its deployment, not the
                    # band. Filter on the explicit marker: the regular
                    # checker also stamps deployment_id (latest
                    # deployment) on ordinary checks, so filtering on
                    # deployment_id emptied the band after the first
                    # deployment.
                    Check.is_smoke.is_(False),
                )
                .order_by(Check.checked_at.asc())
            ).all()
        )

    buckets: list[dict] = []
    for index in range(bucket_count):
        start = window_start + timedelta(seconds=index * bucket_seconds)
        end = start + timedelta(seconds=bucket_seconds)
        in_bucket = [
            c for c in checks if start <= _aware(c.checked_at) < end
            or (index == bucket_count - 1 and _aware(c.checked_at) == end)
        ]
        latencies = [
            c.latency_ms
            for c in in_bucket
            if c.ok and c.latency_ms is not None and not c.cold_start
        ]
        median, p95 = _median_p95(latencies)
        cold_marks = [iso(c.checked_at) for c in in_bucket if c.cold_start]
        buckets.append(
            {
                "bucket_start": iso(start),
                "bucket_end": iso(end),
                # Null when the bucket has no usable samples: a preserved
                # gap, not a zero and not an interpolation.
                "median_ms": median,
                "p95_ms": p95,
                "sample_count": len(latencies),
                "check_count": len(in_bucket),
                "failed_count": sum(1 for c in in_bucket if not c.ok),
                "cold_start_count": len(cold_marks),
                "cold_start_marks": cold_marks,
            }
        )

    deployments = list(
        db.scalars(
            select(Deployment)
            .where(
                Deployment.project_id == project.id,
                Deployment.deployed_at >= window_start,
                Deployment.deployed_at <= window_end,
            )
            .order_by(Deployment.deployed_at.asc(), Deployment.created_at.asc())
        ).all()
    )

    incidents: list[Incident] = []
    if monitor_ids:
        incidents = list(
            db.scalars(
                select(Incident)
                .where(
                    Incident.monitor_id.in_(monitor_ids),
                    Incident.opened_at <= window_end,
                )
                .order_by(Incident.opened_at.asc())
            ).all()
        )
        # Keep incidents that overlap the window, including one that
        # opened before it and is still open (or closed inside it).
        incidents = [
            i
            for i in incidents
            if i.closed_at is None or _aware(i.closed_at) >= window_start
        ]

    suspected_by: dict[str, list[str]] = {}
    for incident in incidents:
        if incident.suspected_deployment_id:
            suspected_by.setdefault(incident.suspected_deployment_id, []).append(
                incident.id
            )

    return {
        "range": range_,
        "window_start": iso(window_start),
        "window_end": iso(window_end),
        "bucket_seconds": bucket_seconds,
        "deployments": [
            {
                "id": d.id,
                "commit_sha": d.commit_sha,
                "previous_sha": d.previous_sha,
                "branch": d.branch,
                "source": d.source,
                "message": d.message,
                "note": d.note,
                "deployed_at": iso(d.deployed_at),
                "smoke_status": d.smoke_status,
                "smoke_checked_at": iso(d.smoke_checked_at),
                # Suspicion, not blame: an incident followed this deployment.
                "suspected": d.id in suspected_by,
                "suspected_by_incident_ids": suspected_by.get(d.id, []),
                # Not computed yet: changed files arrive with the engine
                # wiring / investigation. Null means unknown, not empty.
                "changed_files": None,
                "compare_range": {
                    "base_sha": d.previous_sha,
                    "head_sha": d.commit_sha,
                },
            }
            for d in deployments
        ],
        "incidents": [
            {
                "id": i.id,
                "monitor_id": i.monitor_id,
                "opened_at": iso(i.opened_at),
                "closed_at": iso(i.closed_at),
                "suspected_deployment_id": i.suspected_deployment_id,
                "label": "suspected" if i.suspected_deployment_id else None,
                "opening_check": i.opening_check,
                "closing_check": i.closing_check,
            }
            for i in incidents
        ],
        "latency_buckets": buckets,
    }
