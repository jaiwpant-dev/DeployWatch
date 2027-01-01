"""Deployment chart timeline: bucket math, gaps, cold starts, suspicion."""

from datetime import UTC, datetime, timedelta

import httpx

from app.deploywatch import checker
from app.deploywatch.models import Check, Deployment, Incident, Monitor, Project
from app.deploywatch.timeline import project_timeline

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def _seed(db):
    project = Project(
        name="Demo",
        github_owner="owner",
        github_repo="repo",
        production_url="https://example.onrender.com",
    )
    db.add(project)
    db.flush()
    monitor = Monitor(
        project_id=project.id, name="API", url="https://example.onrender.com/health"
    )
    db.add(monitor)
    db.flush()
    return project, monitor


def _check(db, monitor, at, latency, ok=True, cold=False, deployment_id=None, is_smoke=False):
    db.add(
        Check(
            monitor_id=monitor.id,
            checked_at=at,
            ok=ok,
            status_code=200 if ok else 500,
            latency_ms=latency,
            cold_start=cold,
            error_type=None if ok else "http",
            deployment_id=deployment_id,
            is_smoke=is_smoke,
        )
    )


def _deployment(db, project, sha, at, smoke="passed", previous=None):
    deployment = Deployment(
        project_id=project.id,
        commit_sha=sha,
        previous_sha=previous,
        branch="main",
        source="webhook",
        deployed_at=at,
        created_at=at,
        smoke_status=smoke,
    )
    db.add(deployment)
    db.flush()
    return deployment


def test_bucket_math_cold_exclusion_and_gap(db_session):
    project, monitor = _seed(db_session)
    start = NOW - timedelta(hours=24)
    # Bucket 0: four good samples -> median 250, p95 400 (nearest rank).
    for minutes, latency in [(5, 100), (15, 200), (25, 300), (35, 400)]:
        _check(db_session, monitor, start + timedelta(minutes=minutes), latency)
    # A 45s cold start in the same bucket: excluded, but marked.
    _check(db_session, monitor, start + timedelta(minutes=45), 45000, cold=True)
    # A fast failure and a smoke check must not enter the band either.
    _check(db_session, monitor, start + timedelta(minutes=50), 10, ok=False)
    deployment = _deployment(db_session, project, "a" * 40, start + timedelta(hours=2))
    _check(
        db_session,
        monitor,
        start + timedelta(minutes=55),
        9999,
        deployment_id=deployment.id,
        is_smoke=True,
    )
    db_session.commit()

    body = project_timeline(db_session, project, "24h", now=NOW)
    # 15-minute buckets: 96 points over a day, so each checker run
    # visibly adds to the graph instead of one point per hour.
    assert body["bucket_seconds"] == 900
    assert len(body["latency_buckets"]) == 96

    # Bucket 0 (0-15m): one good sample.
    first = body["latency_buckets"][0]
    assert first["median_ms"] == 100
    assert first["sample_count"] == 1
    # Bucket 1 (15-30m): two samples -> median 250, p95 300.
    second = body["latency_buckets"][1]
    assert second["median_ms"] == 250
    assert second["p95_ms"] == 300
    assert second["sample_count"] == 2
    # Bucket 3 (45-60m): cold start marked/excluded, failure counted,
    # smoke check excluded from the count entirely.
    third = body["latency_buckets"][3]
    assert third["check_count"] == 2
    assert third["failed_count"] == 1
    assert third["cold_start_count"] == 1
    assert len(third["cold_start_marks"]) == 1

    # Bucket 4 has no checks at all: a preserved gap, not a zero.
    gap = body["latency_buckets"][4]
    assert gap["median_ms"] is None
    assert gap["p95_ms"] is None
    assert gap["sample_count"] == 0
    assert gap["check_count"] == 0


def test_one_hour_five_minute_buckets(db_session):
    project, monitor = _seed(db_session)
    # One check per 5-minute checker run: each lands in its own bucket.
    for minutes, latency in [(50, 100), (40, 120), (30, 140), (5, 160)]:
        _check(db_session, monitor, NOW - timedelta(minutes=minutes), latency)
    db_session.commit()
    body = project_timeline(db_session, project, "1h", now=NOW)
    assert body["bucket_seconds"] == 300
    assert len(body["latency_buckets"]) == 12
    filled = [b for b in body["latency_buckets"] if b["median_ms"] is not None]
    assert [b["median_ms"] for b in filled] == [100, 120, 140, 160]


def test_seven_day_buckets(db_session):
    project, monitor = _seed(db_session)
    _check(db_session, monitor, NOW - timedelta(hours=1), 300)
    db_session.commit()
    body = project_timeline(db_session, project, "7d", now=NOW)
    assert body["bucket_seconds"] == 6 * 3600
    assert len(body["latency_buckets"]) == 28
    assert body["latency_buckets"][-1]["median_ms"] == 300


def test_thirty_day_buckets(db_session):
    project, monitor = _seed(db_session)
    _check(db_session, monitor, NOW - timedelta(days=20), 250)
    _check(db_session, monitor, NOW - timedelta(hours=1), 300)
    db_session.commit()
    body = project_timeline(db_session, project, "30d", now=NOW)
    assert body["bucket_seconds"] == 24 * 3600
    assert len(body["latency_buckets"]) == 30
    assert body["latency_buckets"][-1]["median_ms"] == 300
    # The 20-day-old check lands in its own daily bucket; gaps stay null.
    assert any(b["median_ms"] == 250 for b in body["latency_buckets"])
    assert any(b["median_ms"] is None for b in body["latency_buckets"])


