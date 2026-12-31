"""Free email alerts on incident open/close transitions.

Stdlib only (``smtplib`` + ``email.message``): no paid provider and no
new dependency. Configuration is read from the environment at send time
(names only in the repo; values live in the hosting dashboard):

- ``SMTP_HOST`` / ``SMTP_PORT`` (default 587) / ``SMTP_USERNAME`` /
  ``SMTP_PASSWORD`` / ``SMTP_FROM`` (defaults to the username).
- ``SMTP_USE_TLS`` (default true): STARTTLS on plain ports; port 465
  always uses implicit TLS (``SMTP_SSL``). Set it to ``false`` only for
  a trusted local relay — never for a public provider.
- ``SMTP_TIMEOUT_SECONDS`` (default 10, clamped to 1-30) so a hung mail
  server can never stall the checker for long.

Recipient: ``getattr(project, "owner_email", None)``. The column/auth
integration lands in a separate slice; until a project actually carries
an ``owner_email`` this module is an honest no-op, and it stays a no-op
(logged, never faked) when SMTP is unconfigured.

Dedupe is by incident transition only: the checker calls this exactly
when an incident opens or closes (2 consecutive failures / successes),
never per check, and a process-local guard additionally suppresses a
repeat send for the same ``(incident_id, transition)`` after a
successful send. A failed send is not marked, so a later transition
retry is not suppressed. This function never raises: alerting must not
break checking.
"""

from __future__ import annotations

import logging
import os
import re
import smtplib
import ssl
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any

logger = logging.getLogger(__name__)

OPENED = "opened"
CLOSED = "closed"

# (incident_id, transition) pairs already emailed by this process.
_sent_transitions: set[tuple[str, str]] = set()
_sent_lock = threading.Lock()

_EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    username: str | None
    password: str | None
    sender: str
    use_tls: bool
    timeout_seconds: float


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _valid_email(value: Any) -> str | None:
    """Return a header-safe address, or None. Rejects CRLF injection."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or any(ch in candidate for ch in "\r\n"):
        return None
    _, parsed = parseaddr(candidate)
    if parsed != candidate or not _EMAIL_RE.match(candidate):
        return None
    return candidate


def _config_from_env(env: Mapping[str, str]) -> tuple[SmtpConfig | None, str]:
    host = _clean(env.get("SMTP_HOST"))
    username = _clean(env.get("SMTP_USERNAME"))
    password = env.get("SMTP_PASSWORD") or None
    sender = _valid_email(_clean(env.get("SMTP_FROM")) or username)
    if not host:
        return None, "SMTP_HOST is not set"
    if sender is None:
        return None, "SMTP_FROM (or SMTP_USERNAME) is not a valid email address"
    if bool(username) != bool(password):
        return None, "SMTP_USERNAME and SMTP_PASSWORD must be set together"
    try:
        port = int(_clean(env.get("SMTP_PORT")) or "587")
    except ValueError:
        return None, "SMTP_PORT is not a number"
    if not 1 <= port <= 65535:
        return None, "SMTP_PORT is out of range"
    try:
        timeout = float(_clean(env.get("SMTP_TIMEOUT_SECONDS")) or "10")
    except ValueError:
        timeout = 10.0
    use_tls = (_clean(env.get("SMTP_USE_TLS")) or "true").lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    return (
        SmtpConfig(
            host=host,
            port=port,
            username=username,
            password=password,
            sender=sender,
            use_tls=use_tls,
            timeout_seconds=min(30.0, max(1.0, timeout)),
        ),
        "",
    )


def owner_email(project: Any) -> str | None:
    """Project owner email if the auth/models slice has provided one."""
    return _valid_email(getattr(project, "owner_email", None))


def _header_text(value: Any, fallback: str) -> str:
    text = " ".join(str(value or "").split())  # collapses CR/LF too
    return (text or fallback)[:120]


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return None


def _build_message(
    *,
    transition: str,
    recipient: str,
    sender: str,
    project: Any,
    monitor: Any,
    incident: Any,
    check: Any,
) -> EmailMessage:
    project_name = _header_text(getattr(project, "name", None), "DeployWatch project")
    monitor_name = _header_text(getattr(monitor, "name", None), "monitor")
    verb = "opened" if transition == OPENED else "closed"
    message = EmailMessage()
    message["Subject"] = (
        f"[DeployWatch] Incident {verb}: {project_name} / {monitor_name}"
    )
    message["From"] = sender
    message["To"] = recipient

    when = _iso(
        getattr(incident, "opened_at" if transition == OPENED else "closed_at", None)
    ) or _iso(getattr(check, "checked_at", None))
    lines = [
        f"An incident {verb} for {project_name}.",
        "",
        f"Monitor: {monitor_name}",
        f"URL: {getattr(monitor, 'url', None) or 'unknown'}",
    ]
    if when:
        lines.append(f"{'Opened' if transition == OPENED else 'Closed'} at: {when}")
    status_code = getattr(check, "status_code", None)
    error_type = getattr(check, "error_type", None)
    if status_code is not None or error_type:
        lines.append(
            f"Transition check: status={status_code if status_code is not None else 'none'}"
            f", error={error_type or 'none'}"
        )
    incident_id = getattr(incident, "id", None)
    if incident_id:
        lines.append(f"Incident ID: {incident_id}")
    suspected = getattr(incident, "suspected_deployment_id", None)
    if transition == OPENED and suspected:
        lines.append(
            f"Suspected deployment ID: {suspected} "
            "(suspicion based on timing, not proof of cause)."
        )
    lines += [
        "",
        (
            "DeployWatch emails only on incident open/close transitions, "
            "not on every check."
        ),
    ]
    message.set_content("\n".join(lines) + "\n")
    return message


def _send(config: SmtpConfig, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if config.port == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(
            config.host, config.port, timeout=config.timeout_seconds, context=context
        )
    else:
        server = smtplib.SMTP(config.host, config.port, timeout=config.timeout_seconds)
    with server:
        server.ehlo()
        if config.port != 465 and config.use_tls:
            server.starttls(context=context)
            server.ehlo()
        if config.username:
            server.login(config.username, config.password or "")
        server.send_message(message)


def send_incident_alert(
    *,
    transition: str,
    project: Any,
    monitor: Any,
    incident: Any,
    check: Any = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Email the project owner about one incident transition.

    Returns True only when an email was actually sent. Unconfigured
    SMTP, a missing/invalid owner email, a duplicate transition, and
    any SMTP failure all return False and are logged honestly. Never
    raises, so the checker can call it unconditionally on a transition.
    """
    try:
        if transition not in {OPENED, CLOSED}:
            logger.warning("email alert skipped: unknown transition %r", transition)
            return False
        incident_id = getattr(incident, "id", None)
        dedupe_key = (str(incident_id), transition) if incident_id else None
        if dedupe_key is not None:
            with _sent_lock:
                if dedupe_key in _sent_transitions:
                    logger.info(
                        "email alert skipped: incident %s %s already emailed",
                        incident_id,
                        transition,
                    )
                    return False
        recipient = owner_email(project)
        if recipient is None:
            logger.info(
                "email alert skipped: incident %s %s, project has no owner_email",
                incident_id,
                transition,
            )
            return False
        config, reason = _config_from_env(os.environ if env is None else env)
        if config is None:
            logger.info(
                "email alert skipped: incident %s %s, SMTP not configured (%s)",
                incident_id,
                transition,
                reason,
            )
            return False
        message = _build_message(
            transition=transition,
            recipient=recipient,
            sender=config.sender,
            project=project,
            monitor=monitor,
            incident=incident,
            check=check,
        )
        _send(config, message)
    except Exception as exc:  # noqa: BLE001 - alerting must never break checking
        logger.warning(
            "email alert failed: incident %s %s (%s: %s)",
            getattr(incident, "id", None),
            transition,
            type(exc).__name__,
            exc,
        )
        return False
    if dedupe_key is not None:
        with _sent_lock:
            _sent_transitions.add(dedupe_key)
    logger.info("email alert sent: incident %s %s", incident_id, transition)
    return True
