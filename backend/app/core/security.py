"""MVP write access key and checker cron secret.

Write endpoints require the X-Access-Key header when an access key is
configured (DEPLOYWATCH_ACCESS_KEY), unless public demo mode is on
(DEPLOYWATCH_PUBLIC_ACCESS=true), in which case writes are open to
everyone and the dashboard shows no key panel. Public mode is a
deliberate, reversible deployment choice; unset access key without
public mode is intended for local development only. The internal checker endpoint is stricter: it is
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
    if settings.public_access:
        return
    expected = settings.access_key
    if expected is None:
        return
    if x_access_key is None or not secrets.compare_digest(x_access_key, expected):
        raise ApiError(401, "unauthorized", "A valid X-Access-Key header is required.")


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
