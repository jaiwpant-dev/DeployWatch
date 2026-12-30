import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core.config import settings
from app.deploywatch import checker, routes
from app.deploywatch import deployments as deployments_module
from app.deploywatch.models import (
    Check,
    Deployment,
    Incident,
    Monitor,
    Project,
    WebhookEvent,
)

SHA1 = "a" * 40
SHA2 = "b" * 40


@pytest.fixture(autouse=True)
def _no_dns_and_no_background(monkeypatch):
    monkeypatch.setattr(checker, "validate_public_url", lambda url: url)
    monkeypatch.setattr(routes, "validate_public_url", lambda url: url)
    scheduled = []
    monkeypatch.setattr(
        routes, "_schedule_smoke", lambda background, deployment_id: scheduled.append(deployment_id)
    )
    return scheduled


def _monitor(db_session, project_id, name="health"):
    monitor = Monitor(
        project_id=project_id, name=name,
        url="https://example.onrender.com/health", expected_status=200, keyword="ok",
    )
    db_session.add(monitor)
    db_session.commit()
    return monitor


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# --- manual deployments ----------------------------------------------------

def test_record_and_list_deployments_newest_first(client, project, _no_dns_and_no_background):
    first = client.post(
        f"/projects/{project['id']}/deployments",
        json={"commit_sha": SHA1, "branch": "main", "note": "first"},
    )
    assert first.status_code == 201
    body = first.json()
    assert body["source"] == "manual"
    assert body["previous_sha"] is None
    assert body["smoke_status"] == "pending"
    assert body["smoke_checks"] == []

    second = client.post(
        f"/projects/{project['id']}/deployments",
        json={"commit_sha": SHA2, "branch": "main", "message": "fix thing",
              "deployed_at": "2026-12-30T10:00:00Z"},
    )
    assert second.status_code == 201
    assert second.json()["previous_sha"] == SHA1
    assert second.json()["message"] == "fix thing"

    listed = client.get(f"/projects/{project['id']}/deployments").json()["deployments"]
    assert [d["commit_sha"] for d in listed] == [SHA2, SHA1]
    assert _no_dns_and_no_background == [body["id"], second.json()["id"]]

    detail = client.get(f"/projects/{project['id']}").json()
    assert detail["latest_deployment"]["commit_sha"] == SHA2


def test_record_deployment_rejects_bad_sha_and_missing_project(client, project):
    bad = client.post(
        f"/projects/{project['id']}/deployments", json={"commit_sha": "not-a-sha!"}
    )
    assert bad.status_code == 422
    missing = client.post("/projects/nope/deployments", json={"commit_sha": SHA1})
    assert missing.status_code == 404
    assert client.get("/projects/nope/deployments").status_code == 404


def test_list_projects_with_health(client, project):
    listed = client.get("/projects").json()["projects"]
    assert [p["id"] for p in listed] == [project["id"]]
    assert listed[0]["health"]["state"] == "unknown"


# --- smoke checks ----------------------------------------------------------

def _deployment(db_session, project_id):
    deployment = Deployment(
        project_id=project_id, commit_sha=SHA1, smoke_status="pending", smoke_checks=[]
    )
    db_session.add(deployment)
    db_session.commit()
    return deployment


def test_smoke_pass_records_checks_and_prev_latency(client, project, db_session):
    monitor = _monitor(db_session, project["id"])
    db_session.add(Check(monitor_id=monitor.id, ok=True, status_code=200, latency_ms=321))
    db_session.commit()
    deployment = _deployment(db_session, project["id"])
    sleeps = []
    result = deployments_module.run_smoke_checks(
        db_session, deployment,
        client=_client(lambda req: httpx.Response(200, text="ok")),
        sleep=sleeps.append, initial_delay=0, retry_delay=0,
    )
    assert result.smoke_status == "passed"
    assert result.smoke_attempts == 1
    assert result.smoke_checked_at is not None
    assert sleeps == []  # zero delays injected: no waiting in tests
    (entry,) = result.smoke_checks
    assert entry["ok"] is True and entry["prev_latency_ms"] == 321
    check = db_session.query(Check).filter(Check.deployment_id == deployment.id).one()
    assert check.ok


