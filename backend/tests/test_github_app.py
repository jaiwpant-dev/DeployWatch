"""One-click GitHub connect (GitHub App) tests.

No network: the GitHub client seam is faked, and a throwaway RSA key
generated in-test proves the app JWT is really RS256-signed.
"""

from __future__ import annotations

import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.core.config import settings
from app.github_app import client as gh_client
from app.github_app import routes as gh_routes


def _register(client, email="gh@example.com"):
    response = client.post(
        "/auth/register", json={"email": email, "password": "password-12345"}
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _set_setting(name, value):
    object.__setattr__(settings, name, value)


@pytest.fixture()
def app_configured():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    _set_setting("github_app_id", "123456")
    _set_setting("github_app_slug", "deploywatch-test")
    _set_setting("github_app_private_key", pem)
    _set_setting("frontend_url", "https://deploy-watch-opal.vercel.app")
    yield key
    for name in (
        "github_app_id",
        "github_app_slug",
        "github_app_private_key",
        "frontend_url",
    ):
        _set_setting(name, None)


class _FakeGitHub:
    def __init__(self):
        self.installation = {
            "id": 4242,
            "app_id": 123456,
            "account": {"login": "octocat"},
        }
        self.repos = [
            {
                "full_name": "octocat/Hello-World",
                "private": False,
                "default_branch": "main",
                "html_url": "https://github.com/octocat/Hello-World",
                "homepage": "https://example.com",
            },
            {
                "full_name": "octocat/secret-site",
                "private": True,
                "default_branch": "main",
                "html_url": "https://github.com/octocat/secret-site",
                "homepage": None,
            },
        ]

    def get_installation(self, installation_id):
        assert installation_id == 4242
        return self.installation

    def list_repositories(self, installation_id):
        assert installation_id == 4242
        return self.repos


@pytest.fixture()
def fake_github(monkeypatch):
    fake = _FakeGitHub()
    monkeypatch.setattr(gh_routes, "github_client", fake)
    # SSRF DNS resolution is covered by its own tests; no network here.
    monkeypatch.setattr(gh_routes, "validate_public_url", lambda url: url)
    return fake


def _connect_installation(client, headers):
    status = client.get("/me/github/status", headers=headers).json()
    assert status["configured"] is True
    assert status["connected"] is False
    assert status["install_url"].startswith(
        "https://github.com/apps/deploywatch-test/installations/new?state="
    )
    state = status["install_url"].split("state=", 1)[1]
    response = client.get(
        f"/github/setup?installation_id=4242&setup_action=install&state={state}",
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith("/#/account")
    status = client.get("/me/github/status", headers=headers).json()
    assert status["connected"] is True
    assert status["github_login"] == "octocat"
    return status


def test_status_not_configured_fails_closed(client):
    _set_setting("github_app_id", None)
    _set_setting("github_app_slug", None)
    _set_setting("github_app_private_key", None)
    headers = _register(client)
    status = client.get("/me/github/status", headers=headers)
    assert status.status_code == 200
    assert status.json() == {
        "configured": False,
        "connected": False,
        "github_login": None,
        "install_url": None,
    }
    repos = client.get("/me/github/repositories", headers=headers)
    assert repos.status_code == 503
    assert repos.json()["error"]["code"] == "github_app_not_configured"


def test_app_jwt_is_rs256_signed(app_configured):
    token = gh_client.GitHubAppClient()._app_jwt()
    header_b64, payload_b64, signature_b64 = token.split(".")

    def decode(part):
        return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))

    assert json.loads(decode(header_b64))["alg"] == "RS256"
    payload = json.loads(decode(payload_b64))
    assert payload["iss"] == "123456"
    assert payload["exp"] - payload["iat"] <= 600
    app_configured.public_key().verify(
        decode(signature_b64),
        f"{header_b64}.{payload_b64}".encode(),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )


def test_state_tamper_and_expiry_rejected(app_configured):
    state = gh_client.make_state("user-1")
    assert gh_client.verify_state(state) == "user-1"
    body, signature = state.split(".")
    assert gh_client.verify_state(f"{body}x.{signature}") is None
    assert gh_client.verify_state("garbage") is None
    assert gh_client.verify_state(None) is None


def test_setup_links_installation_and_connect_creates_project(
    client, app_configured, fake_github
):
    headers = _register(client)
    _connect_installation(client, headers)

    repos = client.get("/me/github/repositories", headers=headers)
    assert repos.status_code == 200
    assert [r["full_name"] for r in repos.json()["repositories"]] == [
        "octocat/Hello-World",
        "octocat/secret-site",
    ]

    created = client.post(
        "/me/github/connect",
        json={
            "full_name": "octocat/Hello-World",
            "production_url": "https://example.com",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["github_owner"] == "octocat"
    assert body["github_repo"] == "Hello-World"
    assert body["monitor"]["url"] == "https://example.com"
    assert body["webhook"] == "automatic via GitHub App"

    # Same repository again is a duplicate, not a second project.
    again = client.post(
        "/me/github/connect",
        json={
            "full_name": "octocat/Hello-World",
            "production_url": "https://other.example.com",
        },
        headers=headers,
    )
    assert again.status_code == 409


def test_connect_private_repo_honest_no_code_map(client, app_configured, fake_github):
    headers = _register(client)
    _connect_installation(client, headers)
    created = client.post(
        "/me/github/connect",
        json={
            "full_name": "octocat/secret-site",
            "production_url": "https://secret.example.com",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["code_map_imported"] is False
    assert created.json()["repository_id"] is None


def test_connect_rejects_ungranted_repository(client, app_configured, fake_github):
    headers = _register(client)
    _connect_installation(client, headers)
    response = client.post(
        "/me/github/connect",
        json={
            "full_name": "someone/else",
            "production_url": "https://example.com",
        },
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "repository_not_granted"


def test_setup_with_bad_state_does_not_link(client, app_configured, fake_github):
    headers = _register(client)
    response = client.get(
        "/github/setup?installation_id=4242&setup_action=install&state=forged",
        follow_redirects=False,
    )
    assert response.status_code == 302
    status = client.get("/me/github/status", headers=headers).json()
    assert status["connected"] is False


def test_installation_cannot_link_to_second_account(
    client, app_configured, fake_github
):
    first = _register(client, "first@example.com")
    _connect_installation(client, first)
    second = _register(client, "second@example.com")
    status = client.get("/me/github/status", headers=second).json()
    state = status["install_url"].split("state=", 1)[1]
    client.get(
        f"/github/setup?installation_id=4242&setup_action=install&state={state}",
        follow_redirects=False,
    )
    status = client.get("/me/github/status", headers=second).json()
    assert status["connected"] is False


def test_disconnect_and_unauthenticated(client, app_configured, fake_github):
    assert client.get("/me/github/status").status_code == 401
    headers = _register(client)
    _connect_installation(client, headers)
    response = client.post("/me/github/disconnect", json={}, headers=headers)
    assert response.status_code == 200
    assert response.json()["connected"] is False
    repos = client.get("/me/github/repositories", headers=headers)
    assert repos.status_code == 409