def test_suspected_labelling_and_window(db_session):
    project, monitor = _seed(db_session)
    start = NOW - timedelta(hours=24)
    old = _deployment(
        db_session, project, "b" * 40, start - timedelta(hours=3), smoke="passed"
    )
    suspected = _deployment(
        db_session,
        project,
        "c" * 40,
        start + timedelta(hours=4),
        smoke="passed",
        previous="b" * 40,
    )
    failed = _deployment(
        db_session,
        project,
        "d" * 40,
        start + timedelta(hours=8),
        smoke="failed",
        previous="c" * 40,
    )
    incident = Incident(
        monitor_id=monitor.id,
        opened_at=start + timedelta(hours=5),
        closed_at=None,
        suspected_deployment_id=suspected.id,
        opening_check={"checked_at": "2026-12-29T17:00:00Z", "status_code": 500},
        closing_check=None,
    )
    # Opened before the window, still open: overlaps, so it is included.
    overlapping = Incident(
        monitor_id=monitor.id,
        opened_at=start - timedelta(hours=2),
        closed_at=None,
        suspected_deployment_id=old.id,
        opening_check={"checked_at": "2026-12-29T10:00:00Z", "status_code": 500},
        closing_check=None,
    )
    # Closed before the window: excluded.
    stale = Incident(
        monitor_id=monitor.id,
        opened_at=start - timedelta(hours=5),
        closed_at=start - timedelta(hours=4),
        suspected_deployment_id=None,
        opening_check={"checked_at": "2026-12-29T07:00:00Z", "status_code": 500},
        closing_check={"checked_at": "2026-12-29T08:00:00Z", "status_code": 200},
    )
    db_session.add_all([incident, overlapping, stale])
    db_session.commit()

    body = project_timeline(db_session, project, "24h", now=NOW)
    deployments = {d["id"]: d for d in body["deployments"]}
    # The pre-window deployment is not a node, even though suspected.
    assert set(deployments) == {suspected.id, failed.id}
    assert deployments[suspected.id]["suspected"] is True
    assert deployments[suspected.id]["suspected_by_incident_ids"] == [incident.id]
    assert deployments[suspected.id]["smoke_status"] == "passed"
    assert deployments[suspected.id]["compare_range"] == {
        "base_sha": "b" * 40,
        "head_sha": "c" * 40,
    }
    assert deployments[suspected.id]["changed_files"] is None
    assert deployments[failed.id]["suspected"] is False
    assert deployments[failed.id]["smoke_status"] == "failed"

    incidents = {i["id"]: i for i in body["incidents"]}
    assert set(incidents) == {incident.id, overlapping.id}
    assert incidents[incident.id]["label"] == "suspected"
    assert incidents[incident.id]["suspected_deployment_id"] == suspected.id
    assert incidents[incident.id]["opening_check"]["status_code"] == 500


def test_timeline_endpoint_shape_and_errors(client, project):
    response = client.get(f"/projects/{project['id']}/timeline?range=24h")
    assert response.status_code == 200
    body = response.json()
    assert body["range"] == "24h"
    assert body["deployments"] == []
    assert body["incidents"] == []
    assert len(body["latency_buckets"]) == 96
    assert all(b["median_ms"] is None for b in body["latency_buckets"])

    hour = client.get(f"/projects/{project['id']}/timeline?range=1h")
    assert hour.status_code == 200
    assert hour.json()["bucket_seconds"] == 300
    assert len(hour.json()["latency_buckets"]) == 12

    month = client.get(f"/projects/{project['id']}/timeline?range=30d")
    assert month.status_code == 200
    assert month.json()["range"] == "30d"
    assert month.json()["bucket_seconds"] == 24 * 3600
    assert len(month.json()["latency_buckets"]) == 30

    assert client.get("/projects/nope/timeline").status_code == 404
    bad = client.get(f"/projects/{project['id']}/timeline?range=90d")
    assert bad.status_code == 422


def test_regular_checker_check_stamped_with_deployment_enters_band(
    db_session, monkeypatch
):
    """Regression (PR #5 review): the regular checker stamps the latest
    deployment on ordinary checks. Filtering the band on
    deployment_id IS NULL therefore emptied the chart after the first
    deployment. End-to-end through the checker, not direct inserts."""
    monkeypatch.setattr(checker, "validate_public_url", lambda url: url)
    project, monitor = _seed(db_session)
    deployment = _deployment(db_session, project, "e" * 40, NOW - timedelta(hours=2))
    db_session.commit()
    client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text="ok"))
    )

    regular, _, _ = checker.run_monitor_check(
        db_session, monitor, client=client, now=NOW - timedelta(minutes=30)
    )
    assert regular.deployment_id == deployment.id  # stamped, as in production
    assert regular.is_smoke is False

    smoke, _, _ = checker.run_monitor_check(
        db_session,
        monitor,
        client=client,
        now=NOW - timedelta(minutes=20),
        deployment_id=deployment.id,
        drive_incidents=False,
        is_smoke=True,
    )
    assert smoke.is_smoke is True

    body = project_timeline(db_session, project, "24h", now=NOW)
    bucket = body["latency_buckets"][-2]  # 15-min bucket holding NOW-30m
    assert bucket["check_count"] == 1  # regular in, smoke out
    assert bucket["sample_count"] == 1
    assert bucket["median_ms"] is not None


def test_new_check_adds_fresh_point_at_live_edge(db_session):
    """A check recorded minutes ago must appear in the newest bucket,
    so the graph visibly grows as the checker runs."""
    project, monitor = _seed(db_session)
    _check(db_session, monitor, NOW - timedelta(minutes=3), 123)
    db_session.commit()
    body = project_timeline(db_session, project, "24h", now=NOW)
    last = body["latency_buckets"][-1]
    assert last["check_count"] == 1
    assert last["median_ms"] == 123
    # The bucket before it is still an honest gap.
    assert body["latency_buckets"][-2]["median_ms"] is None
