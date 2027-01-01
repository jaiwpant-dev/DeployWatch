"""User accounts + add-own-URL projects (Phase 1 backend slice).

Pins: register/login/me with scrypt hashes and HS256 bearer tokens,
fail-closed behaviour without DEPLOYWATCH_AUTH_SECRET (public mode
included), atomic project+monitor creation, SSRF validation, the
per-user limit of 3, per-user duplicates, owner-only list/delete,
that demo projects stay public view-only while user-added
websites are private to their owner, and access-key admin paths.
"""

from sqlalchemy import func, select

from app.auth import routes as auth_routes
from app.core import auth as core_auth
from app.core import security
from app.deploywatch.models import Monitor, Project, User

PASSWORD = "correct-horse-42"


def _register(client, email="user@example.com", password=PASSWORD):
    return client.post(
        "/auth/register", json={"email": email, "password": password}
    )


def _headers(client, email="user@example.com", password=PASSWORD):
    response = _register(client, email, password)
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _allow_public_urls(monkeypatch):
    monkeypatch.setattr(auth_routes, "validate_public_url", lambda url: url)


def test_register_me_login_roundtrip(client, db_session) -> None:
    response = _register(client, email="  User@Example.COM ")
    assert response.status_code == 201
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["user"]["email"] == "user@example.com"  # normalized
    assert PASSWORD not in response.text

    stored = db_session.scalar(select(User))
    assert stored.password_hash.startswith("scrypt$")
    assert PASSWORD not in stored.password_hash

    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["id"] == body["user"]["id"]
    assert client.get("/me", headers=headers).status_code == 200

    login = client.post(
        "/auth/login",
        json={"email": "USER@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200
    assert login.json()["user"]["id"] == body["user"]["id"]


def test_register_duplicate_and_weak_password(client) -> None:
    assert _register(client).status_code == 201
    duplicate = _register(client, email="USER@example.com")
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "email_taken"
    assert _register(client, email="other@example.com", password="short").status_code == 422
    assert _register(client, email="not-an-email").status_code == 422


def test_login_failures_are_indistinguishable_and_throttled(client) -> None:
    _register(client, email="real@example.com")
    wrong = client.post(
        "/auth/login",
        json={"email": "real@example.com", "password": "wrong-password-1"},
    )
    unknown = client.post(
        "/auth/login",
        json={"email": "ghost@example.com", "password": "wrong-password-1"},
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["error"]["code"] == "invalid_credentials"

    # Five failures against one account throttle to 429 (1 above + 4).
    for _ in range(4):
        client.post(
            "/auth/login",
            json={"email": "real@example.com", "password": "wrong-password-1"},
        )
    throttled = client.post(
        "/auth/login",
        json={"email": "real@example.com", "password": PASSWORD},
    )
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "rate_limited"
    assert 0 < int(throttled.headers["retry-after"]) <= 900
    # A different account from the same client is unaffected.
    other = client.post(
        "/auth/login",
        json={"email": "ghost@example.com", "password": "wrong-password-1"},
    )
    assert other.status_code == 401


def test_unauthenticated_tampered_and_expired_tokens_rejected(client) -> None:
    headers = _headers(client)
    assert client.get("/me").status_code == 401
    assert client.get("/me/projects").status_code == 401
    assert client.post(
        "/me/projects", json={"name": "x", "url": "https://example.com"}
    ).status_code == 401

    token = headers["Authorization"].removeprefix("Bearer ")
    tampered = {"Authorization": f"Bearer {token[:-2]}xx"}
    assert client.get("/me", headers=tampered).status_code == 401
    assert client.get(
        "/me", headers={"Authorization": "Bearer not-a-token"}
    ).status_code == 401

    # A token issued already-expired (negative TTL) never authenticates.
    object.__setattr__(core_auth.settings, "auth_token_ttl_seconds", -10)
    try:
        expired = _register(client, email="expired@example.com").json()
    finally:
        object.__setattr__(core_auth.settings, "auth_token_ttl_seconds", 86_400)
    assert client.get(
        "/me",
        headers={"Authorization": f"Bearer {expired['access_token']}"},
    ).status_code == 401


def test_token_for_deleted_user_is_invalid(client, db_session) -> None:
    headers = _headers(client)
    user = db_session.scalar(select(User))
    db_session.delete(user)
    db_session.commit()
    assert client.get("/me", headers=headers).status_code == 401


def test_auth_fails_closed_without_secret_even_in_public_mode(client) -> None:
    headers = _headers(client)
    object.__setattr__(core_auth.settings, "auth_secret", None)
    object.__setattr__(security.settings, "public_access", True)
    try:
        for response in (
            _register(client, email="new@example.com"),
            client.post(
                "/auth/login",
                json={"email": "user@example.com", "password": PASSWORD},
            ),
            client.get("/me", headers=headers),
            client.get("/me/projects", headers=headers),
            client.post(
                "/me/projects",
                json={"name": "x", "url": "https://example.com"},
                headers=headers,
            ),
        ):
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "auth_not_configured"
        # Public reads are unaffected by the missing auth secret.
        assert client.get("/projects").status_code == 200
    finally:
        object.__setattr__(
            core_auth.settings,
            "auth_secret",
            "test-auth-secret-at-least-32-chars-long",
        )
        object.__setattr__(security.settings, "public_access", False)

    # A too-short secret is equally fail-closed.
    object.__setattr__(core_auth.settings, "auth_secret", "short")
    try:
        assert _register(client, email="new2@example.com").status_code == 503
    finally:
        object.__setattr__(
            core_auth.settings,
            "auth_secret",
            "test-auth-secret-at-least-32-chars-long",
        )


def test_create_my_project_is_atomic_url_only(client, db_session, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    headers = _headers(client)
    response = client.post(
        "/me/projects",
        json={"name": "My Site", "url": "https://my-site.example.com/"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["github_owner"] is None
    assert body["github_repo"] is None
    assert body["repository_id"] is None
    assert body["imported_commit_sha"] is None
    assert body["production_url"] == "https://my-site.example.com"
    assert body["owner_id"]
    assert body["monitor"]["url"] == "https://my-site.example.com"
    assert body["monitor"]["project_id"] == body["id"]
    assert body["health"]["state"] == "unknown"

    # Project and monitor landed together.
    assert db_session.scalar(select(func.count(Project.id))) == 1
    assert db_session.scalar(select(func.count(Monitor.id))) == 1

    # A user-added website is private: absent from the public list,
    # and its detail/monitors are 404 without the owner's token.
    assert client.get("/projects").json()["projects"] == []
    assert "my-site.example.com" not in client.get("/projects").text
    assert client.get(f"/projects/{body['id']}").status_code == 404
    assert client.get(f"/projects/{body['id']}/monitors").status_code == 404
    # The owner can still read it with their token.
    monitors = client.get(
        f"/projects/{body['id']}/monitors", headers=headers
    ).json()["monitors"]
    assert [m["id"] for m in monitors] == [body["monitor"]["id"]]


def test_create_my_project_ssrf_rejected(client, db_session) -> None:
    headers = _headers(client)
    for url in (
        "http://127.0.0.1:8000/health",
        "http://10.0.0.5/",
        "https://localhost/admin",
        "ftp://example.com/file",
        "https://user:pass@example.com/",
    ):
        response = client.post(
            "/me/projects", json={"name": "bad", "url": url}, headers=headers
        )
        assert response.status_code == 422, url
        assert response.json()["error"]["code"] == "unsafe_url"
    assert db_session.scalar(select(func.count(Project.id))) == 0
    assert db_session.scalar(select(func.count(Monitor.id))) == 0


def test_duplicate_url_per_user_but_not_across_users(client, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    mine = _headers(client, email="one@example.com")
    other = _headers(client, email="two@example.com")
    payload = {"name": "Site", "url": "https://Example.com:443/"}
    assert client.post("/me/projects", json=payload, headers=mine).status_code == 201
    duplicate = client.post(
        "/me/projects",
        json={"name": "Again", "url": "https://example.com"},
        headers=mine,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_project"
    # The same public URL is fine for a different user.
    assert client.post("/me/projects", json=payload, headers=other).status_code == 201


def test_per_user_project_limit_three(client, db_session, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    headers = _headers(client)
    ids = []
    for index in range(3):
        response = client.post(
            "/me/projects",
            json={"name": f"Site {index}", "url": f"https://site{index}.example.com"},
            headers=headers,
        )
        assert response.status_code == 201
        ids.append(response.json()["id"])
    over = client.post(
        "/me/projects",
        json={"name": "Fourth", "url": "https://fourth.example.com"},
        headers=headers,
    )
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "project_limit_reached"
    assert db_session.scalar(select(func.count(Project.id))) == 3

    # Deleting one frees a slot.
    assert client.delete(f"/me/projects/{ids[0]}", headers=headers).status_code == 200
    assert client.post(
        "/me/projects",
        json={"name": "Fourth", "url": "https://fourth.example.com"},
        headers=headers,
    ).status_code == 201


def test_list_mine_only_own_projects(client, project, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    mine = _headers(client, email="one@example.com")
    other = _headers(client, email="two@example.com")
    created = client.post(
        "/me/projects",
        json={"name": "Mine", "url": "https://mine.example.com"},
        headers=mine,
    ).json()
    client.post(
        "/me/projects",
        json={"name": "Theirs", "url": "https://theirs.example.com"},
        headers=other,
    )
    listed = client.get("/me/projects", headers=mine).json()
    assert listed["limit"] == 3
    # Neither the demo (owner-null) project nor the other user's.
    assert [p["id"] for p in listed["projects"]] == [created["id"]]
    assert project["id"] not in [p["id"] for p in listed["projects"]]


def test_delete_own_only(client, project, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    mine = _headers(client, email="one@example.com")
    other = _headers(client, email="two@example.com")
    created = client.post(
        "/me/projects",
        json={"name": "Mine", "url": "https://mine.example.com"},
        headers=mine,
    ).json()

    # Demo project and other users' projects: 404, nothing deleted.
    assert client.delete(
        f"/me/projects/{project['id']}", headers=mine
    ).status_code == 404
    assert client.delete(
        f"/me/projects/{created['id']}", headers=other
    ).status_code == 404
    assert client.get(f"/projects/{project['id']}").status_code == 200
    # Private to its owner: public and other users get 404.
    assert client.get(f"/projects/{created['id']}").status_code == 404
    assert client.get(
        f"/projects/{created['id']}", headers=other
    ).status_code == 404
    assert client.get(
        f"/projects/{created['id']}", headers=mine
    ).status_code == 200

    deleted = client.delete(f"/me/projects/{created['id']}", headers=mine)
    assert deleted.status_code == 200
    assert deleted.json()["removed"]["monitors"] == 1
    assert client.get(f"/projects/{created['id']}").status_code == 404
    assert client.get("/me/projects", headers=mine).json()["projects"] == []


def test_access_key_admin_paths_unchanged(client, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    headers = _headers(client)
    created = client.post(
        "/me/projects",
        json={"name": "Mine", "url": "https://mine.example.com"},
        headers=headers,
    ).json()

    object.__setattr__(security.settings, "access_key", "s3cret")
    object.__setattr__(security.settings, "public_access", True)
    try:
        payload = {
            "name": "Demo",
            "github_url": "https://github.com/owner/repo",
            "production_url": "https://example.onrender.com",
        }
        # Admin writes still need the key; a user token is not a key.
        assert client.post("/projects", json=payload).status_code == 401
        assert client.post(
            "/projects", json=payload, headers=headers
        ).status_code == 401
        demo = client.post(
            "/projects", json=payload, headers={"X-Access-Key": "s3cret"}
        )
        assert demo.status_code == 201
        assert demo.json()["github_owner"] == "owner"

        # Admin delete still removes any project, user-owned included.
        assert client.delete(f"/projects/{created['id']}").status_code == 401
        assert client.delete(
            f"/projects/{created['id']}", headers={"X-Access-Key": "s3cret"}
        ).status_code == 200
        # Public reads stay public throughout.
        assert client.get("/projects").status_code == 200
    finally:
        object.__setattr__(security.settings, "access_key", None)
        object.__setattr__(security.settings, "public_access", False)


def test_create_my_project_malformed_url_422_not_500(client, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    headers = _headers(client)
    for url in ("https://example.com:99999/", "https://[::1"):
        response = client.post(
            "/me/projects", json={"name": "bad", "url": url}, headers=headers
        )
        assert response.status_code == 422, url


def test_user_website_private_everywhere_demo_public(
    client, project, monkeypatch
) -> None:
    """Public/demo = view-only; user website = owner-only everywhere."""
    _allow_public_urls(monkeypatch)
    mine = _headers(client, email="one@example.com")
    other = _headers(client, email="two@example.com")
    created = client.post(
        "/me/projects",
        json={"name": "Secret Site", "url": "https://secret.example.com"},
        headers=mine,
    ).json()
    pid, mid = created["id"], created["monitor"]["id"]

    # Public list shows only the demo project; nothing private leaks.
    public = client.get("/projects")
    assert [p["id"] for p in public.json()["projects"]] == [project["id"]]
    assert "Secret Site" not in public.text
    assert "secret.example.com" not in public.text

    private_reads = [
        f"/projects/{pid}",
        f"/projects/{pid}/monitors",
        f"/projects/{pid}/incidents",
        f"/projects/{pid}/deployments",
        f"/projects/{pid}/timeline",
        f"/monitors/{mid}/checks",
    ]
    for path in private_reads:
        assert client.get(path).status_code == 404, path
        assert client.get(path, headers=other).status_code == 404, path
        assert client.get(path, headers=mine).status_code == 200, path

    # Demo project stays publicly readable without any login.
    assert client.get(f"/projects/{project['id']}").status_code == 200
    assert client.get(f"/projects/{project['id']}/monitors").status_code == 200


def test_logout_revokes_token(client) -> None:
    body = _register(client, email="logout@example.com").json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert client.post("/auth/logout", headers=headers).status_code == 200
    # Copied old token is dead server-side, not just cleared locally.
    assert client.get("/auth/me", headers=headers).status_code == 401
    # Fresh login issues a working token at the new version.
    login = client.post(
        "/auth/login",
        json={"email": "logout@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200
    fresh = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/auth/me", headers=fresh).status_code == 200


def test_edit_my_project_owner_only(client, monkeypatch) -> None:
    _allow_public_urls(monkeypatch)
    owner = _headers(client, "owner@example.com")
    other = _headers(client, "other@example.com")
    created = client.post(
        "/me/projects",
        json={"name": "Mine", "url": "https://example.com"},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    # Other user and signed-out cannot edit (404/401, no leak).
    assert client.patch(
        f"/me/projects/{pid}", json={"name": "Hacked"}, headers=other
    ).status_code == 404
    assert client.patch(
        f"/me/projects/{pid}", json={"name": "Hacked"}
    ).status_code == 401
    # Owner edits name + URL; monitor follows, state resets.
    edited = client.patch(
        f"/me/projects/{pid}",
        json={"name": "Renamed", "url": "https://example.org"},
        headers=owner,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["name"] == "Renamed"
    assert edited.json()["production_url"] == "https://example.org"
    assert edited.json()["monitors"][0]["url"] == "https://example.org"
    assert edited.json()["monitors"][0]["current_state"] == "unknown"
    # Empty patch and unsafe URL rejected.
    assert client.patch(
        f"/me/projects/{pid}", json={}, headers=owner
    ).status_code == 422
