"""Alembic migrations: fresh upgrade, stamp path, schema parity.

Production schema changes go through Alembic (docs/DEPLOYMENT.md);
local development still boots with create_all. These tests pin that
both paths produce the same schema, including the deployment dedup
unique constraint and the smoke_attempts claim table.
"""

from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.core.db import Base
from app.deploywatch import models  # noqa: F401  (registers all tables)

BACKEND = Path(__file__).resolve().parent.parent


def _config(tmp_path, monkeypatch, name="migrated.db"):
    url = f"sqlite:///{tmp_path}/{name}"
    # alembic/env.py reads DATABASE_URL, exactly as in production.
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    return config, url


def _schema(url):
    engine = create_engine(url)
    inspector = inspect(engine)
    schema = {}
    for table in inspector.get_table_names():
        if table == "alembic_version":
            continue
        schema[table] = {
            "columns": {column["name"] for column in inspector.get_columns(table)},
            "unique": {
                constraint["name"]
                for constraint in inspector.get_unique_constraints(table)
            },
        }
    engine.dispose()
    return schema


def test_upgrade_head_on_fresh_sqlite_matches_models(tmp_path, monkeypatch):
    config, url = _config(tmp_path, monkeypatch)
    command.upgrade(config, "head")

    migrated = _schema(url)
    assert set(migrated) == set(Base.metadata.tables)
    for table_name, table in Base.metadata.tables.items():
        assert migrated[table_name]["columns"] == {c.name for c in table.columns}
    assert "uq_deployment_project_sha" in migrated["deployments"]["unique"]
    assert "uq_smoke_attempt_deployment_number" in migrated["smoke_attempts"]["unique"]

    # The unique constraints actually bite, not just exist on paper.
    engine = create_engine(url)
    with engine.connect() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (id, name, github_owner, github_repo,"
                " repository_id, production_url, created_at) VALUES"
                " ('p1', 'Demo', 'owner', 'repo', 'r1',"
                " 'https://example.onrender.com', '2026-12-30 00:00:00')"
            )
        )
        insert_deployment = text(
            "INSERT INTO deployments (id, project_id, commit_sha, source,"
            " deployed_at, smoke_status, smoke_attempts, smoke_checks,"
            " created_at) VALUES (:id, 'p1', :sha, 'manual',"
            " '2026-12-30 00:00:00', 'pending', 0, '[]', '2026-12-30 00:00:00')"
        )
        connection.execute(insert_deployment, {"id": "d1", "sha": "a" * 40})
        connection.commit()
        with pytest.raises(IntegrityError):
            connection.execute(insert_deployment, {"id": "d2", "sha": "a" * 40})
            connection.commit()
    engine.dispose()


def test_stamp_then_upgrade_for_create_all_era_database(tmp_path, monkeypatch):
    config, url = _config(tmp_path, monkeypatch, name="existing.db")
    # Simulate a production database created by create_all before
    # Alembic existed: every table except the ones later migrations
    # add (smoke_attempts 0002, investigations 0004, users 0005),
    # with data.
    engine = create_engine(url)
    legacy_tables = [
        table
        for name, table in Base.metadata.tables.items()
        if name not in {"smoke_attempts", "investigations", "users"}
    ]
    Base.metadata.create_all(engine, tables=legacy_tables)
    with engine.connect() as connection:
        # The create_all-era checks table also predates is_smoke (0003)
        # and projects predates owner_id (0005).
        connection.execute(text("ALTER TABLE checks DROP COLUMN is_smoke"))
        # Projects predates owner_id (0005) and its GitHub/repository
        # columns were NOT NULL. SQLite cannot drop a column named in
        # a foreign key, so recreate the empty table in legacy shape.
        connection.execute(text("DROP TABLE projects"))
        connection.execute(
            text(
                "CREATE TABLE projects ("
                "id VARCHAR(36) NOT NULL PRIMARY KEY, "
                "name VARCHAR(200) NOT NULL, "
                "github_owner VARCHAR(100) NOT NULL, "
                "github_repo VARCHAR(100) NOT NULL, "
                "repository_id VARCHAR(36) NOT NULL, "
                "production_url VARCHAR(500) NOT NULL, "
                "imported_commit_sha VARCHAR(64), "
                "created_at DATETIME NOT NULL)"
            )
        )
        connection.commit()
    with engine.connect() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (id, name, github_owner, github_repo,"
                " repository_id, production_url, created_at) VALUES"
                " ('p1', 'Demo', 'owner', 'repo', 'r1',"
                " 'https://example.onrender.com', '2026-12-30 00:00:00')"
            )
        )
        connection.commit()
    engine.dispose()

    command.stamp(config, "0001_initial")
    command.upgrade(config, "head")

    schema = _schema(url)
    assert "smoke_attempts" in schema
    assert "investigations" in schema
    assert "users" in schema
    assert "is_smoke" in schema["checks"]["columns"]
    assert "owner_id" in schema["projects"]["columns"]
    engine = create_engine(url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM projects")).scalar() == 1
    engine.dispose()


def test_downgrade_roundtrip(tmp_path, monkeypatch):
    config, url = _config(tmp_path, monkeypatch, name="roundtrip.db")
    command.upgrade(config, "head")
    command.downgrade(config, "0001_initial")
    schema = _schema(url)
    assert "smoke_attempts" not in schema
    assert "deployments" in schema
    command.downgrade(config, "base")
    assert _schema(url) == {}
    command.upgrade(config, "head")
    assert set(_schema(url)) == set(Base.metadata.tables)
