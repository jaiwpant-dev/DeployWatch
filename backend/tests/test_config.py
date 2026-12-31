"""Environment configuration: canonical names and documented fallbacks."""

from __future__ import annotations

import pytest

from app.core.config import Settings


def test_cors_canonical_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOYWATCH_CORS_ORIGINS", "https://a.example, https://b.example")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert Settings.from_env().cors_origins == ("https://a.example", "https://b.example")


def test_cors_legacy_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEPLOYWATCH_CORS_ORIGINS", raising=False)
    monkeypatch.setenv("CORS_ORIGINS", "https://legacy.example")
    assert Settings.from_env().cors_origins == ("https://legacy.example",)


def test_cors_canonical_wins_over_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOYWATCH_CORS_ORIGINS", "https://canonical.example")
    monkeypatch.setenv("CORS_ORIGINS", "https://legacy.example")
    assert Settings.from_env().cors_origins == ("https://canonical.example",)


def test_cors_defaults_to_local_dashboard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEPLOYWATCH_CORS_ORIGINS", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert Settings.from_env().cors_origins == (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )


def test_auth_secret_and_ttl_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEPLOYWATCH_AUTH_SECRET", "x" * 40)
    monkeypatch.setenv("DEPLOYWATCH_AUTH_TOKEN_TTL_SECONDS", "3600")
    settings = Settings.from_env()
    assert settings.auth_secret == "x" * 40
    assert settings.auth_token_ttl_seconds == 3600


def test_auth_defaults_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEPLOYWATCH_AUTH_SECRET", raising=False)
    monkeypatch.delenv("DEPLOYWATCH_AUTH_TOKEN_TTL_SECONDS", raising=False)
    settings = Settings.from_env()
    # No code-default secret: auth endpoints 503 until env provides one.
    assert settings.auth_secret is None
    assert settings.auth_token_ttl_seconds == 86_400
