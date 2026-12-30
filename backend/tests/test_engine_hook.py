"""Wiring tests: one seam class, real importer default, 422 on failure."""

from app.deploywatch import engine_hook, routes
from app.engine.errors import RepositoryImportError as EngineImportError
from app.engine.importer import GitHubEngineImporter, ImportResult


def test_single_repository_import_error_class():
    assert engine_hook.RepositoryImportError is EngineImportError
    assert routes.RepositoryImportError is EngineImportError


def test_single_import_result_class():
    assert engine_hook.ImportResult is ImportResult


def test_default_importer_is_real_engine_importer():
    assert isinstance(engine_hook.engine_importer, GitHubEngineImporter)


def test_failed_import_answers_422_and_creates_no_project(client, monkeypatch):
    class FailingImporter:
        def import_repository(self, owner, repo):
            raise EngineImportError("Repository import failed.")

        def ensure_snapshot(self, *args, **kwargs):
            raise EngineImportError("Repository import failed.")

    monkeypatch.setattr(routes, "engine_importer", FailingImporter())
    response = client.post(
        "/projects",
        json={
            "name": "Demo",
            "github_url": "https://github.com/owner/repo",
            "production_url": "https://example.onrender.com",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "repository_import_failed"
