"""Email alerts: transition-only, honest no-op, never break the checker."""

import logging
import smtplib
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import ClassVar

import httpx
import pytest

from app.deploywatch import alerts, checker
from app.deploywatch.models import Incident, Monitor, Project

SMTP_ENV = {
    "SMTP_HOST": "smtp.example.com",
    "SMTP_PORT": "587",
    "SMTP_USERNAME": "alerts@example.com",
    "SMTP_PASSWORD": "not-a-real-password",
    "SMTP_FROM": "alerts@example.com",
}


@pytest.fixture(autouse=True)
def _clean_alert_state(monkeypatch):
    alerts._sent_transitions.clear()
    for name in (
        "SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD",
        "SMTP_FROM", "SMTP_USE_TLS", "SMTP_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    yield
    alerts._sent_transitions.clear()


def _objects(owner_email="owner@example.com"):
    project = SimpleNamespace(name="Demo", owner_email=owner_email)
    monitor = SimpleNamespace(name="health", url="https://example.com/health")
    incident = SimpleNamespace(
        id="incident-1",
        opened_at=datetime(2027, 1, 1, tzinfo=UTC),
        closed_at=None,
        suspected_deployment_id="deployment-1",
    )
    check = SimpleNamespace(
        checked_at=datetime(2027, 1, 1, tzinfo=UTC), status_code=500, error_type="http"
    )
    return project, monitor, incident, check


class _FakeSMTP:
    instances: ClassVar[list] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.calls = []
        self.messages = []
        _FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, username, password):
        self.calls.append(("login", username))

    def send_message(self, message):
        self.messages.append(message)


