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
