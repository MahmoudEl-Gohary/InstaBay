"""Minimal CLI entry point for verifying the Insta Bay Marketing Engine."""

from __future__ import annotations

from app.core.config import load_settings


def main() -> None:
    """Print active configuration summary without exposing secrets."""
    settings = load_settings()
    mode = "LIVE (Gemini API)" if settings.is_live_llm_enabled else "OFFLINE / DEMO"
    print(f"Insta Bay Marketing Engine | Mode: {mode} | Model: {settings.gemini_model}")
    print(f"Database: {settings.database_path}")
    print(f"Brand file: {settings.brand_path}")


if __name__ == "__main__":
    main()