@pytest.fixture()
def fake_smtp(monkeypatch):
    _FakeSMTP.instances = []
    monkeypatch.setattr(alerts.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(alerts.smtplib, "SMTP_SSL", _FakeSMTP)
    return _FakeSMTP


def test_unconfigured_smtp_is_honest_noop(fake_smtp, caplog):
    project, monitor, incident, check = _objects()
    with caplog.at_level(logging.INFO, logger="app.deploywatch.alerts"):
        sent = alerts.send_incident_alert(
            transition=alerts.OPENED, project=project, monitor=monitor,
            incident=incident, check=check, env={},
        )
    assert sent is False
    assert fake_smtp.instances == []
    assert "SMTP not configured" in caplog.text


def test_missing_owner_email_is_noop_even_when_configured(fake_smtp, caplog):
    project, monitor, incident, check = _objects(owner_email=None)
    # Project without the attribute at all (pre-integration model shape).
    del project.owner_email
    with caplog.at_level(logging.INFO, logger="app.deploywatch.alerts"):
        sent = alerts.send_incident_alert(
            transition=alerts.OPENED, project=project, monitor=monitor,
            incident=incident, check=check, env=SMTP_ENV,
        )
    assert sent is False
    assert fake_smtp.instances == []
    assert "no owner_email" in caplog.text


@pytest.mark.parametrize(
    "bad", ["not-an-email", "a@b.com\r\nBcc: x@y.com", "a b@c.com", ""]
)
def test_invalid_owner_email_rejected(fake_smtp, bad):
    project, monitor, incident, check = _objects(owner_email=bad)
    assert not alerts.send_incident_alert(
        transition=alerts.OPENED, project=project, monitor=monitor,
        incident=incident, check=check, env=SMTP_ENV,
    )
    assert fake_smtp.instances == []


def test_open_sends_with_starttls_and_dedupes_transition(fake_smtp):
    project, monitor, incident, check = _objects()
    assert alerts.send_incident_alert(
        transition=alerts.OPENED, project=project, monitor=monitor,
        incident=incident, check=check, env=SMTP_ENV,
    )
    server = fake_smtp.instances[0]
    assert (server.host, server.port) == ("smtp.example.com", 587)
    assert "starttls" in server.calls
    assert ("login", "alerts@example.com") in server.calls
    message = server.messages[0]
    assert message["To"] == "owner@example.com"
    assert message["From"] == "alerts@example.com"
    assert "Incident opened: Demo / health" in message["Subject"]
    body = message.get_content()
    assert "https://example.com/health" in body
    assert "suspicion based on timing, not proof" in body

    # Same transition again: deduped, no second email.
    assert not alerts.send_incident_alert(
        transition=alerts.OPENED, project=project, monitor=monitor,
        incident=incident, check=check, env=SMTP_ENV,
    )
    assert len(fake_smtp.instances) == 1

    # The close transition is a different transition: it emails.
    incident.closed_at = datetime(2027, 1, 1, 1, tzinfo=UTC)
    assert alerts.send_incident_alert(
        transition=alerts.CLOSED, project=project, monitor=monitor,
        incident=incident, check=check, env=SMTP_ENV,
    )
    assert len(fake_smtp.instances) == 2
    assert "Incident closed" in fake_smtp.instances[1].messages[0]["Subject"]


def test_port_465_uses_implicit_tls_without_starttls(fake_smtp):
    project, monitor, incident, check = _objects()
    env = {**SMTP_ENV, "SMTP_PORT": "465"}
    assert alerts.send_incident_alert(
        transition=alerts.OPENED, project=project, monitor=monitor,
        incident=incident, check=check, env=env,
    )
    assert fake_smtp.instances[0].port == 465
    assert "starttls" not in fake_smtp.instances[0].calls


def test_smtp_failure_returns_false_and_is_not_deduped(monkeypatch, caplog):
    project, monitor, incident, check = _objects()
    attempts = {"count": 0}

    class _FailingSMTP(_FakeSMTP):
        def send_message(self, message):
            attempts["count"] += 1
            raise smtplib.SMTPException("boom")

    monkeypatch.setattr(alerts.smtplib, "SMTP", _FailingSMTP)
    with caplog.at_level(logging.WARNING, logger="app.deploywatch.alerts"):
        assert not alerts.send_incident_alert(
            transition=alerts.OPENED, project=project, monitor=monitor,
            incident=incident, check=check, env=SMTP_ENV,
        )
    assert "email alert failed" in caplog.text
    # Failure is not marked sent: a retry of the transition is allowed.
    assert not alerts.send_incident_alert(
        transition=alerts.OPENED, project=project, monitor=monitor,
        incident=incident, check=check, env=SMTP_ENV,
    )
    assert attempts["count"] == 2


def test_partial_credentials_are_unconfigured(fake_smtp):
    project, monitor, incident, check = _objects()
    env = {"SMTP_HOST": "smtp.example.com", "SMTP_FROM": "a@example.com",
           "SMTP_USERNAME": "a@example.com"}  # password missing
    assert not alerts.send_incident_alert(
        transition=alerts.OPENED, project=project, monitor=monitor,
        incident=incident, check=check, env=env,
    )
    assert fake_smtp.instances == []


# --- Checker integration -------------------------------------------------


def _project_monitor(db_session, owner_email="owner@example.com") -> Monitor:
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
    # owner_email arrives with the auth/models slice; set it as a plain
    # attribute on the loaded relationship to prove the getattr seam
    # works before that column lands.
    monitor.project.owner_email = owner_email
    return monitor


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture()
def recorded_alerts(monkeypatch):
    calls = []

    def record(**kwargs):
        calls.append(kwargs)
        return True

    monkeypatch.setattr(checker, "validate_public_url", lambda url: url)
    monkeypatch.setattr(alerts, "send_incident_alert", record)
    return calls


def test_checker_alerts_only_on_open_and_close_transitions(db_session, recorded_alerts):
    monitor = _project_monitor(db_session)
    failing = _client(lambda req: httpx.Response(500, text="err"))
    passing = _client(lambda req: httpx.Response(200, text="ok"))

    checker.run_monitor_check(db_session, monitor, client=failing)
    assert recorded_alerts == []  # one failure: no incident, no email
    _, opened, _ = checker.run_monitor_check(db_session, monitor, client=failing)
    assert opened
    assert [c["transition"] for c in recorded_alerts] == [alerts.OPENED]
    assert recorded_alerts[0]["project"].owner_email == "owner@example.com"
    assert recorded_alerts[0]["incident"].id

    checker.run_monitor_check(db_session, monitor, client=failing)
    assert len(recorded_alerts) == 1  # still open: no repeat email

    checker.run_monitor_check(db_session, monitor, client=passing)
    assert len(recorded_alerts) == 1  # one success does not close
    _, _, closed = checker.run_monitor_check(db_session, monitor, client=passing)
    assert closed
    assert [c["transition"] for c in recorded_alerts] == [alerts.OPENED, alerts.CLOSED]

    checker.run_monitor_check(db_session, monitor, client=passing)
    assert len(recorded_alerts) == 2  # healthy checks never email


def test_checker_smoke_checks_never_alert(db_session, recorded_alerts):
    monitor = _project_monitor(db_session)
    failing = _client(lambda req: httpx.Response(500, text="err"))
    for _ in range(3):
        checker.run_monitor_check(
            db_session, monitor, client=failing, drive_incidents=False, is_smoke=True
        )
    assert recorded_alerts == []
    assert db_session.query(Incident).count() == 0


def test_alert_failure_never_breaks_checker(db_session, monkeypatch):
    monitor = _project_monitor(db_session)
    monkeypatch.setattr(checker, "validate_public_url", lambda url: url)

    def explode(**kwargs):
        raise RuntimeError("smtp exploded")

    monkeypatch.setattr(alerts, "send_incident_alert", explode)
    failing = _client(lambda req: httpx.Response(500, text="err"))
    checker.run_monitor_check(db_session, monitor, client=failing)
    check, opened, _ = checker.run_monitor_check(db_session, monitor, client=failing)
    assert opened and not check.ok
    assert db_session.query(Incident).count() == 1  # incident still persisted