def test_smoke_retries_then_passes_and_never_opens_incident(client, project, db_session):
    monitor = _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        # Old version still serving / not live yet, then the new one answers.
        return httpx.Response(503, text="warming") if calls["n"] < 3 else httpx.Response(200, text="ok")

    sleeps = []
    result = deployments_module.run_smoke_checks(
        db_session, deployment, client=_client(handler),
        sleep=sleeps.append, initial_delay=60, retry_delay=30, max_attempts=3,
    )
    assert result.smoke_status == "passed"
    assert result.smoke_attempts == 3
    assert sleeps == [60, 30, 30]  # delay + retry spacing, recorded not waited
    # Smoke retries must not drive incidents or consecutive counters.
    assert db_session.query(Incident).count() == 0
    db_session.refresh(monitor)
    assert monitor.consecutive_failures == 0


def test_smoke_failure_after_all_attempts_is_definite(client, project, db_session):
    _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])
    result = deployments_module.run_smoke_checks(
        db_session, deployment,
        client=_client(lambda req: httpx.Response(500, text="boom")),
        sleep=lambda s: None, initial_delay=0, retry_delay=0, max_attempts=3,
    )
    assert result.smoke_status == "failed"
    assert result.smoke_attempts == 3
    assert result.smoke_checks[0]["status_code"] == 500
    assert db_session.query(Incident).count() == 0


def test_smoke_slow_pass_counts_as_pass(client, project, db_session, monkeypatch):
    _monitor(db_session, project["id"])
    deployment = _deployment(db_session, project["id"])
    ticks = iter([1000.0, 1045.0])  # 45s cold-start wake, then success
    # Replace checker's time reference only; patching time.monotonic itself
    # would break the test client's own timers.
    from types import SimpleNamespace
    monkeypatch.setattr(checker, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    result = deployments_module.run_smoke_checks(
        db_session, deployment,
        client=_client(lambda req: httpx.Response(200, text="ok")),
        sleep=lambda s: None, initial_delay=0, retry_delay=0,
    )
    assert result.smoke_status == "passed"
    assert result.smoke_checks[0]["cold_start"] is True


def test_smoke_without_monitors_stays_pending(client, project, db_session):
    deployment = _deployment(db_session, project["id"])
    result = deployments_module.run_smoke_checks(
        db_session, deployment, sleep=lambda s: None, initial_delay=0, retry_delay=0
    )
    assert result.smoke_status == "pending"  # never a fake pass
    assert result.smoke_attempts == 0


def test_smoke_defaults_match_timing_rule():
    assert settings.smoke_initial_delay_seconds == 60.0
    assert settings.smoke_retry_delay_seconds == 30.0
    assert settings.smoke_max_attempts == 3


def test_incident_suspects_recorded_deployment(client, project, db_session):
    monitor = _monitor(db_session, project["id"])
    now = datetime.now(UTC)
    deployment, created = deployments_module.create_deployment(
        db_session, db_session.get(Project, project["id"]),
        commit_sha=SHA1, deployed_at=now - timedelta(minutes=10),
    )
    assert created
    failing = _client(lambda req: httpx.Response(500, text="err"))
    checker.run_monitor_check(db_session, monitor, client=failing, now=now)
    checker.run_monitor_check(db_session, monitor, client=failing, now=now)
    incident = db_session.query(Incident).one()
    assert incident.suspected_deployment_id == deployment.id


# --- GitHub webhook ---------------------------------------------------------

def _push_payload(branch="main", sha=SHA1, default="main"):
    return {
        "ref": f"refs/heads/{branch}",
        "after": sha,
        "deleted": False,
        "head_commit": {"message": "ship it", "timestamp": "2026-12-30T09:00:00Z"},
        "repository": {
            "name": "repo", "full_name": "owner/repo", "default_branch": default,
            "owner": {"login": "owner"},
        },
    }


def _post_webhook(client, payload, event="push", delivery="d-1", secret=None, sign=True):
    raw = json.dumps(payload).encode()
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery,
               "Content-Type": "application/json"}
    if secret and sign:
        headers["X-Hub-Signature-256"] = "sha256=" + hmac.new(
            secret.encode(), raw, hashlib.sha256
        ).hexdigest()
    return client.post("/webhooks/github", content=raw, headers=headers)


