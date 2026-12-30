import os
import tempfile

# Configure the app before importing it: throwaway SQLite + cron secret.
_tmp = tempfile.mkdtemp(prefix="deploywatch-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["DEPLOYWATCH_CRON_SECRET"] = "test-cron-secret"
os.environ.pop("DEPLOYWATCH_ACCESS_KEY", None)
os.environ.pop("ACCESS_KEY", None)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import Base, get_db
from app.deploywatch import models  # noqa: F401
from app.main import app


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
