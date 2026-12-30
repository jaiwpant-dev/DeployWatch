"""Demo seed script: creates labelled sample rows, local SQLite only."""

import pytest
from sqlalchemy import select

from app.deploywatch.models import Check, Deployment, Incident, Monitor, Project
from scripts.seed_demo import (
    DEMO_PROJECT_NAME,
    SHA_LATEST,
    ensure_sqlite_url,
    main,
    seed_demo,
)


def test_seed_creates_expected_rows(db_session):
    counts = seed_demo(db_session)

    assert counts == {
        "projects": 1,
        "monitors": 2,
        "checks": 24,
        "deployments": 3,
        "incidents": 1,
    }

    project = db_session.scalar(select(Project))
    assert project.name == DEMO_PROJECT_NAME
    assert "seed data" in project.name  # clearly labelled sample data
    assert project.imported_commit_sha == SHA_LATEST

    monitors = db_session.scalars(select(Monitor)).all()
    assert {m.current_state for m in monitors} == {"up", "down"}

    deployments = db_session.scalars(
        select(Deployment).order_by(Deployment.created_at)
    ).all()
    assert [d.smoke_status for d in deployments] == ["passed", "passed", "failed"]
    assert deployments[-1].previous_sha == deployments[-2].commit_sha

    incident = db_session.scalar(select(Incident))
    assert incident.closed_at is None
    assert incident.suspected_deployment_id == deployments[-1].id
    assert incident.opening_check["status_code"] == 500

    # One flagged cold start so the latency band demo has a mark.
    cold = db_session.scalars(select(Check).where(Check.cold_start.is_(True))).all()
    assert len(cold) == 1


def test_seed_is_idempotent_without_reset(db_session):
    first = seed_demo(db_session)
    second = seed_demo(db_session)

    assert first == second
    assert len(db_session.scalars(select(Project)).all()) == 1
    assert len(db_session.scalars(select(Deployment)).all()) == 3


def test_seed_reset_reseeds(db_session):
    seed_demo(db_session)
    counts = seed_demo(db_session, reset=True)

    assert counts["projects"] == 1
    assert counts["deployments"] == 3
    assert len(db_session.scalars(select(Project)).all()) == 1
    assert len(db_session.scalars(select(Incident)).all()) == 1


def test_seed_refuses_non_sqlite_url():
    with pytest.raises(SystemExit, match="not a SQLite URL"):
        ensure_sqlite_url("postgresql+psycopg://user:pass@host:5432/db")
    with pytest.raises(SystemExit, match="not a SQLite URL"):
        main(["--database-url", "postgresql://user:pass@host/db"])


def test_seed_accepts_sqlite_url():
    assert ensure_sqlite_url("sqlite:///./demo.db") == "sqlite:///./demo.db"
