"""Request/response shapes mirroring docs/API-CONTRACT.md."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator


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


class DeploymentCreate(BaseModel):
    commit_sha: str = Field(min_length=7, max_length=64)
    branch: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=500)
    message: str | None = Field(default=None, max_length=1000)
    source: str = "manual"
    deployed_at: datetime | None = None

    @field_validator("commit_sha")
    @classmethod
    def _hex_sha(cls, value: str) -> str:
        value = value.strip().lower()
        if any(ch not in "0123456789abcdef" for ch in value):
            raise ValueError("commit_sha must be a hexadecimal git SHA")
        return value

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        if value not in ("manual", "webhook"):
            raise ValueError("source must be 'manual' or 'webhook'")
        return value
