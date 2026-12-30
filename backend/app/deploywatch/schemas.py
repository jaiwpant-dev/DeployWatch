"""Request/response shapes mirroring docs/API-CONTRACT.md."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite returns naive datetimes; they are UTC.
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    github_url: str
    production_url: str


class MonitorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    url: str
    expected_status: int = 200
    keyword: str | None = None
