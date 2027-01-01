"""Repo connect for signed-in users: optional repo on add-website and
the owner-only connect-repo endpoint. Import is faked (no network);
a failed import must create/change nothing.
"""

from __future__ import annotations

from app.auth import routes as auth_routes
from app.engine.errors import RepositoryImportError
from app.engine.importer import ImportResult, parse_github_url

PASSWORD = "correct-horse-1"


class _FakeImporter:
    def import_github_url(self, url):
        owner, repo, _ref = parse_github_url(url)
        return self.import_repository(owner, repo)

    def import_repository(self, owner, repo):
        return ImportResult(
            repository_id="00000000-0000-4000-8000-0000000000aa",
            imported_commit_sha="b" * 40,
            github_owner=owner,
            github_repo=repo,
            file_count=7,
            total_bytes=70,
        )


class _FailingImporter:
    def import_github_url(self, url):
        raise RepositoryImportError(message="Repository not found or private.")

    def import_repository(self, owner, repo):
        raise RepositoryImportError(message="Repository not found or private.")


def _headers(client, email="user@example.com"):
    response = client.post(
        "/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _setup(monkeypatch, importer):
    monkeypatch.setattr(auth_routes, "validate_public_url", lambda url: url)
    monkeypatch.setattr(auth_routes, "repository_importer", lambda: importer)
    auth_routes._repo_imports.clear()


def _add(client, headers, **extra):
    return client.post(
        "/me/projects",
        json={"name": "Site", "url": "https://example.com", **extra},
        headers=headers,
    )


def test_add_website_with_repo_connects_it(client, monkeypatch) -> None:
    _setup(monkeypatch, _FakeImporter())
    headers = _headers(client)
    response = _add(client, headers, github_url="https://github.com/me/my-site")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["github_owner"] == "me"
    assert body["github_repo"] == "my-site"
    assert body["repository_id"] == "00000000-0000-4000-8000-0000000000aa"
    assert body["imported_commit_sha"] == "b" * 40


def test_add_website_repo_import_failure_creates_nothing(client, monkeypatch) -> None:
    _setup(monkeypatch, _FailingImporter())
    headers = _headers(client)
    response = _add(client, headers, github_url="https://github.com/me/private-repo")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "repository_import_failed"
    mine = client.get("/me/projects", headers=headers).json()
    assert mine["projects"] == []


def test_connect_repo_owner_only_and_failure_keeps_old(client, monkeypatch) -> None:
    _setup(monkeypatch, _FakeImporter())
    headers = _headers(client)
    other = _headers(client, email="other@example.com")
    project = _add(client, headers).json()
    assert project["github_owner"] is None

    # Anonymous and other users cannot connect (404, no leak).
    url = f"/me/projects/{project['id']}/repository"
    payload = {"github_url": "https://github.com/me/my-site"}
    assert client.post(url, json=payload).status_code == 401
    assert client.post(url, json=payload, headers=other).status_code == 404

    connected = client.post(url, json=payload, headers=headers)
    assert connected.status_code == 200, connected.text
    body = connected.json()
    assert body["github_owner"] == "me"
    assert body["file_count"] == 7

    # A later failed reconnect leaves the connected repo intact.
    monkeypatch.setattr(auth_routes, "repository_importer", _FailingImporter)
    failed = client.post(
        url,
        json={"github_url": "https://github.com/me/gone"},
        headers=headers,
    )
    assert failed.status_code == 422
    mine = client.get("/me/projects", headers=headers).json()["projects"]
    assert mine[0]["github_repo"] == "my-site"


def test_connect_repo_rejects_non_github_url(client, monkeypatch) -> None:
    _setup(monkeypatch, _FakeImporter())
    headers = _headers(client)
    project = _add(client, headers).json()
    response = client.post(
        f"/me/projects/{project['id']}/repository",
        json={"github_url": "https://example.com/me/my-site"},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_github_url"
