"""Connect-repository: owner import + owner-only map/search privacy."""

from app.auth import routes as auth_routes
from app.engine.importer import ImportResult

PASSWORD = "correct-horse-9"
REPO_ID = "00000000-0000-4000-8000-0000000000aa"


class _FakeImporter:
    def import_github_url(self, github_url, ref=None):
        return ImportResult(
            repository_id=REPO_ID,
            imported_commit_sha="b" * 40,
            github_owner="owner",
            github_repo="repo",
            file_count=3,
            total_bytes=30,
        )


def _headers(client, email):
    r = client.post("/auth/register", json={"email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _my_project(client, headers, monkeypatch):
    monkeypatch.setattr(auth_routes, "validate_public_url", lambda url: url)
    r = client.post(
        "/me/projects",
        json={"name": "Mine", "url": "https://mine.example.com"},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_owner_connects_repository(client, monkeypatch):
    monkeypatch.setattr(auth_routes, "repository_importer", _FakeImporter)
    headers = _headers(client, "owner@example.com")
    project = _my_project(client, headers, monkeypatch)
    assert project["repository_id"] is None
    r = client.post(
        f"/me/projects/{project['id']}/repository",
        json={"github_url": "https://github.com/owner/repo"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["repository_id"] == REPO_ID
    assert body["github_owner"] == "owner"
    assert body["github_repo"] == "repo"
    assert body["file_count"] == 3


def test_connect_requires_owner(client, monkeypatch, project):
    monkeypatch.setattr(auth_routes, "repository_importer", _FakeImporter)
    owner = _headers(client, "owner@example.com")
    mine = _my_project(client, owner, monkeypatch)
    other = _headers(client, "other@example.com")
    payload = {"github_url": "https://github.com/owner/repo"}
    # Other user, demo project, and signed-out all refused.
    assert client.post(
        f"/me/projects/{mine['id']}/repository", json=payload, headers=other
    ).status_code == 404
    assert client.post(
        f"/me/projects/{project['id']}/repository", json=payload, headers=owner
    ).status_code == 404
    assert client.post(
        f"/me/projects/{mine['id']}/repository", json=payload
    ).status_code == 401


def test_private_map_and_search_hidden_from_others(client, monkeypatch):
    monkeypatch.setattr(auth_routes, "repository_importer", _FakeImporter)
    owner = _headers(client, "owner@example.com")
    mine = _my_project(client, owner, monkeypatch)
    client.post(
        f"/me/projects/{mine['id']}/repository",
        json={"github_url": "https://github.com/owner/repo"},
        headers=owner,
    )
    other = _headers(client, "other@example.com")
    for headers in (None, other):
        kwargs = {"headers": headers} if headers else {}
        assert client.get(
            f"/engine/repositories/{REPO_ID}/map", **kwargs
        ).status_code == 404
        assert client.get(
            f"/engine/repositories/{REPO_ID}/search",
            params={"q": "import"},
            **kwargs,
        ).status_code == 404


def test_owner_can_read_own_map_and_search(client, monkeypatch, tmp_path):
    monkeypatch.setenv("ENGINE_STORAGE_DIR", str(tmp_path))
    from app.engine.config import get_engine_settings

    get_engine_settings.cache_clear()
    snapshot = tmp_path / REPO_ID
    snapshot.mkdir(parents=True)
    (snapshot / "main.py").write_text("import helper\n", encoding="utf-8")
    (snapshot / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / f"{REPO_ID}.json").write_text(
        '{"github_owner": "owner", "github_repo": "repo",'
        f' "imported_commit_sha": "{"b" * 40}"}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(auth_routes, "repository_importer", _FakeImporter)
    owner = _headers(client, "owner@example.com")
    mine = _my_project(client, owner, monkeypatch)
    client.post(
        f"/me/projects/{mine['id']}/repository",
        json={"github_url": "https://github.com/owner/repo"},
        headers=owner,
    )
    try:
        map_response = client.get(
            f"/engine/repositories/{REPO_ID}/map", headers=owner
        )
        assert map_response.status_code == 200, map_response.text
        assert map_response.json()["nodes"]
        assert map_response.json()["edges"]  # main.py -> helper.py dependency
        search = client.get(
            f"/engine/repositories/{REPO_ID}/search",
            params={"q": "helper"},
            headers=owner,
        )
        assert search.status_code == 200
        assert search.json()["matches"]
    finally:
        get_engine_settings.cache_clear()
