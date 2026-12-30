"""Environment-backed configuration.

Secrets live in environment variables only. Names match .env.example.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./deploywatch.db"
    access_key: str | None = None
    cron_secret: str | None = None
    checker_interval_seconds: int = 300
    check_timeout_seconds: float = 10.0
    cold_start_threshold_ms: int = 10_000
    suspected_deployment_window_hours: int = 24

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.environ.get("DATABASE_URL") or cls.database_url,
            # DEPLOYWATCH_ACCESS_KEY is the documented name; ACCESS_KEY is
            # accepted as a fallback for simple hosting setups.
            access_key=os.environ.get("DEPLOYWATCH_ACCESS_KEY")
            or os.environ.get("ACCESS_KEY")
            or None,
            cron_secret=os.environ.get("DEPLOYWATCH_CRON_SECRET") or None,
        )


settings = Settings.from_env()
