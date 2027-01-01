from datetime import UTC, datetime, timedelta

from app.deploywatch import checker
from app.deploywatch.models import Check, Monitor


def test_internal_requires_cron_secret(client) -> None:
    assert client.post("/internal/run-due-checks").status_code == 401
    bad = client.post(
        "/internal/run-due-checks", headers={"X-Cron-Secret": "wrong"}
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "unauthorized"


def test_internal_runs_due_checks_once(client, project, monkeypatch) -> None:
    monkeypatch.setattr("app.deploywatch.routes.validate_public_url", lambda url: url)
    created = client.post(
        f"/projects/{project['id']}/monitors",
        json={"name": "health", "url": "https://example.onrender.com/health"},
    )
    assert created.status_code == 201
    monkeypatch.setattr(checker, "_fetch", lambda monitor, client: (True, 200, None))
    headers = {"X-Cron-Secret": "test-cron-secret"}
    first = client.post("/internal/run-due-checks", headers=headers)
    assert first.status_code == 200
    assert first.json() == {"checked": 1, "opened_incidents": 0, "closed_incidents": 0}
    second = client.post("/internal/run-due-checks", headers=headers)
    assert second.json()["checked"] == 0  # idempotent: nothing due again


def test_health_median_p95_excludes_cold_starts(client, project, db_session) -> None:
    monitor = Monitor(
        project_id=project["id"], name="health",
        url="https://example.onrender.com/health",
    )
    db_session.add(monitor)
    db_session.commit()
    now = datetime.now(UTC)
    for latency, cold in [(100, False), (200, False), (300, False), (400, False),
                          (45_000, True)]:
        db_session.add(
            Check(
                monitor_id=monitor.id, checked_at=now - timedelta(minutes=5),
                ok=True, status_code=200, latency_ms=latency, cold_start=cold,
            )
        )
    db_session.commit()
    health = client.get(f"/projects/{project['id']}").json()["health"]
    assert health["latency_median_ms"] == 250
    assert health["latency_p95_ms"] == 400  # cold start excluded from the band
    assert health["uptime_24h"] == 100.0
    assert health["state"] == "up"


def test_internal_due_checks_run_before_smoke_sweep(client, monkeypatch) -> None:
    """Regression: sweep-first could starve a checking cycle.

    The sweep is synchronous with retry delays/timeouts; running it
    before due checks delayed (or, on trigger timeout, skipped) the
    checks that open incidents for a new down website.
    """
    order = []
    monkeypatch.setattr(
        "app.deploywatch.routes.run_due_checks",
        lambda db: order.append("checks")
        or {"checked": 0, "opened_incidents": 0, "closed_incidents": 0},
    )
    monkeypatch.setattr(
        "app.deploywatch.routes.sweep_pending_smoke",
        lambda db: order.append("sweep") or {},
    )
    resp = client.post(
        "/internal/run-due-checks", headers={"X-Cron-Secret": "test-cron-secret"}
    )
    assert resp.status_code == 200
    assert order == ["checks", "sweep"]


def test_internal_sweep_failure_does_not_mask_checks(client, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.deploywatch.routes.run_due_checks",
        lambda db: {"checked": 2, "opened_incidents": 1, "closed_incidents": 0},
    )

    def _boom(db):
        raise RuntimeError("sweep exploded")

    monkeypatch.setattr("app.deploywatch.routes.sweep_pending_smoke", _boom)
    resp = client.post(
        "/internal/run-due-checks", headers={"X-Cron-Secret": "test-cron-secret"}
    )
    assert resp.status_code == 200
    assert resp.json() == {"checked": 2, "opened_incidents": 1, "closed_incidents": 0}
