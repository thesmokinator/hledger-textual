"""Tests for the first-run default theme (issue #316)."""

from __future__ import annotations

from pathlib import Path

from hledger_textual.app import DEFAULT_THEME, HledgerTuiApp


def _make_app() -> HledgerTuiApp:
    """Create an app instance pointing at a journal that is never read."""
    return HledgerTuiApp(journal_file=Path("/tmp/test.journal"))


def test_default_theme_is_available():
    """The chosen default exists among Textual's themes."""
    assert DEFAULT_THEME in _make_app().available_themes


def test_no_saved_theme_uses_default(monkeypatch):
    """Without a saved theme the app starts on the deliberate default."""
    monkeypatch.setattr("hledger_textual.app.load_theme", lambda: None)
    assert _make_app().theme == DEFAULT_THEME


def test_saved_theme_wins_over_default(monkeypatch):
    """A saved, valid theme takes precedence over the default."""
    monkeypatch.setattr("hledger_textual.app.load_theme", lambda: "nord")
    assert _make_app().theme == "nord"


def test_invalid_saved_theme_falls_back_to_default(monkeypatch):
    """An unknown saved theme falls back to the default instead of crashing."""
    monkeypatch.setattr("hledger_textual.app.load_theme", lambda: "does-not-exist")
    assert _make_app().theme == DEFAULT_THEME
