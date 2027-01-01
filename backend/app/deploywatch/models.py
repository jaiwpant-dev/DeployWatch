"""DeployWatch data model.

IDs are UUID strings and timestamps are timezone-aware UTC, portable
between SQLite (local) and Postgres (Supabase). Checks are append-only
evidence; incidents keep JSON snapshots of their opening/closing checks
so the evidence survives even if check retention changes later.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class User(Base):
    """Registered user (email/password, Phase 1 login).

    Only a scrypt password hash is stored, never the password (see
    app/core/auth.py). Email is stored normalized (strip + lower) and
    is unique. Alembic 0005 creates the table in production;
    ``create_all`` adds it locally (new table only).
    """

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    # Bumped on logout: tokens carry the version they were issued
    # with, so incrementing revokes every outstanding token.
    token_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    # Persistent GitHub connection (one-click setup): the OAuth token
    # is stored encrypted only (app/core/token_crypto.py), never
    # plaintext, and cleared on disconnect. Null = not connected.
    github_token_encrypted: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    github_login: Mapped[str | None] = mapped_column(String(100), nullable=True)
    github_connected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    projects: Mapped[list[Project]] = relationship(back_populates="owner")


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200))
    # Null owner = the pre-login demo/admin projects: publicly readable,
    # writable only with the access key. A set owner is the registered
    # user who added the project and may delete it (and only it).
    owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", name="fk_projects_owner_id_users"),
        nullable=True,
        index=True,
    )
    # Null for URL-only projects a user adds without a GitHub repo;
    # engine/investigation paths must treat null as "no repository".
    github_owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    github_repo: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Set from the engine import's snapshot record for GitHub-backed
    # projects. Null for URL-only projects, which have no repository
    # snapshot (and no placeholder id pretending otherwise).
    repository_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    production_url: Mapped[str] = mapped_column(String(500))
    imported_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    owner: Mapped[User | None] = relationship(back_populates="projects")
    monitors: Mapped[list[Monitor]] = relationship(back_populates="project")

    @property
    def owner_email(self) -> str | None:
        """Alert recipient seam: owner's email, never exposed publicly."""
        if self.owner is not None:
            return self.owner.email
        return getattr(self, "_owner_email_override", None)

    @owner_email.setter
    def owner_email(self, value: str | None) -> None:
        # Test/legacy seam only; production reads through the owner row.
        self._owner_email_override = value

    deployments: Mapped[list[Deployment]] = relationship(back_populates="project")


class Monitor(Base):
    __tablename__ = "monitors"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(1000))
    expected_status: Mapped[int] = mapped_column(Integer, default=200)
    keyword: Mapped[str | None] = mapped_column(String(200), nullable=True)
    current_state: Mapped[str] = mapped_column(String(20), default="unknown")
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_successes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    project: Mapped[Project] = relationship(back_populates="monitors")
    checks: Mapped[list[Check]] = relationship(back_populates="monitor")


class Check(Base):
    __tablename__ = "checks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id"), index=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, index=True
    )
    ok: Mapped[bool] = mapped_column(Boolean)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cold_start: Mapped[bool] = mapped_column(Boolean, default=False)
    # Explicit smoke marker: deployment_id alone cannot identify smoke
    # checks, because the regular checker also stamps the latest
    # deployment on ordinary checks. Timeline/health latency evidence
    # filters on this, never on deployment_id. Alembic 0003 adds the
    # column to existing databases (create_all will not); migrate
    # before deploying code that selects it.
    is_smoke: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    error_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    deployment_id: Mapped[str | None] = mapped_column(
        ForeignKey("deployments.id"), nullable=True
    )

    monitor: Mapped[Monitor] = relationship(back_populates="checks")


class Deployment(Base):
    __tablename__ = "deployments"
    # One deployment per project + commit: a push webhook and a
    # deployment_status success for the same SHA are the same deployment.
    __table_args__ = (
        UniqueConstraint("project_id", "commit_sha", name="uq_deployment_project_sha"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    commit_sha: Mapped[str] = mapped_column(String(64))
    previous_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    message: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    deployed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    smoke_status: Mapped[str] = mapped_column(String(20), default="pending")
    smoke_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    smoke_attempts: Mapped[int] = mapped_column(Integer, default=0)
    # Last smoke attempt per monitor:
    # [{monitor_id, ok, status_code, latency_ms, prev_latency_ms, cold_start,
    #   error_type, checked_at}]
    smoke_checks: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    project: Mapped[Project] = relationship(back_populates="deployments")
    smoke_attempt_rows: Mapped[list[SmokeAttempt]] = relationship(
        back_populates="deployment"
    )


class SmokeAttempt(Base):
    """One claimed smoke-check attempt against a deployment.

    Durable claim/evidence row (new table, so ``create_all`` adds it to
    existing databases without altering ``deployments``; Alembic
    revision 0002 does the same in production). A row is inserted with
    status "running" before any monitor is checked: the unique
    (deployment_id, attempt_number) constraint is the claim, so a
    background task and a sweep — or two sweeps — can never run the
    same attempt twice. "abandoned" marks a claim whose process died
    mid-attempt and which a later sweep reclaimed after the stale
    timeout; abandoned attempts do not consume the attempt budget.
    """

    __tablename__ = "smoke_attempts"
    __table_args__ = (
        UniqueConstraint(
            "deployment_id",
            "attempt_number",
            name="uq_smoke_attempt_deployment_number",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    deployment_id: Mapped[str] = mapped_column(
        ForeignKey("deployments.id"), index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer)
    # running | passed | failed | abandoned
    status: Mapped[str] = mapped_column(String(20), default="running")
    # background | sweep — who claimed the attempt.
    source: Mapped[str] = mapped_column(String(20), default="background")
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Per-monitor results, same shape as Deployment.smoke_checks.
    results: Mapped[list] = mapped_column(JSON, default=list)

    deployment: Mapped[Deployment] = relationship(
        back_populates="smoke_attempt_rows"
    )


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id"), index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Suspicion, not blame: latest deployment inside the documented window.
    suspected_deployment_id: Mapped[str | None] = mapped_column(
        ForeignKey("deployments.id"), nullable=True
    )
    opening_check: Mapped[dict] = mapped_column(JSON)
    closing_check: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class WebhookEvent(Base):
    """A received GitHub webhook delivery, stored before processing.

    delivery_id is unique: GitHub does not auto-retry, but a manual
    redelivery must not create a second deployment.
    """

    __tablename__ = "webhook_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    delivery_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    event: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    result: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Investigation(Base):
    """One persisted failure investigation (frozen contract shape).

    Rows are append-only evidence: re-running an investigation creates
    a new row and GET serves the latest. ``suspected_deployment_id``
    is suspicion, never blame. Alembic 0004 creates the table in
    production; ``create_all`` adds it locally (new table only).
    """

    __tablename__ = "investigations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    incident_id: Mapped[str] = mapped_column(
        ForeignKey("incidents.id"), index=True
    )
    suspected_deployment_id: Mapped[str | None] = mapped_column(
        ForeignKey("deployments.id"), nullable=True
    )
    base_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confidence: Mapped[str] = mapped_column(String(20), default="low")
    changed_files: Mapped[list] = mapped_column(JSON, default=list)
    affected_modules: Mapped[list] = mapped_column(JSON, default=list)
    check_first: Mapped[list] = mapped_column(JSON, default=list)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    llm_available: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, index=True
    )
