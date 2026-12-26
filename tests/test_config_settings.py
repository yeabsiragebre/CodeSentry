"""Compatibility tests for the CodeSentry environment namespace."""

from app.config.settings import setting


def test_canonical_setting_is_read(monkeypatch):
    monkeypatch.setenv("CODESENTRY_SAMPLE_SETTING", "new-value")

    assert setting("CODESENTRY_SAMPLE_SETTING") == "new-value"


def test_missing_setting_returns_default(monkeypatch):
    monkeypatch.delenv("CODESENTRY_SAMPLE_SETTING", raising=False)
    assert setting("CODESENTRY_SAMPLE_SETTING", "fallback") == "fallback"
