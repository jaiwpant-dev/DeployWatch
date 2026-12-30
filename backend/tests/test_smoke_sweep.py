"""Durable smoke sweep: pending deployments rescued by the checker run.

The in-process background task is lost on restart/sleep; these tests
pin the sweep that settles those deployments from recorded state,
with durable attempt claims preventing double-runs.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core.config import settings
from app.deploywatch import checker
from app.deploywatch import deployments as deployments_module
from app.deploywatch.models import Deployment, Incident, Monitor, Project, SmokeAttempt


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    monkeypatch.setattr(checker, "validate_public_url", lambda url: url)


def _monitor(db_session, project_id):
    monitor = Monitor(
        project_id=project_id,
        name="health",
        url="https://example.onrender.com/health",
        expected_status=200,
        keyword="ok",
    )
    db_session.add(monitor)
    db_session.commit()
    return monitor


def _deployment(db_session, project_id, sha="a" * 40, age_seconds=3600, **kwargs):
    now = datetime.now(UTC)
    deployment = Deployment(
        project_id=project_id,
        commit_sha=sha,
        smoke_status="pending",
        smoke_checks=[],
        created_at=now - timedelta(seconds=age_seconds),
        deployed_at=now - timedelta(seconds=age_seconds),
        **kwargs,
    )
    db_session.add(deployment)
    db_session.commit()
    return deployment


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _ok_client():
    return _client(lambda req: httpx.Response(200, text="ok"))


def _fail_client():
    return _client(lambda req: httpx.Response(500, text="boom"))


def _sweep(db_session, client, **kwargs):
    kwargs.setdefault("sleep", lambda s: None)
    kwargs.setdefault("retry_delay", 0)
    return deployments_module.sweep_pending_smoke(db_session, client=client, **kwargs)


def test_sweep_defaults_aligned_with_timing_rule():
    assert settings.smoke_sweep_after_seconds == 60.0
    assert settings.smoke_sweep_batch_size == 5
    assert settings.smoke_claim_stale_seconds == 600.0


def test_aged_pending_swept_to_pass_without_touching_monitor_state(
    client, project, db_session
):
    monitor = _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])

    counts = _sweep(db_session, _ok_client())

    assert counts == {
        "swept": 1,
        "passed": 1,
        "failed": 0,
        "still_pending": 0,
        "skipped_no_monitors": 0,
    }
    db_session.refresh(deployment)
    assert deployment.smoke_status == "passed"
    assert deployment.smoke_attempts == 1
    (row,) = db_session.query(SmokeAttempt).all()
    assert row.status == "passed" and row.source == "sweep"
    assert row.finished_at is not None and row.results[0]["ok"] is True
    # Smoke evidence never drives incidents or monitor state.
    db_session.refresh(monitor)
    assert monitor.current_state == "unknown"
    assert monitor.last_checked_at is None
    assert monitor.consecutive_failures == 0
    assert monitor.consecutive_successes == 0
    assert db_session.query(Incident).count() == 0
    # Idempotent: a settled deployment is never re-swept.
    assert _sweep(db_session, _ok_client())["swept"] == 0


def test_aged_pending_swept_to_fail_after_all_attempts(client, project, db_session):
    monitor = _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])

    counts = _sweep(db_session, _fail_client())

    assert counts["swept"] == 1 and counts["failed"] == 1
    db_session.refresh(deployment)
    assert deployment.smoke_status == "failed"
    assert deployment.smoke_attempts == 3
    rows = db_session.query(SmokeAttempt).order_by(SmokeAttempt.attempt_number).all()
    assert [row.status for row in rows] == ["failed"] * 3
    assert all(row.source == "sweep" for row in rows)
    db_session.refresh(monitor)
    assert monitor.current_state == "unknown"
    assert monitor.consecutive_failures == 0
    assert db_session.query(Incident).count() == 0


def test_fresh_pending_not_swept_early(client, project, db_session):
    _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"], age_seconds=10)

    counts = _sweep(db_session, _ok_client())

    assert counts["swept"] == 0
    db_session.refresh(deployment)
    assert deployment.smoke_status == "pending"
    assert db_session.query(SmokeAttempt).count() == 0


def test_sweep_respects_retry_spacing_and_resumes_budget(client, project, db_session):
    _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"], smoke_attempts=1)
    now = datetime.now(UTC)
    db_session.add(
        SmokeAttempt(
            deployment_id=deployment.id,
            attempt_number=1,
            status="failed",
            source="background",
            claimed_at=now - timedelta(seconds=40),
            finished_at=now - timedelta(seconds=10),
            results=[],
        )
    )
    db_session.commit()

    # Only 10s since the last attempt: 30s spacing not yet served.
    counts = _sweep(db_session, _ok_client(), retry_delay=30, now=now)
    assert counts["swept"] == 0

    # Spacing served: sweep resumes at attempt 2, budget not restarted.
    counts = _sweep(
        db_session, _ok_client(), retry_delay=30, now=now + timedelta(seconds=25)
    )
    assert counts["passed"] == 1
    db_session.refresh(deployment)
    assert deployment.smoke_status == "passed"
    assert deployment.smoke_attempts == 2
    numbers = [
        row.attempt_number
        for row in db_session.query(SmokeAttempt)
        .order_by(SmokeAttempt.attempt_number)
        .all()
    ]
    assert numbers == [1, 2]


def test_stale_running_claim_reclaimed(client, project, db_session):
    _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])
    now = datetime.now(UTC)
    db_session.add(
        SmokeAttempt(
            deployment_id=deployment.id,
            attempt_number=1,
            status="running",
            source="background",
            claimed_at=now - timedelta(seconds=601),
            results=[],
        )
    )
    db_session.commit()

    counts = _sweep(db_session, _ok_client(), now=now)

    assert counts["passed"] == 1
    rows = db_session.query(SmokeAttempt).order_by(SmokeAttempt.attempt_number).all()
    assert [row.status for row in rows] == ["abandoned", "passed"]
    db_session.refresh(deployment)
    assert deployment.smoke_status == "passed"
    # The abandoned claim did not consume the attempt budget.
    assert deployment.smoke_attempts == 1


def test_fresh_running_claim_blocks_sweep(client, project, db_session):
    _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])
    db_session.add(
        SmokeAttempt(
            deployment_id=deployment.id,
            attempt_number=1,
            status="running",
            source="background",
            claimed_at=datetime.now(UTC),
            results=[],
        )
    )
    db_session.commit()
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(200, text="ok")

    counts = _sweep(db_session, _client(handler))

    assert counts["swept"] == 0
    assert calls["n"] == 0  # owned attempt is never double-run
    db_session.refresh(deployment)
    assert deployment.smoke_status == "pending"


def test_second_claim_for_same_attempt_loses(client, project, db_session):
    deployment = _deployment(db_session, project["id"])
    now = datetime.now(UTC)
    first = deployments_module._claim_attempt(
        db_session, deployment, source="background", now=now, stale_after_seconds=600
    )
    second = deployments_module._claim_attempt(
        db_session, deployment, source="sweep", now=now, stale_after_seconds=600
    )
    assert first is not None and first.attempt_number == 1
    assert second is None
    assert db_session.query(SmokeAttempt).count() == 1


def test_sweep_batch_is_bounded_oldest_first(client, project, db_session):
    _monitor(db_session, project["id"])
    deployments = [
        _deployment(db_session, project["id"], sha=chr(97 + i) * 40, age_seconds=3600 - i)
        for i in range(4)
    ]

    counts = _sweep(db_session, _ok_client(), batch_size=2)

    assert counts["swept"] == 2 and counts["passed"] == 2
    statuses = []
    for deployment in deployments:
        db_session.refresh(deployment)
        statuses.append(deployment.smoke_status)
    assert statuses == ["passed", "passed", "pending", "pending"]
    # The next sweep settles the rest.
    assert _sweep(db_session, _ok_client(), batch_size=2)["passed"] == 2


def test_no_monitors_stays_pending_and_does_not_consume_batch(
    client, project, db_session
):
    # Oldest pending deployment has no monitors to verify against.
    orphan = _deployment(db_session, project["id"], age_seconds=7200)
    other = Project(
        name="Other",
        github_owner="owner",
        github_repo="other",
        production_url="https://other.onrender.com",
    )
    db_session.add(other)
    db_session.commit()
    _monitor(db_session, other.id)
    verifiable = _deployment(db_session, other.id, sha="b" * 40, age_seconds=3600)

    counts = _sweep(db_session, _ok_client(), batch_size=1)

    assert counts["skipped_no_monitors"] == 1
    assert counts["passed"] == 1  # batch slot went to the verifiable one
    db_session.refresh(orphan)
    db_session.refresh(verifiable)
    assert orphan.smoke_status == "pending"  # never a fake pass
    assert verifiable.smoke_status == "passed"


def test_internal_endpoint_sweeps_and_keeps_frozen_shape(
    client, project, db_session, monkeypatch
):
    _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])
    monkeypatch.setattr(checker, "_fetch", lambda monitor, client: (True, 200, None))

    response = client.post(
        "/internal/run-due-checks", headers={"X-Cron-Secret": "test-cron-secret"}
    )

    assert response.status_code == 200
    assert set(response.json()) == {"checked", "opened_incidents", "closed_incidents"}
    db_session.refresh(deployment)
    assert deployment.smoke_status == "passed"
