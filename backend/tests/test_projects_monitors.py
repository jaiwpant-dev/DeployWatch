from app.core import security


def test_create_project_parses_github_url(client, project) -> None:
    assert project["github_owner"] == "owner"
    assert project["github_repo"] == "repo"
    assert project["imported_commit_sha"] == "a" * 40  # fake importer in conftest
    assert project["repository_id"]


def test_create_project_rejects_non_github_url(client) -> None:
    response = client.post(
        "/projects",
        json={
            "name": "Demo",
            "github_url": "https://gitlab.com/owner/repo",
            "production_url": "https://example.onrender.com",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_github_url"


def test_get_project_health_shape(client, project) -> None:
    response = client.get(f"/projects/{project['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["health"]["state"] == "unknown"
    assert body["health"]["open_incidents"] == 0
    assert body["health"]["latency_median_ms"] is None
    assert body["latest_deployment"] is None


def test_get_missing_project_404_envelope(client) -> None:
    response = client.get("/projects/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_create_and_list_monitor(client, project, monkeypatch) -> None:
    monkeypatch.setattr("app.deploywatch.routes.validate_public_url", lambda url: url)
    response = client.post(
        f"/projects/{project['id']}/monitors",
        json={"name": "API health", "url": "https://example.onrender.com/health",
              "expected_status": 200, "keyword": "ok"},
    )
    assert response.status_code == 201
    monitor = response.json()
    assert monitor["current_state"] == "unknown"
    assert monitor["consecutive_failures"] == 0
    listed = client.get(f"/projects/{project['id']}/monitors").json()["monitors"]
    assert [m["id"] for m in listed] == [monitor["id"]]
    checks = client.get(f"/monitors/{monitor['id']}/checks").json()["checks"]
    assert checks == []


def test_create_monitor_unsafe_url_422(client, project) -> None:
    response = client.post(
        f"/projects/{project['id']}/monitors",
        json={"name": "bad", "url": "http://127.0.0.1:8000/health"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsafe_url"


def test_write_requires_access_key_when_configured(client, monkeypatch) -> None:
    object.__setattr__(security.settings, "access_key", "s3cret")
    try:
        payload = {
            "name": "Demo",
            "github_url": "https://github.com/owner/repo",
            "production_url": "https://example.onrender.com",
        }
        assert client.post("/projects", json=payload).status_code == 401
        ok = client.post(
            "/projects", json=payload, headers={"X-Access-Key": "s3cret"}
        )
        assert ok.status_code == 201
    finally:
        object.__setattr__(security.settings, "access_key", None)


def test_public_access_never_opens_writes(client) -> None:
    object.__setattr__(security.settings, "access_key", "s3cret")
    object.__setattr__(security.settings, "public_access", True)
    try:
        payload = {
            "name": "Public Demo",
            "github_url": "https://github.com/owner/repo",
            "production_url": "https://example.onrender.com",
        }
        # Reads stay public; writes and deletion require the key even
        # in public demo mode.
        assert client.get("/projects").status_code == 200
        assert client.post("/projects", json=payload).status_code == 401
        assert client.delete("/projects/does-not-exist").status_code == 401
        ok = client.post(
            "/projects", json=payload, headers={"X-Access-Key": "s3cret"}
        )
        assert ok.status_code == 201
    finally:
        object.__setattr__(security.settings, "access_key", None)
        object.__setattr__(security.settings, "public_access", False)


def test_public_access_without_key_disables_writes(client) -> None:
    object.__setattr__(security.settings, "access_key", None)
    object.__setattr__(security.settings, "public_access", True)
    try:
        assert client.delete("/projects/does-not-exist").status_code == 503
    finally:
        object.__setattr__(security.settings, "public_access", False)


def test_duplicate_project_rejected_409(client, project) -> None:
    response = client.post(
        "/projects",
        json={
            "name": "DeployWatch again",
            "github_url": "https://github.com/Owner/REPO",
            "production_url": "https://example.onrender.com",
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "duplicate_project"


def test_delete_project_removes_it(client, project) -> None:
    response = client.delete(f"/projects/{project['id']}")
    assert response.status_code == 200
    assert response.json()["deleted"] == project["id"]
    assert client.get(f"/projects/{project['id']}").status_code == 404
    assert client.delete(f"/projects/{project['id']}").status_code == 404
