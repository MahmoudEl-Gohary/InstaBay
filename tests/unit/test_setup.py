"""Smoke tests for repository setup and configuration loading."""

from __future__ import annotations

from pathlib import Path

from app.core.config import PROJECT_ROOT, load_settings


def test_load_settings_defaults(tmp_path: Path, monkeypatch: object) -> None:
    """Verify default settings load cleanly without an API key."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # type: ignore[attr-defined]
    monkeypatch.delenv("GEMINI_MODEL", raising=False)  # type: ignore[attr-defined]
    settings = load_settings(env_file=tmp_path / "missing.env")
    assert settings.is_live_llm_enabled is False
    assert settings.gemini_model == "gemini-3.5-flash-lite"
    assert settings.max_revisions == 1
    assert settings.brand_path == PROJECT_ROOT / "data" / "brand" / "instabay.json"
