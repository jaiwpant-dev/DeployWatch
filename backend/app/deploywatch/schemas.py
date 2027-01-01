"""Request/response shapes mirroring docs/API-CONTRACT.md."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field, field_validator, model_validator

# Deliberately simple (no email-validator dependency): one @, no
# whitespace, a dotted domain. Deliverability is not verified in
# Phase 1; this only rejects obvious non-emails.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalized_email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL_RE.match(value):
        raise ValueError("must be a valid email address")
    return value


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite returns naive datetimes; they are UTC.
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _nonblank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    github_url: str = Field(min_length=1, max_length=500)
    production_url: str = Field(min_length=1, max_length=500)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _nonblank(value)


class ProjectUpdate(BaseModel):
    """Partial project edit for correcting demo data (name/production URL)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    production_url: str | None = Field(default=None, min_length=1, max_length=500)


class AuthRegister(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    # Upper bound caps scrypt input size; lower bound is the Phase 1
    # password policy (no composition rules, length only).
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return _normalized_email(value)


class AuthLogin(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    # No min_length here: a short candidate is simply a wrong
    # password (401), not a validation hint about the policy.
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return _normalized_email(value)


class MyProjectCreate(BaseModel):
    """Add-own-URL payload: a name and the public site to monitor."""

    name: str = Field(min_length=1, max_length=200)
    # 500 matches projects.production_url, which stores the same URL.
    url: str = Field(min_length=1, max_length=500)
    # Optional public repo, imported at creation so Code Maps works
    # immediately; import failure creates nothing (retry without it
    # or connect later from Code Maps).
    github_url: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _nonblank(value)

    @field_validator("url")
    @classmethod
    def _strip_url(cls, value: str) -> str:
        return _nonblank(value)

    @field_validator("github_url")
    @classmethod
    def _strip_github_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class MyProjectUpdate(BaseModel):
    """Edit-own-website payload: name and/or URL, at least one."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    url: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("name", "url")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return _nonblank(value) if value is not None else None

    @model_validator(mode="after")
    def _at_least_one(self):
        if self.name is None and self.url is None:
            raise ValueError("Provide a name, a URL, or both.")
        return self


class MonitorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=1000)
    expected_status: int = Field(default=200, ge=100, le=599)
    keyword: str | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _nonblank(value)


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

    @field_validator("deployed_at")
    @classmethod
    def _not_future(cls, value: datetime | None) -> datetime | None:
        if value is not None:
            moment = value if value.tzinfo else value.replace(tzinfo=UTC)
            if moment > datetime.now(UTC) + timedelta(minutes=5):
                raise ValueError("deployed_at must not be in the future")
        return value

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        if value not in ("manual", "webhook"):
            raise ValueError("source must be 'manual' or 'webhook'")
        return value


class RepositoryConnect(BaseModel):
    """Connect a public GitHub repository to an owned project."""

    github_url: str = Field(min_length=1, max_length=500)
