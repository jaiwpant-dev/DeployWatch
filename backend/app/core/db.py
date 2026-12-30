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

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


def _engine_for(url: str):
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


engine = _engine_for(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    # Import models so their tables are registered before create_all.
    from app.deploywatch import models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
