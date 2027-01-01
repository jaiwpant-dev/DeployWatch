"""MVP write access key and checker cron secret.

Reads are public. Write endpoints always require the X-Access-Key
header when an access key is configured (DEPLOYWATCH_ACCESS_KEY);
public demo mode (DEPLOYWATCH_PUBLIC_ACCESS=true) only makes reads
public and never opens writes or deletion. If public mode is on but
no access key is configured, writes are disabled (503) rather than
open to everyone. Unset access key without public mode is local
development only. The internal checker endpoint is stricter: it is
disabled (503) until DEPLOYWATCH_CRON_SECRET is configured.
"""

from __future__ import annotations

import secrets

from fastapi import Header

from app.core.config import settings
from app.core.errors import ApiError


def require_access_key(
    x_access_key: str | None = Header(default=None, alias="X-Access-Key"),
) -> None:
    expected = settings.access_key
    if expected is None:
        if settings.public_access:
            raise ApiError(
                503,
                "write_access_not_configured",
                "Writes are disabled until DEPLOYWATCH_ACCESS_KEY is set.",
            )
        return
    if x_access_key is None or not secrets.compare_digest(x_access_key, expected):
        raise ApiError(401, "unauthorized", "A valid X-Access-Key header is required.")


def has_valid_access_key(x_access_key: str | None) -> bool:
    """True only when a configured access key matches exactly.

    Unlike require_access_key this never raises and never treats an
    unconfigured key as a pass: callers combining access-key auth
    with another credential (e.g. the project owner) must not let
    "no key configured" silently authorise everyone.
    """
    expected = settings.access_key
    return (
        expected is not None
        and x_access_key is not None
        and secrets.compare_digest(x_access_key, expected)
    )


def require_cron_secret(
    x_cron_secret: str | None = Header(default=None, alias="X-Cron-Secret"),
) -> None:
    expected = settings.cron_secret
    if expected is None:
        raise ApiError(
            503,
            "cron_not_configured",
            "The checker endpoint is disabled until DEPLOYWATCH_CRON_SECRET is set.",
        )
    if x_cron_secret is None or not secrets.compare_digest(x_cron_secret, expected):
        raise ApiError(401, "unauthorized", "A valid X-Cron-Secret header is required.")
