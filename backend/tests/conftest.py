import os
import tempfile

# Configure the app before importing it: throwaway SQLite + cron secret.
_tmp = tempfile.mkdtemp(prefix="deploywatch-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["DEPLOYWATCH_CRON_SECRET"] = "test-cron-secret"
os.environ["DEPLOYWATCH_AUTH_SECRET"] = "test-auth-secret-at-least-32-chars-long"
os.environ.pop("DEPLOYWATCH_ACCESS_KEY", None)
os.environ.pop("ACCESS_KEY", None)
os.environ.pop("DEPLOYWATCH_PUBLIC_ACCESS", None)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import Base, get_db
from app.deploywatch import models, routes  # noqa: F401
from app.engine.importer import ImportResult
from app.main import app


class _FakeEngineImporter:
    """Deterministic importer for tests: no network, contract-shaped."""

    def import_repository(self, owner, repo):
        return ImportResult(
            repository_id="00000000-0000-4000-8000-000000000001",
            imported_commit_sha="a" * 40,
            github_owner=owner,
            github_repo=repo,
            file_count=1,
            total_bytes=1,
        )

    def ensure_snapshot(self, owner, repo, imported_commit_sha, repository_id=None):
        return self.import_repository(owner, repo)


@pytest.fixture(autouse=True)
def fake_engine_importer(monkeypatch):
    monkeypatch.setattr(routes, "engine_importer", _FakeEngineImporter())


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path}/test.db", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = factory()
    yield session
    session.close()


@pytest.fixture()
def client(db_session):
    def override():
        yield db_session

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def project(client):
    response = client.post(
        "/projects",
        json={
            "name": "Demo",
            "github_url": "https://github.com/owner/repo",
            "production_url": "https://example.onrender.com",
        },
    )
    assert response.status_code == 201
    return response.json()
