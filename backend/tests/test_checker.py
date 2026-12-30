from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.deploywatch import checker
from app.deploywatch.models import Deployment, Incident, Monitor, Project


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


def test_run_due_checks_idempotent(db_session) -> None:
    _project_monitor(db_session)
    client = _client(lambda req: httpx.Response(200, text="ok"))
    first = checker.run_due_checks(db_session, client=client)
    assert first == {"checked": 1, "opened_incidents": 0, "closed_incidents": 0}
    second = checker.run_due_checks(db_session, client=client)
    assert second == {"checked": 0, "opened_incidents": 0, "closed_incidents": 0}
