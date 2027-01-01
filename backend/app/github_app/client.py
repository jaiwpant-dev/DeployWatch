"""GitHub App API client: app JWT, installation tokens, repo listing.

Security notes:
- The app private key lives only in the hosting environment
  (``GITHUB_APP_PRIVATE_KEY``); it is never stored in the database,
  returned by an API, or logged.
- Installation access tokens are short-lived (GitHub expires them
  after an hour), minted on demand per request, and never persisted
  or sent to the browser.
- The signed ``state`` value binds an installation redirect to the
  DeployWatch user who started the connect flow, so an installation
  cannot be attached to somebody else's account by replaying a
  setup URL. It is HMAC-signed with the auth secret and expires.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.core.config import settings
from app.core.errors import ApiError

GITHUB_API = "https://api.github.com"
_STATE_TTL_SECONDS = 1800


def github_app_configured() -> bool:
    return bool(
        settings.github_app_id
        and settings.github_app_slug
        and settings.github_app_private_key
    )


def require_github_app_configured() -> None:
    if not github_app_configured():
        raise ApiError(
            503,
            "github_app_not_configured",
            "One-click GitHub connect is not enabled on this "
            "deployment yet. You can still add a website and paste a "
            "public repository URL manually.",
        )


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


# --- Signed state binding an install redirect to a user -------------


def make_state(user_id: str) -> str:
    payload = {
        "uid": user_id,
        "exp": int(time.time()) + _STATE_TTL_SECONDS,
        "nonce": secrets.token_urlsafe(16),
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":")).encode())
    signature = hmac.new(
        (settings.auth_secret or "").encode(), body.encode(), hashlib.sha256
    ).digest()
    return f"{body}.{_b64encode(signature)}"


def verify_state(state: str | None) -> str | None:
    """Return the bound user id, or None for any invalid/expired state."""
    if not state or not settings.auth_secret:
        return None
    try:
        body, signature = state.split(".", 1)
        expected = hmac.new(
            settings.auth_secret.encode(), body.encode(), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(_b64decode(signature), expected):
            return None
        payload = json.loads(_b64decode(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if int(payload.get("exp") or 0) < int(time.time()):
        return None
    uid = payload.get("uid")
    return uid if isinstance(uid, str) and uid else None


def install_url(user_id: str) -> str:
    return (
        f"https://github.com/apps/{settings.github_app_slug}"
        f"/installations/new?state={make_state(user_id)}"
    )


# --- GitHub API ------------------------------------------------------


class GitHubAppClient:
    """Thin client; tests substitute a fake with the same methods."""

    def _app_jwt(self) -> str:
        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT"}
        payload = {"iat": now - 60, "exp": now + 540, "iss": settings.github_app_id}
        signing_input = (
            f"{_b64encode(json.dumps(header, separators=(',', ':')).encode())}"
            f".{_b64encode(json.dumps(payload, separators=(',', ':')).encode())}"
        )
        pem = (settings.github_app_private_key or "").replace("\\n", "\n")
        try:
            key = serialization.load_pem_private_key(pem.encode(), password=None)
        except ValueError as exc:
            raise ApiError(
                503,
                "github_app_not_configured",
                "One-click GitHub connect is misconfigured on this deployment.",
            ) from exc
        signature = key.sign(
            signing_input.encode(), padding.PKCS1v15(), hashes.SHA256()
        )
        return f"{signing_input}.{_b64encode(signature)}"

    def _request(
        self, method: str, path: str, token: str
    ) -> httpx.Response:
        try:
            return httpx.request(
                method,
                f"{GITHUB_API}{path}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                timeout=20.0,
            )
        except httpx.HTTPError as exc:
            raise ApiError(
                502,
                "github_unreachable",
                "GitHub could not be reached. Please retry in a minute.",
            ) from exc

    def get_installation(self, installation_id: int) -> dict:
        response = self._request(
            "GET", f"/app/installations/{installation_id}", self._app_jwt()
        )
        if response.status_code == 404:
            raise ApiError(
                404, "installation_not_found", "That GitHub installation was not found."
            )
        if response.status_code != 200:
            raise ApiError(
                502, "github_unreachable", "GitHub could not verify the installation."
            )
        return response.json()

    def _installation_token(self, installation_id: int) -> str:
        response = self._request(
            "POST",
            f"/app/installations/{installation_id}/access_tokens",
            self._app_jwt(),
        )
        if response.status_code not in (200, 201):
            raise ApiError(
                502,
                "github_unreachable",
                "GitHub could not grant access to the installation. "
                "It may have been uninstalled; reconnect GitHub and retry.",
            )
        token = response.json().get("token")
        if not token:
            raise ApiError(502, "github_unreachable", "GitHub returned no token.")
        return token

    def list_repositories(self, installation_id: int) -> list[dict]:
        token = self._installation_token(installation_id)
        repositories: list[dict] = []
        for page in range(1, 4):  # bounded: at most 300 repositories
            response = self._request(
                "GET",
                f"/installation/repositories?per_page=100&page={page}",
                token,
            )
            if response.status_code != 200:
                raise ApiError(
                    502,
                    "github_unreachable",
                    "GitHub could not list the connected repositories.",
                )
            batch = response.json().get("repositories") or []
            repositories.extend(batch)
            if len(batch) < 100:
                break
        return repositories
