"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent.parent


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from `.env` and environment.

    Attributes:
        gemini_api_key: Google AI Studio API key. Empty string enables offline mode.
        gemini_model: Gemini model identifier used for generation and evaluation.
        database_path: Path to the SQLite database file.
        brand_path: Path to the Insta Bay brand identity JSON file.
        prompts_dir: Directory containing externalized prompt templates.
        eval_pass_threshold: Minimum average score (1-5) required to pass evaluation.
        max_revisions: Maximum automatic revision attempts per content item.
    """

    gemini_api_key: str
    gemini_model: str
    database_path: Path
    brand_path: Path
    prompts_dir: Path
    eval_pass_threshold: float
    max_revisions: int

    @property
    def is_live_llm_enabled(self) -> bool:
        """Return True when a non-empty Gemini API key is configured."""
        return bool(self.gemini_api_key.strip())


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from `.env` (if present) and process environment.

    Args:
        env_file: Optional explicit path to a `.env` file.

    Returns:
        Populated Settings instance.
    """
    target_env = env_file if env_file is not None else PROJECT_ROOT / ".env"
    if target_env.exists():
        load_dotenv(dotenv_path=target_env, override=False)

    db_raw = os.getenv("DATABASE_PATH", "data/instabay.db")
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        database_path=db_path,
        brand_path=PROJECT_ROOT / "data" / "brand" / "instabay.json",
        prompts_dir=PROJECT_ROOT / "prompts",
        eval_pass_threshold=float(os.getenv("EVAL_PASS_THRESHOLD", "3.5")),
        max_revisions=int(os.getenv("MAX_REVISIONS", "1")),
    )
