"""One-click GitHub setup: fail-closed, signed state, auto webhook."""

from types import SimpleNamespace

from app.auth import github_oauth
from app.core.config import settings


def _register(client, db_session, email="gh@example.com"):
    # Direct user + token: avoids consuming the shared auth rate-limit
    # bucket that the full suite already nearly fills.
    from app.core.auth import hash_password, issue_token
    from app.deploywatch.models import User
    user = User(email=email, password_hash=hash_password("long-password-1"))
    db_session.add(user); db_session.commit(); db_session.refresh(user)
    token, _ = issue_token(user.id, user.email, 0)
    return {"Authorization": f"Bearer {token}"}


def test_status_unconfigured_and_start_fails_closed(client, db_session, monkeypatch):
    object.__setattr__(settings, "github_oauth_client_id", None)
    object.__setattr__(settings, "github_oauth_client_secret", None)
    assert client.get("/auth/github/status").json() == {"configured": False}
    headers = _register(client, db_session)
    resp = client.post("/auth/github/start", json={}, headers=headers)
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "github_oauth_not_configured"


def test_start_returns_signed_authorize_url(client, db_session, monkeypatch):
    object.__setattr__(settings, "github_oauth_client_id", "cid")
    object.__setattr__(settings, "github_oauth_client_secret", "csecret")
    headers = _register(client, db_session)
    resp = client.post("/auth/github/start", json={}, headers=headers)
    assert resp.status_code == 200
    url = resp.json()["authorize_url"]
    assert url.startswith("https://github.com/login/oauth/authorize?")
    assert "scope=admin%3Arepo_hook+read%3Auser" in url
    assert "state=" in url


def test_setup_creates_project_and_webhook(client, db_session, monkeypatch):
    object.__setattr__(settings, "github_oauth_client_id", "cid")
    object.__setattr__(settings, "github_oauth_client_secret", "csecret")
    headers = _register(client, db_session)
    me = client.get("/auth/me", headers=headers).json()["user"]
    github_oauth._sessions["sess1"] = {
        "user_id": me["id"], "token": "tok",
        "repos": [{"full_name": "me/site",
                   "html_url": "https://github.com/me/site",
                   "private": False, "homepage": ""}],
        "exp": 9999999999,
    }

    class FakeImporter:
        def import_github_url(self, url):
            return SimpleNamespace(
                github_owner="me", github_repo="site",
                repository_id="00000000-0000-4000-8000-000000000002",
                imported_commit_sha="b" * 40, file_count=3)

    from app.auth import routes as auth_routes
    monkeypatch.setattr(auth_routes, "repository_importer", lambda: FakeImporter())
    calls = []

    def fake_github(method, url, token=None, **kw):
        calls.append((method, url, kw.get("json")))
        if method == "GET":
            return SimpleNamespace(status_code=200, json=list)
        return SimpleNamespace(status_code=201, json=lambda: {"id": 1})

    monkeypatch.setattr(github_oauth, "_github", fake_github)
    monkeypatch.setattr(github_oauth, "validate_public_url", lambda url: url)
    resp = client.post("/me/github/setup", headers=headers, json={
        "session_id": "sess1", "repo_full_name": "me/site",
        "name": "Site", "url": "https://example.com",
    })
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["webhook"] == "created"
    assert body["github_owner"] == "me"
    assert body["monitors"]
    hook = next(c for c in calls if c[0] == "POST")
    assert hook[2]["events"] == ["push", "deployment_status"]
    assert hook[2]["config"]["url"].endswith("/webhooks/github")
    # Token session discarded after setup.
    assert "sess1" not in github_oauth._sessions


def test_setup_rejects_other_users_session(client, db_session, monkeypatch):
    object.__setattr__(settings, "github_oauth_client_id", "cid")
    object.__setattr__(settings, "github_oauth_client_secret", "csecret")
    headers = _register(client, db_session, "other@example.com")
    github_oauth._sessions["sess2"] = {
        "user_id": "someone-else", "token": "tok", "repos": [],
        "exp": 9999999999,
    }
    resp = client.get("/me/github/repos?session_id=sess2", headers=headers)
    assert resp.status_code == 400


def test_persistent_connection_status_disconnect_and_picker(client, db_session, monkeypatch):
    object.__setattr__(settings, "github_oauth_client_id", "cid")
    object.__setattr__(settings, "github_oauth_client_secret", "csecret")
    headers = _register(client, db_session, "persist@example.com")
    assert client.get("/me/github/status", headers=headers).json() == {
        "connected": False, "login": None}
    # Simulate callback storage: encrypted, never plaintext in DB.
    from app.core.token_crypto import decrypt_token, encrypt_token
    from app.deploywatch.models import User
    user = db_session.query(User).filter_by(email="persist@example.com").one()
    user.github_token_encrypted = encrypt_token("secret-token-xyz")
    user.github_login = "octo"
    db_session.commit()
    assert "secret-token-xyz" not in user.github_token_encrypted
    assert decrypt_token(user.github_token_encrypted) == "secret-token-xyz"
    assert client.get("/me/github/status", headers=headers).json() == {
        "connected": True, "login": "octo"}

    def fake_github(method, url, token=None, **kw):
        if method == "GET":
            return SimpleNamespace(status_code=200, json=lambda: [
                {"full_name": "octo/site", "html_url": "https://github.com/octo/site",
                 "private": False, "homepage": "", "permissions": {"admin": True}}])
        return SimpleNamespace(status_code=204, json=dict)

    monkeypatch.setattr(github_oauth, "_github", fake_github)
    repos = client.get("/me/github/repos", headers=headers)
    assert repos.status_code == 200
    assert repos.json()["repos"][0]["full_name"] == "octo/site"
    # Another user sees no connection and no repos.
    other = _register(client, db_session, "persist2@example.com")
    assert client.get("/me/github/status", headers=other).json()["connected"] is False
    assert client.get("/me/github/repos", headers=other).status_code == 400
    # Disconnect clears it.
    resp = client.post("/me/github/disconnect", json={}, headers=headers)
    assert resp.json() == {"connected": False, "login": None}
    db_session.expire_all()
    assert user.github_token_encrypted is None and user.github_login is None


def test_token_crypto_tamper_rejected():
    from app.core.token_crypto import decrypt_token, encrypt_token
    stored = encrypt_token("tok123")
    assert decrypt_token(stored) == "tok123"
    assert decrypt_token(stored[:-4] + "AAAA") is None
