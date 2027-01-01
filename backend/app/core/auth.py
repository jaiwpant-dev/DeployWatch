"""User authentication primitives (stdlib only, no new dependencies).

Choice: self-contained email/password users instead of Supabase Auth
JWT verification. Supabase access tokens may be HS256 (legacy shared
JWT secret) or asymmetric ES256/RS256 verified against the project
JWKS, depending on project signing-key settings this backend cannot
see; stdlib cannot verify the asymmetric variant, and either variant
would leave ``projects.owner_id`` pointing at an identity with no row
(and no foreign key) in this database. A local ``users`` table keeps
ownership enforceable, works offline in tests, and costs nothing.

Passwords are hashed with scrypt (hashlib) and a per-user random
salt; only the encoded hash is stored. Bearer tokens are compact
HS256 JWS/JWTs signed with ``DEPLOYWATCH_AUTH_SECRET`` (env only).
There is no code-default secret: when the secret is missing or
shorter than 32 characters every auth endpoint fails closed with
503, in public demo mode and locally alike, rather than issuing
tokens anyone could forge.

Known limits (documented, not hidden): no email verification or
password reset yet. Logout revokes outstanding tokens server-side by
bumping users.token_version (tokens carry their issue version).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.errors import ApiError

MIN_AUTH_SECRET_LENGTH = 32
_TOKEN_ISSUER = "deploywatch"
_TOKEN_AUDIENCE = "deploywatch-api"
_CLOCK_SKEW_SECONDS = 60

# scrypt work factors: interactive-login strength (RFC 7914) that a
# free-tier instance can afford per login (~50ms). Stored in the hash
# string so factors can be raised later without invalidating rows.
_SCRYPT_N = 16_384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SCRYPT_MAXMEM = 64 * 1024 * 1024


def require_auth_configured() -> str:
    """Return the signing secret or fail closed (503).

    Called by every auth/user endpoint before doing any work, so a
    deployment that forgot DEPLOYWATCH_AUTH_SECRET (public mode
    included) exposes no register/login/user surface at all.
    """
    secret = settings.auth_secret
    if secret is None or len(secret) < MIN_AUTH_SECRET_LENGTH:
        raise ApiError(
            503,
            "auth_not_configured",
            "User accounts are disabled until DEPLOYWATCH_AUTH_SECRET "
            f"(at least {MIN_AUTH_SECRET_LENGTH} characters) is set.",
        )
    return secret


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
        maxmem=_SCRYPT_MAXMEM,
    )
    return "$".join(
        [
            "scrypt",
            str(_SCRYPT_N),
            str(_SCRYPT_R),
            str(_SCRYPT_P),
            _b64encode(salt),
            _b64encode(digest),
        ]
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n_raw, r_raw, p_raw, salt_raw, digest_raw = encoded.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n_raw), int(r_raw), int(p_raw)
        # Bound stored parameters so a tampered row cannot turn login
        # into a memory/CPU denial of service.
        if not (1_024 <= n <= 1_048_576 and n & (n - 1) == 0):
            return False
        if not (1 <= r <= 32 and 1 <= p <= 16):
            return False
        salt = _b64decode(salt_raw)
        expected = _b64decode(digest_raw)
        if not (8 <= len(salt) <= 64 and 16 <= len(expected) <= 64):
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=_SCRYPT_MAXMEM,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


# Verified against on unknown-email logins so response timing does
# not reveal whether an account exists. Computed lazily once; the
# password behind it is random and never stored anywhere.
_dummy_hash: str | None = None


def verify_dummy_password(password: str) -> None:
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_urlsafe(32))
    verify_password(password, _dummy_hash)


def issue_token(user_id: str, email: str, token_version: int = 0) -> tuple[str, int]:
    """Return (bearer token, expires_in seconds) for a user."""
    secret = require_auth_configured()
    now = int(time.time())
    ttl = settings.auth_token_ttl_seconds
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": _TOKEN_ISSUER,
        "aud": _TOKEN_AUDIENCE,
        "sub": user_id,
        "email": email,
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_urlsafe(16),
        "tv": token_version,
    }
    signing_input = ".".join(
        [
            _b64encode(json.dumps(header, separators=(",", ":")).encode()),
            _b64encode(json.dumps(payload, separators=(",", ":")).encode()),
        ]
    )
    signature = hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{signing_input}.{_b64encode(signature)}", ttl


def _decode_token(token: str) -> dict:
    secret = require_auth_configured()
    parts = token.split(".")
    if len(parts) != 3:
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    signing_input = f"{parts[0]}.{parts[1]}"
    try:
        header = json.loads(_b64decode(parts[0]))
        payload = json.loads(_b64decode(parts[1]))
        signature = _b64decode(parts[2])
    except (ValueError, TypeError) as exc:
        raise ApiError(
            401, "unauthorized", "A valid bearer token is required."
        ) from exc
    # Pin the algorithm: never honour a token-chosen alg (none/RS256
    # confusion), only the HS256 this service issues.
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    expected = hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(signature, expected):
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    if not isinstance(payload, dict):
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    now = int(time.time())
    exp = payload.get("exp")
    iat = payload.get("iat")
    if (
        payload.get("iss") != _TOKEN_ISSUER
        or payload.get("aud") != _TOKEN_AUDIENCE
        or not isinstance(payload.get("sub"), str)
        or not payload["sub"]
        or not isinstance(exp, int)
        or exp <= now
        or not isinstance(iat, int)
        or iat > now + _CLOCK_SKEW_SECONDS
    ):
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    return payload


def require_current_user(
    db: Annotated[Session, Depends(get_db)],
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    """FastAPI dependency: the registered user behind the bearer token.

    The user row is loaded on every request, so deleting the account
    immediately invalidates its tokens. Returns the ORM ``User``;
    imported lazily to keep core free of a model import cycle.
    """
    require_auth_configured()
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    payload = _decode_token(token.strip())
    from app.deploywatch.models import User

    user = db.get(User, payload["sub"])
    # Logout bumps users.token_version; a token issued before that
    # (copied or otherwise) no longer matches and is rejected.
    if user is not None and payload.get("tv", 0) != (user.token_version or 0):
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    if user is None:
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")
    return user


def optional_current_user(
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
):
    """Best-effort user for mixed public/private reads.

    Returns None (never raises) when accounts are unconfigured, no
    bearer token is sent, or the token is invalid/expired: demo
    (owner-null) data stays publicly readable exactly as before,
    while owner-only data simply looks "not found" to everyone
    except its owner. Authenticated endpoints keep using
    require_current_user, which still fails closed.
    """
    try:
        return require_current_user(db, authorization)
    except ApiError:
        return None
