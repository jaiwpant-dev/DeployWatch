from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core.config import Settings
from app.deploywatch import checker
from app.deploywatch.models import Check, Deployment, Incident, Monitor, Project
from app.deploywatch.services import project_health


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    monkeypatch.setattr(checker, "validate_public_url", lambda url: url)


def _project_monitor(db_session) -> Monitor:
    project = Project(
        name="Demo", github_owner="owner", github_repo="repo",
        production_url="https://example.onrender.com",
    )
    db_session.add(project)
    db_session.commit()
    monitor = Monitor(
        project_id=project.id, name="health",
        url="https://example.onrender.com/health", expected_status=200, keyword="ok",
    )
    db_session.add(monitor)
    db_session.commit()
    return monitor


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_checker_success(db_session) -> None:
    monitor = _project_monitor(db_session)
    client = _client(lambda req: httpx.Response(200, text="ok"))
    check, opened, closed = checker.run_monitor_check(db_session, monitor, client=client)
    assert check.ok and check.status_code == 200 and check.error_type is None
    assert not opened and not closed
    assert monitor.current_state == "up"
    assert monitor.consecutive_successes == 1


def test_checker_keyword_and_status_failures(db_session) -> None:
    monitor = _project_monitor(db_session)
    wrong_body = _client(lambda req: httpx.Response(200, text="nope"))
    check, _, _ = checker.run_monitor_check(db_session, monitor, client=wrong_body)
    assert not check.ok and check.error_type == "keyword"
    wrong_status = _client(lambda req: httpx.Response(500, text="ok"))
    check, opened, _ = checker.run_monitor_check(db_session, monitor, client=wrong_status)
    assert not check.ok and check.error_type == "http" and check.status_code == 500
    assert opened  # second consecutive failure opens the incident


def test_incident_open_close_thresholds_and_suspected(db_session) -> None:
    monitor = _project_monitor(db_session)
    now = datetime.now(UTC)
    deployment = Deployment(
        project_id=monitor.project_id, commit_sha="abc123",
        deployed_at=now - timedelta(hours=1), smoke_status="passed",
    )
    db_session.add(deployment)
    db_session.commit()

    failing = _client(lambda req: httpx.Response(500, text="err"))
    _, opened, _ = checker.run_monitor_check(db_session, monitor, client=failing, now=now)
    assert not opened  # one failure is not an incident yet
    _, opened, _ = checker.run_monitor_check(db_session, monitor, client=failing, now=now)
    assert opened
    incident = db_session.query(Incident).one()
    assert incident.suspected_deployment_id == deployment.id
    assert incident.opening_check["status_code"] == 500
    assert incident.opening_check["checked_at"]
    assert incident.closing_check is None

    passing = _client(lambda req: httpx.Response(200, text="ok"))
    _, _, closed = checker.run_monitor_check(db_session, monitor, client=passing, now=now)
    assert not closed  # one success does not close it
    _, _, closed = checker.run_monitor_check(db_session, monitor, client=passing, now=now)
    assert closed
    db_session.refresh(incident)
    assert incident.closed_at is not None
    assert incident.closing_check["status_code"] == 200


def test_old_deployment_not_suspected(db_session) -> None:
    monitor = _project_monitor(db_session)
    now = datetime.now(UTC)
    db_session.add(
        Deployment(
            project_id=monitor.project_id, commit_sha="old",
            deployed_at=now - timedelta(days=3), smoke_status="passed",
        )
    )
    db_session.commit()
    failing = _client(lambda req: httpx.Response(500, text="err"))
    checker.run_monitor_check(db_session, monitor, client=failing, now=now)
    checker.run_monitor_check(db_session, monitor, client=failing, now=now)
    incident = db_session.query(Incident).one()
    assert incident.suspected_deployment_id is None


def test_timeout_default_exceeds_cold_start_threshold(monkeypatch) -> None:
    monkeypatch.delenv("DEPLOYWATCH_CHECK_TIMEOUT_SECONDS", raising=False)
    settings = Settings.from_env()
    assert settings.check_timeout_seconds == 75.0
    # A sleeping site needs 30-60s to wake; the timeout must leave room
    # for that wake to pass and be flagged cold_start, not time out.
    assert settings.check_timeout_seconds * 1000 > settings.cold_start_threshold_ms
    monkeypatch.setenv("DEPLOYWATCH_CHECK_TIMEOUT_SECONDS", "90")
    assert Settings.from_env().check_timeout_seconds == 90.0