def test_webhook_push_creates_deployment_and_deduplicates(
    client, project, db_session, _no_dns_and_no_background
):
    response = _post_webhook(client, _push_payload())
    assert response.status_code == 202
    assert response.json() == {"received": True, "duplicate": False, "deployments": 1}
    deployment = db_session.query(Deployment).one()
    assert deployment.source == "webhook"
    assert deployment.commit_sha == SHA1
    assert deployment.branch == "main"
    assert deployment.message == "ship it"
    assert _no_dns_and_no_background == [deployment.id]
    event = db_session.query(WebhookEvent).one()
    assert event.delivery_id == "d-1" and event.processed_at is not None

    again = _post_webhook(client, _push_payload())
    assert again.status_code == 202
    assert again.json()["duplicate"] is True
    assert db_session.query(Deployment).count() == 1  # redelivery is a no-op


def test_webhook_ignores_other_events_and_branches(client, project, db_session):
    ping = _post_webhook(client, {"zen": "hi"}, event="ping", delivery="d-ping")
    assert ping.status_code == 202 and ping.json()["deployments"] == 0
    feature = _post_webhook(client, _push_payload(branch="feature-x"), delivery="d-feat")
    assert feature.status_code == 202 and feature.json()["deployments"] == 0
    unknown_repo = _push_payload()
    unknown_repo["repository"]["name"] = "other"
    unknown_repo["repository"]["full_name"] = "owner/other"
    resp = _post_webhook(client, unknown_repo, delivery="d-other")
    assert resp.status_code == 202 and resp.json()["deployments"] == 0
    assert db_session.query(Deployment).count() == 0
    assert db_session.query(WebhookEvent).count() == 3  # all stored


def test_webhook_deployment_status_success_only(client, project, db_session):
    payload = {
        "deployment": {"sha": SHA2, "ref": "main", "environment": "production",
                       "description": "release"},
        "deployment_status": {"state": "success", "updated_at": "2026-12-30T11:00:00Z"},
        "repository": {"name": "repo", "full_name": "owner/repo",
                       "owner": {"login": "owner"}},
    }
    resp = _post_webhook(client, payload, event="deployment_status", delivery="d-ds1")
    assert resp.status_code == 202 and resp.json()["deployments"] == 1
    deployment = db_session.query(Deployment).one()
    assert deployment.commit_sha == SHA2 and deployment.source == "webhook"

    payload["deployment_status"]["state"] = "failure"
    resp = _post_webhook(client, payload, event="deployment_status", delivery="d-ds2")
    assert resp.json()["deployments"] == 0
    payload["deployment_status"]["state"] = "success"
    payload["deployment"]["environment"] = "preview"
    resp = _post_webhook(client, payload, event="deployment_status", delivery="d-ds3")
    assert resp.json()["deployments"] == 0
    assert db_session.query(Deployment).count() == 1


def test_webhook_signature_enforced_when_secret_set(client, project, db_session):
    object.__setattr__(settings, "github_webhook_secret", "whsec-test")
    try:
        unsigned = _post_webhook(client, _push_payload(), delivery="d-u")
        assert unsigned.status_code == 401
        bad = _post_webhook(client, _push_payload(), delivery="d-b", secret="wrong")
        assert bad.status_code == 401
        good = _post_webhook(client, _push_payload(), delivery="d-g", secret="whsec-test")
        assert good.status_code == 202 and good.json()["deployments"] == 1
        assert db_session.query(Deployment).count() == 1
    finally:
        object.__setattr__(settings, "github_webhook_secret", None)


