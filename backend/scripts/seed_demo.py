"""Seed clearly-labelled demo data into a local SQLite database.

Creates one sample project with two monitors, a day of check history,
three deployments (smoke passed / passed / failed), and one open
incident whose suspected deployment is the failed-smoke release — so
the dashboard, deployment chart, and incident views have something
realistic to render during a local demo.

Safety: this script refuses to run against anything that is not a
SQLite URL. Demo data must never land in production Postgres.

Usage (from ``backend/``):

    python scripts/seed_demo.py            # seed ./deploywatch.db
    python scripts/seed_demo.py --reset    # delete prior demo rows, reseed
    DATABASE_URL=sqlite:///./demo.db python scripts/seed_demo.py

Idempotent-ish: if the demo project already exists and ``--reset`` is
not given, nothing is inserted and the existing counts are reported.
All names, URLs, and commit SHAs are sample values and say so.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Allow `python scripts/seed_demo.py` from backend/ (app/ is a sibling).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import Base
from app.deploywatch import models  # noqa: F401  (register tables)
from app.deploywatch.models import (
    Check,
    Deployment,
    Incident,
    Monitor,
    Project,
)
from app.deploywatch.schemas import iso

DEMO_PROJECT_NAME = "Demo — Sample Storefront (seed data)"
DEMO_GITHUB_OWNER = "demo-owner"
DEMO_GITHUB_REPO = "demo-storefront"

# Sample SHAs (40 hex chars, obviously not real commits).
SHA_OLDER = "1111111111111111111111111111111111111111"
SHA_PREVIOUS = "2222222222222222222222222222222222222222"
SHA_LATEST = "3333333333333333333333333333333333333333"


def ensure_sqlite_url(url: str) -> str:
    """Return ``url`` if it is SQLite; refuse anything else.

    Demo seeding against production Postgres (or any non-SQLite
    database) is never intended, so this fails loudly instead of
    trusting the caller to have set the environment correctly.
    """
    if not url.startswith("sqlite:"):
        raise SystemExit(
            "Refusing to seed demo data: DATABASE_URL is not a SQLite URL "
            f"({url.split('://')[0]}://...). Demo seed is local-only; "
            "unset DATABASE_URL or point it at a local SQLite file."
        )
    return url


def _existing_demo(session: Session) -> Project | None:
    return session.scalar(
        select(Project).where(
            Project.name == DEMO_PROJECT_NAME,
            Project.github_owner == DEMO_GITHUB_OWNER,
            Project.github_repo == DEMO_GITHUB_REPO,
        )
    )


def _delete_demo(session: Session, project: Project) -> None:
    monitor_ids = [m.id for m in project.monitors]
    deployment_ids = [d.id for d in project.deployments]
    if monitor_ids:
        for incident in session.scalars(
            select(Incident).where(Incident.monitor_id.in_(monitor_ids))
        ):
            session.delete(incident)
        for check in session.scalars(
            select(Check).where(Check.monitor_id.in_(monitor_ids))
        ):
            session.delete(check)
    for deployment in project.deployments:
        for attempt in deployment.smoke_attempt_rows:
            session.delete(attempt)
    session.flush()
    for deployment_id in deployment_ids:
        deployment = session.get(Deployment, deployment_id)
        if deployment is not None:
            session.delete(deployment)
    for monitor in list(project.monitors):
        session.delete(monitor)
    session.delete(project)
    session.flush()


def _counts(session: Session, project: Project) -> dict[str, int]:
    monitor_ids = [m.id for m in project.monitors]
    checks = (
        len(
            session.scalars(
                select(Check).where(Check.monitor_id.in_(monitor_ids))
            ).all()
        )
        if monitor_ids
        else 0
    )
    incidents = (
        len(
            session.scalars(
                select(Incident).where(Incident.monitor_id.in_(monitor_ids))
            ).all()
        )
        if monitor_ids
        else 0
    )
    return {
        "projects": 1,
        "monitors": len(project.monitors),
        "checks": checks,
        "deployments": len(project.deployments),
        "incidents": incidents,
    }


def seed_demo(session: Session, *, reset: bool = False) -> dict[str, int]:
    """Insert the demo data (or report the existing demo). Returns counts."""
    existing = _existing_demo(session)
    if existing is not None:
        if not reset:
            return _counts(session, existing)
        _delete_demo(session, existing)

    now = datetime.now(UTC)

    project = Project(
        name=DEMO_PROJECT_NAME,
        github_owner=DEMO_GITHUB_OWNER,
        github_repo=DEMO_GITHUB_REPO,
        production_url="https://example.com",
        imported_commit_sha=SHA_LATEST,
        created_at=now - timedelta(days=3),
    )
    session.add(project)
    session.flush()

    homepage = Monitor(
        project_id=project.id,
        name="Homepage (demo)",
        url="https://example.com/",
        expected_status=200,
        current_state="up",
        consecutive_failures=0,
        consecutive_successes=12,
        last_checked_at=now - timedelta(minutes=5),
        created_at=now - timedelta(days=3),
    )
    health = Monitor(
        project_id=project.id,
        name="Health API (demo)",
        url="https://example.com/health",
        expected_status=200,
        keyword="ok",
        current_state="down",
        consecutive_failures=2,
        consecutive_successes=0,
        last_checked_at=now - timedelta(minutes=5),
        created_at=now - timedelta(days=3),
    )
    session.add_all([homepage, health])
    session.flush()

    # A day of history so the latency band and timeline have shape:
    # mostly fast passes, one flagged cold start, then the health
    # endpoint failing twice in a row after the latest deployment.
    homepage_latencies = [210, 240, 195, 260, 230, 12_400, 225, 205, 250, 215, 235, 220]
    for index, latency in enumerate(homepage_latencies):
        session.add(
            Check(
                monitor_id=homepage.id,
                checked_at=now - timedelta(hours=22 - index * 2, minutes=5),
                ok=True,
                status_code=200,
                latency_ms=latency,
                cold_start=latency >= 10_000,
            )
        )

    health_latencies = [120, 135, 110, 150, 125, 140, 115, 130, 145, 120]
    for index, latency in enumerate(health_latencies):
        session.add(
            Check(
                monitor_id=health.id,
                checked_at=now - timedelta(hours=22 - index * 2, minutes=5),
                ok=True,
                status_code=200,
                latency_ms=latency,
                cold_start=False,
            )
        )

    deployments = [
        Deployment(
            project_id=project.id,
            commit_sha=SHA_OLDER,
            previous_sha=None,
            branch="main",
            note="Sample deployment (seed data)",
            message="demo: initial storefront release",
            source="manual",
            deployed_at=now - timedelta(days=2, hours=3),
            smoke_status="passed",
            smoke_checked_at=now - timedelta(days=2, hours=3) + timedelta(minutes=2),
            smoke_attempts=1,
            smoke_checks=[],
            created_at=now - timedelta(days=2, hours=3),
        ),
        Deployment(
            project_id=project.id,
            commit_sha=SHA_PREVIOUS,
            previous_sha=SHA_OLDER,
            branch="main",
            note="Sample deployment (seed data)",
            message="demo: checkout copy tweak",
            source="webhook",
            deployed_at=now - timedelta(days=1, hours=2),
            smoke_status="passed",
            smoke_checked_at=now - timedelta(days=1, hours=2) + timedelta(minutes=2),
            smoke_attempts=1,
            smoke_checks=[],
            created_at=now - timedelta(days=1, hours=2),
        ),
        Deployment(
            project_id=project.id,
            commit_sha=SHA_LATEST,
            previous_sha=SHA_PREVIOUS,
            branch="main",
            note="Sample deployment (seed data)",
            message="demo: payment handler refactor",
            source="webhook",
            deployed_at=now - timedelta(hours=1, minutes=20),
            smoke_status="failed",
            smoke_checked_at=now - timedelta(hours=1, minutes=10),
            smoke_attempts=3,
            smoke_checks=[
                {
                    "monitor_id": health.id,
                    "ok": False,
                    "status_code": 500,
                    "latency_ms": 340,
                    "prev_latency_ms": 120,
                    "cold_start": False,
                    "error_type": "http",
                    "checked_at": iso(now - timedelta(hours=1, minutes=10)),
                }
            ],
            created_at=now - timedelta(hours=1, minutes=20),
        ),
    ]
    session.add_all(deployments)
    session.flush()
    latest = deployments[-1]

    opening = Check(
        monitor_id=health.id,
        checked_at=now - timedelta(minutes=10),
        ok=False,
        status_code=500,
        latency_ms=355,
        cold_start=False,
        error_type="http",
    )
    session.add_all(
        [
            Check(
                monitor_id=health.id,
                checked_at=now - timedelta(minutes=15),
                ok=False,
                status_code=500,
                latency_ms=330,
                cold_start=False,
                error_type="http",
            ),
            opening,
        ]
    )
    session.flush()

    session.add(
        Incident(
            monitor_id=health.id,
            opened_at=opening.checked_at,
            closed_at=None,
            # Suspicion, not blame: latest deployment inside the window.
            suspected_deployment_id=latest.id,
            opening_check={
                "checked_at": iso(opening.checked_at),
                "status_code": opening.status_code,
                "error_type": opening.error_type,
                "latency_ms": opening.latency_ms,
            },
            closing_check=None,
        )
    )
    session.commit()
    session.refresh(project)
    return _counts(session, project)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete existing demo rows first, then reseed",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", "sqlite:///./deploywatch.db"),
        help="SQLite URL to seed (default: $DATABASE_URL or ./deploywatch.db)",
    )
    args = parser.parse_args(argv)

    url = ensure_sqlite_url(args.database_url)
    engine = create_engine(url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        counts = seed_demo(session, reset=args.reset)
    summary = ", ".join(f"{value} {key}" for key, value in counts.items())
    print(f"Demo seed ready in {url}: {summary}.")
    print("Sample data only — project name says so in the dashboard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
