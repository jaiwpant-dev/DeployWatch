"""project_health must count regular checker checks only.

Smoke checks are deployment evidence: a failed smoke run must not drag
uptime down, smoke latency must not enter the median/p95 band, and a
project with no regular checks stays honestly unknown with nulls.
"""

from datetime import UTC, datetime, timedelta

from app.deploywatch.models import Check, Monitor, Project
from app.deploywatch.services import project_health

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def _project_monitor(db_session) -> tuple[Project, Monitor]:
    project = Project(
        name="Demo", github_owner="owner", github_repo="repo",
        production_url="https://example.onrender.com",
    )
    db_session.add(project)
    db_session.commit()
    monitor = Monitor(
        project_id=project.id, name="health",
        url="https://example.onrender.com/health", expected_status=200,
    )
    db_session.add(monitor)
    db_session.commit()
    return project, monitor


def _check(db_session, monitor, *, ok, latency_ms, is_smoke=False, minutes_ago=5):
    db_session.add(
        Check(
            monitor_id=monitor.id,
            checked_at=NOW - timedelta(minutes=minutes_ago),
            ok=ok,
            status_code=200 if ok else 500,
            latency_ms=latency_ms,
            cold_start=False,
            is_smoke=is_smoke,
        )
    )


def test_smoke_failure_does_not_drag_uptime(db_session) -> None:
    project, monitor = _project_monitor(db_session)
    for _ in range(4):
        _check(db_session, monitor, ok=True, latency_ms=100)
    # Three failed smoke attempts would read as ~57% uptime if counted.
    for _ in range(3):
        _check(db_session, monitor, ok=False, latency_ms=100, is_smoke=True)
    db_session.commit()

    health = project_health(db_session, project, now=NOW)
    assert health["uptime_24h"] == 100.0
    assert health["uptime_7d"] == 100.0
    assert health["state"] == "up"


def test_smoke_latency_excluded_from_band(db_session) -> None:
    project, monitor = _project_monitor(db_session)
    for latency in (100, 200, 300, 400):
        _check(db_session, monitor, ok=True, latency_ms=latency)
    # A slow passing smoke check must not move median/p95.
    _check(db_session, monitor, ok=True, latency_ms=9_000, is_smoke=True)
    db_session.commit()

    health = project_health(db_session, project, now=NOW)
    assert health["latency_median_ms"] == 250
    assert health["latency_p95_ms"] == 400


def test_regular_checks_still_counted(db_session) -> None:
    project, monitor = _project_monitor(db_session)
    _check(db_session, monitor, ok=True, latency_ms=100)
    _check(db_session, monitor, ok=False, latency_ms=120)
    _check(db_session, monitor, ok=True, latency_ms=100, is_smoke=True)
    db_session.commit()

    health = project_health(db_session, project, now=NOW)
    assert health["uptime_24h"] == 50.0
    assert health["uptime_7d"] == 50.0
    assert health["state"] == "down"  # latest regular check failed (H5)


def test_no_regular_checks_honest_nulls(db_session) -> None:
    project, monitor = _project_monitor(db_session)
    # Only smoke evidence exists: no monitoring samples yet.
    _check(db_session, monitor, ok=True, latency_ms=100, is_smoke=True)
    _check(db_session, monitor, ok=False, latency_ms=100, is_smoke=True)
    db_session.commit()

    health = project_health(db_session, project, now=NOW)
    assert health["state"] == "unknown"
    assert health["uptime_24h"] is None
    assert health["uptime_7d"] is None
    assert health["latency_median_ms"] is None
    assert health["latency_p95_ms"] is None
    assert health["open_incidents"] == 0


def test_health_unknown_when_latest_check_stale(db_session) -> None:
    from datetime import UTC, datetime, timedelta

    from app.deploywatch.models import Check, Monitor, Project
    from app.deploywatch.services import project_health

    project = Project(name="Demo", github_owner="o", github_repo="r",
                      production_url="https://example.com")
    db_session.add(project); db_session.commit()
    monitor = Monitor(project_id=project.id, name="home", url="https://example.com")
    db_session.add(monitor); db_session.commit()
    db_session.add(Check(monitor_id=monitor.id, ok=True, status_code=200,
                         latency_ms=100, checked_at=datetime.now(UTC) - timedelta(hours=3)))
    db_session.commit()
    health = project_health(db_session, project)
    assert health["state"] == "unknown"


def test_health_down_when_latest_check_failed(db_session) -> None:
    from datetime import UTC, datetime

    from app.deploywatch.models import Check, Monitor, Project
    from app.deploywatch.services import project_health

    project = Project(name="Demo", github_owner="o", github_repo="r",
                      production_url="https://example.com")
    db_session.add(project); db_session.commit()
    monitor = Monitor(project_id=project.id, name="home", url="https://example.com")
    db_session.add(monitor); db_session.commit()
    db_session.add(Check(monitor_id=monitor.id, ok=False, status_code=500,
                         latency_ms=100, checked_at=datetime.now(UTC)))
    db_session.commit()
    health = project_health(db_session, project)
    assert health["state"] == "down"
    assert health["uptime_24h"] == 0.0
