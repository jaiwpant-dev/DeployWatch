"""Environment-backed configuration.

Secrets live in environment variables only. Names match .env.example.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _nonnegative_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value >= 0 else default


def _positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _positive_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./deploywatch.db"
    access_key: str | None = None
    # Public demo mode: reads are public; writes/delete always require
    # the access key. Public mode never opens writes.
    public_access: bool = False
    cron_secret: str | None = None
    # User auth (Phase 1 login + add-own-URL): HS256 signing secret for
    # bearer tokens. Env only, never a code default; auth endpoints
    # fail closed (503) until a >=32-char secret is set, in public
    # demo mode and locally alike (see app/core/auth.py).
    auth_secret: str | None = None
    auth_token_ttl_seconds: int = 86_400
    checker_interval_seconds: int = 300
    # Deliberately much longer than the cold-start threshold below: a
    # sleeping free-tier site can take 30-60s to wake and then answer
    # successfully. A timeout at or below the threshold would turn those
    # wakes into failures (and false incidents) and make cold_start
    # unreachable.
    check_timeout_seconds: float = 75.0
    cold_start_threshold_ms: int = 10_000
    suspected_deployment_window_hours: int = 24
    github_webhook_secret: str | None = None
    # One-click GitHub connect (GitHub App). All three must be set or
    # the connect endpoints fail closed with 503; see
    # docs/GITHUB-APP-SETUP.md. The private key is env-only.
    github_app_id: str | None = None
    github_app_slug: str | None = None
    github_app_private_key: str | None = None
    # Dashboard origin the GitHub App setup redirect returns to.
    frontend_url: str | None = None
    # Smoke-check timing rule (decided before Phase 2): a push webhook does
    # not mean the new deployment is live, so wait, then retry a bounded
    # number of times before declaring a definite smoke failure.
    smoke_initial_delay_seconds: float = 60.0
    smoke_retry_delay_seconds: float = 30.0
    smoke_max_attempts: int = 3
    # Durable smoke sweep: the internal checker run also rescues
    # deployments still "pending" this long after recording (the
    # in-process background task was lost to a restart/sleep). Aligned
    # with the initial delay above so a live background run is never
    # raced before its first attempt is even due; attempt claims (see
    # deploywatch/deployments.py) prevent double-runs after that.
    smoke_sweep_after_seconds: float = 60.0
    # Bounded batch per sweep so one internal call stays time-bounded
    # even after a long outage left many deployments pending.
    smoke_sweep_batch_size: int = 5
    # A claimed smoke attempt older than this is presumed abandoned
    # (process died mid-attempt) and may be reclaimed. Deliberately
    # generous: one attempt checks monitors sequentially and each can
    # take the full 75s check timeout waking a sleeping site.
    smoke_claim_stale_seconds: float = 600.0
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.environ.get("DATABASE_URL") or cls.database_url,
            # DEPLOYWATCH_ACCESS_KEY is the documented name; ACCESS_KEY is
            # accepted as a fallback for simple hosting setups.
            access_key=os.environ.get("DEPLOYWATCH_ACCESS_KEY")
            or os.environ.get("ACCESS_KEY")
            or None,
            public_access=_bool_env("DEPLOYWATCH_PUBLIC_ACCESS"),
            cron_secret=os.environ.get("DEPLOYWATCH_CRON_SECRET") or None,
            auth_secret=os.environ.get("DEPLOYWATCH_AUTH_SECRET") or None,
            auth_token_ttl_seconds=_positive_int_env(
                "DEPLOYWATCH_AUTH_TOKEN_TTL_SECONDS", cls.auth_token_ttl_seconds
            ),
            check_timeout_seconds=_positive_float_env(
                "DEPLOYWATCH_CHECK_TIMEOUT_SECONDS", cls.check_timeout_seconds
            ),
            github_webhook_secret=os.environ.get("GITHUB_WEBHOOK_SECRET") or None,
            github_app_id=os.environ.get("GITHUB_APP_ID") or None,
            github_app_slug=os.environ.get("GITHUB_APP_SLUG") or None,
            github_app_private_key=os.environ.get("GITHUB_APP_PRIVATE_KEY") or None,
            frontend_url=os.environ.get("DEPLOYWATCH_FRONTEND_URL") or None,
            smoke_initial_delay_seconds=_nonnegative_float_env(
                "DEPLOYWATCH_SMOKE_INITIAL_DELAY_SECONDS",
                cls.smoke_initial_delay_seconds,
            ),
            smoke_retry_delay_seconds=_nonnegative_float_env(
                "DEPLOYWATCH_SMOKE_RETRY_DELAY_SECONDS", cls.smoke_retry_delay_seconds
            ),
            smoke_max_attempts=_positive_int_env(
                "DEPLOYWATCH_SMOKE_MAX_ATTEMPTS", cls.smoke_max_attempts
            ),
            smoke_sweep_after_seconds=_nonnegative_float_env(
                "DEPLOYWATCH_SMOKE_SWEEP_AFTER_SECONDS",
                cls.smoke_sweep_after_seconds,
            ),
            smoke_sweep_batch_size=_positive_int_env(
                "DEPLOYWATCH_SMOKE_SWEEP_BATCH_SIZE", cls.smoke_sweep_batch_size
            ),
            smoke_claim_stale_seconds=_positive_float_env(
                "DEPLOYWATCH_SMOKE_CLAIM_STALE_SECONDS",
                cls.smoke_claim_stale_seconds,
            ),
            # DEPLOYWATCH_CORS_ORIGINS is the canonical name (docs,
            # render.yaml, .env.example); CORS_ORIGINS is accepted as a
            # fallback because the engine module used that name. Canonical
            # wins when both are set.
            cors_origins=tuple(
                origin.strip()
                for origin in (
                    os.environ.get("DEPLOYWATCH_CORS_ORIGINS")
                    or os.environ.get("CORS_ORIGINS", "")
                ).split(",")
                if origin.strip()
            )
            or cls.cors_origins,
        )


settings = Settings.from_env()