def test_slow_passing_check_flagged_cold_start_and_excluded(db_session, monkeypatch) -> None:
    monitor = _project_monitor(db_session)
    now = datetime.now(UTC)
    for latency in (100, 200, 300, 400):
        db_session.add(
            Check(
                monitor_id=monitor.id, checked_at=now - timedelta(minutes=5),
                ok=True, status_code=200, latency_ms=latency, cold_start=False,
            )
        )
    db_session.commit()

    # Mocked elapsed time: the site wakes after 45s and then passes.
    ticks = iter([1000.0, 1045.0])
    # Replace checker's time reference only; patching time.monotonic itself
    # would break the test client's own timers.
    from types import SimpleNamespace
    monkeypatch.setattr(checker, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    client = _client(lambda req: httpx.Response(200, text="ok"))
    check, opened, _ = checker.run_monitor_check(db_session, monitor, client=client, now=now)
    assert check.ok and check.latency_ms == 45_000
    assert check.cold_start is True
    assert not opened
    assert monitor.current_state == "up"

    project = db_session.get(Project, monitor.project_id)
    health = project_health(db_session, project)
    assert health["latency_median_ms"] == 250
    assert health["latency_p95_ms"] == 400  # 45s cold start excluded


def test_run_due_checks_idempotent(db_session) -> None:
    _project_monitor(db_session)
    client = _client(lambda req: httpx.Response(200, text="ok"))
    first = checker.run_due_checks(db_session, client=client)
    assert first == {"checked": 1, "opened_incidents": 0, "closed_incidents": 0}
    second = checker.run_due_checks(db_session, client=client)
    assert second == {"checked": 0, "opened_incidents": 0, "closed_incidents": 0}


def test_run_due_checks_skips_when_run_in_progress(db_session):
    _project_monitor(db_session)

    assert checker._run_lock.acquire(blocking=False)
    try:
        result = checker.run_due_checks(db_session)
    finally:
        checker._run_lock.release()
    assert result == {"checked": 0, "opened_incidents": 0, "closed_incidents": 0}


def test_run_due_checks_early_trigger_still_checks(db_session) -> None:
    # Trigger landing a few seconds before the strict 5-minute mark
    # must still check (else the next trigger is 10 minutes later),
    # while an immediate duplicate trigger checks nothing.
    from datetime import UTC, datetime, timedelta

    _project_monitor(db_session)
    client = _client(lambda req: httpx.Response(200, text="ok"))
    start = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    assert checker.run_due_checks(db_session, client=client, now=start)["checked"] == 1
    early = start + timedelta(seconds=295)
    assert checker.run_due_checks(db_session, client=client, now=early)["checked"] == 1
    duplicate = early + timedelta(seconds=10)
    assert checker.run_due_checks(db_session, client=client, now=duplicate)["checked"] == 0


def test_run_due_checks_never_checked_first_under_budget(db_session, monkeypatch) -> None:
    """Budget deferral must not starve a new monitor behind older ones.

    Regression: due monitors ran in unspecified DB order; with slow
    targets exhausting RUN_BUDGET_SECONDS the same tail monitors were
    deferred every run, so a new down website was never checked and
    no incident opened. Never-checked monitors must go first.
    """
    now = datetime.now(UTC)
    older = _project_monitor(db_session)
    older.last_checked_at = now - timedelta(minutes=30)
    db_session.commit()
    project = Project(
        name="New user", github_owner=None, github_repo=None,
        production_url="https://new.example.com",
    )
    db_session.add(project)
    db_session.commit()
    fresh = Monitor(
        project_id=project.id, name="health",
        url="https://new.example.com/health", expected_status=200,
    )
    db_session.add(fresh)
    db_session.commit()
    assert fresh.last_checked_at is None

    # Zero budget: only the first due monitor gets checked.
    monkeypatch.setattr(checker, "RUN_BUDGET_SECONDS", 0.0)
    failing = _client(lambda req: httpx.Response(404, text="nope"))
    result = checker.run_due_checks(db_session, client=failing, now=now)
    assert result["checked"] == 1
    db_session.refresh(fresh)
    db_session.refresh(older)
    assert fresh.last_checked_at is not None
    assert fresh.current_state == "down"
    assert fresh.consecutive_failures == 1
    older_last = older.last_checked_at
    if older_last.tzinfo is None:
        older_last = older_last.replace(tzinfo=UTC)
    assert older_last == now - timedelta(minutes=30)
