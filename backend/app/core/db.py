"""Database engine and session handling.

Local development boots with SQLAlchemy ``create_all`` (new tables,
including smoke_attempts, appear automatically); production schema
changes go through Alembic migrations (backend/alembic/, runbook in
docs/DEPLOYMENT.md). ``create_all`` never alters existing tables, so
it is a local convenience, not the production schema path. SQLite is
the local default; Supabase Postgres is used in production via
DATABASE_URL.
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


def _engine_for(url: str):
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


engine = _engine_for(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _ensure_user_project_columns() -> None:
    """Idempotent guard so an auto-deploy cannot break the live demo.

    Alembic 0005 is the canonical production migration, but Render
    auto-deploys on merge: code selecting ``projects.owner_id`` must
    not 500 against a database the migration has not reached yet.
    This adds only the nullable owner column / relaxes GitHub columns
    when missing; it never drops or rewrites data.
    """
    inspector = inspect(engine)
    if "users" in inspector.get_table_names():
        user_columns = {c["name"] for c in inspector.get_columns("users")}
        if "token_version" not in user_columns:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE users ADD COLUMN token_version "
                        "INTEGER NOT NULL DEFAULT 0"
                    )
                )
        # Persistent GitHub connection columns (Alembic 0007 canonical).
        for name, ddl in (
            ("github_token_encrypted", "TEXT"),
            ("github_login", "VARCHAR(100)"),
            ("github_connected_at", "TIMESTAMP WITH TIME ZONE"
             if engine.dialect.name == "postgresql" else "DATETIME"),
        ):
            if name not in user_columns:
                with engine.begin() as connection:
                    connection.execute(
                        text(f"ALTER TABLE users ADD COLUMN {name} {ddl}")
                    )
    if "projects" not in inspector.get_table_names():
        return
    columns = {c["name"]: c for c in inspector.get_columns("projects")}
    statements: list[str] = []
    if "owner_id" not in columns:
        statements.append("ALTER TABLE projects ADD COLUMN owner_id VARCHAR(36)")
        statements.append(
            "CREATE INDEX IF NOT EXISTS ix_projects_owner_id "
            "ON projects (owner_id)"
        )
    if engine.dialect.name == "postgresql":
        for name in ("github_owner", "github_repo", "repository_id"):
            if name in columns and not columns[name]["nullable"]:
                statements.append(
                    f"ALTER TABLE projects ALTER COLUMN {name} DROP NOT NULL"
                )
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))


def init_db() -> None:
    # Import models so their tables are registered before create_all.
    from app.deploywatch import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_user_project_columns()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
