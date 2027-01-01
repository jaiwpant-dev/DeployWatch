"""Authenticated encryption for stored third-party tokens (stdlib only).

GitHub OAuth tokens for the persistent connection are stored
encrypted, never plaintext. Construction is encrypt-then-MAC:
a key derived from DEPLOYWATCH_AUTH_SECRET (HKDF-style HMAC extract/
expand with a domain label), a per-record random nonce, an
HMAC-SHA256 counter-mode keystream XORed with the plaintext, and an
HMAC tag over nonce+ciphertext verified before decryption. Rotating
the auth secret invalidates stored tokens (users reconnect), which
is the safe failure mode.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from app.core.auth import require_auth_configured

_LABEL = b"deploywatch/github-token/v1"


def _keys() -> tuple[bytes, bytes]:
    secret = require_auth_configured().encode()
    prk = hmac.new(_LABEL, secret, hashlib.sha256).digest()
    enc = hmac.new(prk, b"enc", hashlib.sha256).digest()
    mac = hmac.new(prk, b"mac", hashlib.sha256).digest()
    return enc, mac


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = b""
    counter = 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"),
                        hashlib.sha256).digest()
        counter += 1
    return out[:length]


def encrypt_token(plaintext: str) -> str:
    enc_key, mac_key = _keys()
    nonce = secrets.token_bytes(16)
    data = plaintext.encode()
    cipher = bytes(a ^ b for a, b in zip(data, _keystream(enc_key, nonce, len(data))))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + cipher).decode()


def decrypt_token(stored: str) -> str | None:
    """Return the plaintext, or None if tampered/rotated/corrupt."""
    try:
        raw = base64.urlsafe_b64decode(stored.encode())
        nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
        if len(nonce) != 16 or len(tag) != 32:
            return None
        enc_key, mac_key = _keys()
        expected = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            return None
        data = bytes(a ^ b for a, b in zip(cipher, _keystream(enc_key, nonce, len(cipher))))
        return data.decode()
    except (ValueError, UnicodeDecodeError):
        return None
