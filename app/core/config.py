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
    judge_model: str = ""
    llm_timeout_seconds: float = 60.0
    llm_rate_limit_delay_seconds: float = 0.0
    meta_access_token: str = ""
    ig_user_id: str = ""
    meta_graph_version: str = "v21.0"
    publishing_mode: str = "dry_run"
    gemini_rpm: float = 15.0
    judge_rpm: float = 5.0
    price_input_per_m_usd: float = 0.10
    price_output_per_m_usd: float = 0.40
    meta_image_url: str = ""  # legacy: imported once into the media pool, never used directly
    meta_video_url: str = ""  # legacy: imported once into the media pool, never used directly
    ig_daily_publish_limit: int = 50
    public_base_url: str = ""  # public address of this app, so Meta can fetch uploaded media files
    media_dir: Path = PROJECT_ROOT / "data" / "media"
    # Requests arriving through a tunnel / proxy may only fetch /media-files/* unless this is true
    # (the console has no login, so exposing it publicly would let anyone approve or publish).
    allow_remote_ui: bool = False

    def estimate_cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        """Pay-as-you-go equivalent cost from configured per-million token prices."""
        return round(
            (input_tokens * self.price_input_per_m_usd + output_tokens * self.price_output_per_m_usd) / 1_000_000,
            6,
        )

    @property
    def uses_separate_judge(self) -> bool:
        """Return True when the judge model differs from the generator model."""
        return self.effective_judge_model != self.gemini_model

    @property
    def is_live_llm_enabled(self) -> bool:
        """Return True when a non-empty Gemini API key is configured."""
        return bool(self.gemini_api_key.strip())

    @property
    def is_live_meta_enabled(self) -> bool:
        """Return True when Meta Graph API credentials are configured."""
        return bool(self.meta_access_token.strip() and self.ig_user_id.strip())

    @property
    def effective_judge_model(self) -> str:
        """Return judge model name, defaulting to gemini_model if unset."""
        return self.judge_model.strip() or self.gemini_model


def _resolve(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from `.env` (if present) and process environment.

    Args:
        env_file: Optional explicit path to a `.env` file.

    Returns:
        Populated Settings instance.
    """
    target_env = env_file if env_file is not None else PROJECT_ROOT / ".env"
    if target_env.exists():
        load_dotenv(dotenv_path=target_env, override=False)  # real environment variables win over .env

    db_raw = os.getenv("DATABASE_PATH", "data/instabay.db")
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
        database_path=db_path,
        brand_path=PROJECT_ROOT / "data" / "brand" / "instabay.json",
        prompts_dir=PROJECT_ROOT / "prompts",
        eval_pass_threshold=float(os.getenv("EVAL_PASS_THRESHOLD", "3.5")),
        max_revisions=int(os.getenv("MAX_REVISIONS", "1")),
        judge_model=os.getenv("JUDGE_MODEL", "").strip(),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "60")),
        llm_rate_limit_delay_seconds=float(os.getenv("LLM_RATE_LIMIT_DELAY_SECONDS", "0")),
        meta_access_token=os.getenv("META_ACCESS_TOKEN", "").strip(),
        ig_user_id=os.getenv("IG_USER_ID", "").strip(),
        meta_graph_version=os.getenv("META_GRAPH_VERSION", "v21.0").strip(),
        publishing_mode=os.getenv("PUBLISHING_MODE", "dry_run").strip().lower(),
        gemini_rpm=float(os.getenv("GEMINI_RPM", "15")),
        judge_rpm=float(os.getenv("JUDGE_RPM", "5")),
        price_input_per_m_usd=float(os.getenv("LLM_PRICE_INPUT_PER_M_USD", "0.10")),
        price_output_per_m_usd=float(os.getenv("LLM_PRICE_OUTPUT_PER_M_USD", "0.40")),
        meta_image_url=os.getenv("META_IMAGE_URL", "").strip(),
        meta_video_url=os.getenv("META_VIDEO_URL", "").strip(),
        ig_daily_publish_limit=int(os.getenv("IG_DAILY_PUBLISH_LIMIT", "50")),
        public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/"),
        media_dir=_resolve(os.getenv("MEDIA_DIR", "data/media")),
        allow_remote_ui=os.getenv("ALLOW_REMOTE_UI", "").strip().lower() in ("1", "true", "yes"),
    )