# --- junior-review fixes: dedup, chain order, smoke isolation ---------------

def test_push_then_deployment_status_same_sha_one_deployment(
    client, project, db_session, _no_dns_and_no_background
):
    push = _post_webhook(client, _push_payload(sha=SHA1), delivery="d-push")
    assert push.status_code == 202 and push.json()["deployments"] == 1
    payload = {
        "deployment": {"sha": SHA1, "ref": "main", "environment": "production",
                       "description": "release"},
        "deployment_status": {"state": "success",
                              "updated_at": "2026-12-30T11:00:00Z"},
        "repository": {"name": "repo", "full_name": "owner/repo",
                       "owner": {"login": "owner"}},
    }
    status = _post_webhook(
        client, payload, event="deployment_status", delivery="d-status"
    )
    assert status.status_code == 202
    assert status.json()["deployments"] == 0  # no new deployment
    assert db_session.query(Deployment).count() == 1  # one timeline node
    deployment = db_session.query(Deployment).one()
    assert deployment.previous_sha is None  # chain never points at itself
    assert _no_dns_and_no_background == [deployment.id]  # smoke runs once
    event = (
        db_session.query(WebhookEvent)
        .filter(WebhookEvent.delivery_id == "d-status")
        .one()
    )
    assert "duplicate" in event.result


def test_manual_duplicate_sha_returns_existing(
    client, project, db_session, _no_dns_and_no_background
):
    first = client.post(
        f"/projects/{project['id']}/deployments", json={"commit_sha": SHA1}
    )
    assert first.status_code == 201
    again = client.post(
        f"/projects/{project['id']}/deployments",
        json={"commit_sha": SHA1.upper(), "note": "re-record"},
    )
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert db_session.query(Deployment).count() == 1
    assert _no_dns_and_no_background == [first.json()["id"]]  # no 2nd smoke


def test_previous_sha_follows_creation_order_not_deployed_at(client, project):
    # Older head-commit timestamps recorded later must not invert the chain.
    sha_c = "c" * 40
    a = client.post(
        f"/projects/{project['id']}/deployments",
        json={"commit_sha": SHA1, "deployed_at": "2026-12-30T12:00:00Z"},
    ).json()
    b = client.post(
        f"/projects/{project['id']}/deployments",
        json={"commit_sha": SHA2, "deployed_at": "2026-12-30T09:00:00Z"},
    ).json()
    c = client.post(
        f"/projects/{project['id']}/deployments",
        json={"commit_sha": sha_c, "deployed_at": "2026-12-30T08:00:00Z"},
    ).json()
    assert a["previous_sha"] is None
    assert b["previous_sha"] == SHA1
    assert c["previous_sha"] == SHA2
    listed = client.get(f"/projects/{project['id']}/deployments").json()["deployments"]
    assert [d["commit_sha"] for d in listed] == [sha_c, SHA2, SHA1]
    detail = client.get(f"/projects/{project['id']}").json()
    assert detail["latest_deployment"]["commit_sha"] == sha_c


def test_smoke_failure_leaves_monitor_state_unchanged(client, project, db_session):
    monitor = _monitor(db_session, project["id"])
    checked = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    monitor.current_state = "up"
    monitor.last_checked_at = checked
    monitor.consecutive_successes = 2
    monitor.consecutive_failures = 0
    db_session.commit()
    deployment = _deployment(db_session, project["id"])
    result = deployments_module.run_smoke_checks(
        db_session, deployment,
        client=_client(lambda req: httpx.Response(500, text="boom")),
        sleep=lambda s: None, initial_delay=0, retry_delay=0, max_attempts=3,
    )
    assert result.smoke_status == "failed"  # recorded against deployment
    db_session.refresh(monitor)
    assert monitor.current_state == "up"  # dashboard does not flip down
    last = monitor.last_checked_at
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    assert last == checked
    assert monitor.consecutive_failures == 0
    assert monitor.consecutive_successes == 2
    assert db_session.query(Incident).count() == 0
