"""Pydantic data contracts for the Insta Bay brand identity."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class AudienceSegment(BaseModel):
    """Target audience segment for Insta Bay campaigns."""

    name: str = Field(..., min_length=2)
    description: str = Field(..., min_length=5)
    primary_languages: list[str] = Field(..., min_length=1)
    arabic_register: str = Field(
        default="Modern Standard Arabic (clear, warm hospitality tone)",
        min_length=5,
    )
    key_motivators: list[str] = Field(..., min_length=1)


class ContentPillar(BaseModel):
    """Strategic content theme guiding campaign planning."""

    name: str = Field(..., min_length=2)
    description: str = Field(..., min_length=10)
    objective: str = Field(..., min_length=5)
    target_share_pct: int = Field(..., ge=5, le=80)


class LanguageGuidelines(BaseModel):
    """Bilingual writing rules distinguishing Arabic and English."""

    arabic_register: str = Field(..., min_length=10)
    arabic_style_rules: list[str] = Field(..., min_length=1)
    english_register: str = Field(..., min_length=10)
    english_style_rules: list[str] = Field(..., min_length=1)
    translation_policy: str = Field(..., min_length=10)


class HashtagStrategy(BaseModel):
    """Structured hashtag tiers and limits."""

    branded_tags: list[str] = Field(..., min_length=1)
    destination_tags: list[str] = Field(..., min_length=1)
    niche_tags: list[str] = Field(..., min_length=1)
    arabic_tags: list[str] = Field(..., min_length=1)
    max_hashtags_per_post: int = Field(default=12, ge=3, le=30)

    @field_validator("branded_tags", "destination_tags", "niche_tags", "arabic_tags")
    @classmethod
    def ensure_hash_prefix(cls, tags: list[str]) -> list[str]:
        """Ensure every configured hashtag starts with `#`."""
        for tag in tags:
            if not tag.startswith("#") or len(tag) < 2 or " " in tag:
                raise ValueError(f"Invalid hashtag format: '{tag}'")
        return tags


class BrandIdentity(BaseModel):
    """Complete Insta Bay brand specification."""

    brand_name: str = Field(..., min_length=2)
    location: str = Field(..., min_length=2)
    positioning: str = Field(..., min_length=10)
    mission: str = Field(..., min_length=10)
    personality_traits: list[str] = Field(..., min_length=3)
    audience_segments: list[AudienceSegment] = Field(..., min_length=2)
    tone_of_voice: list[str] = Field(..., min_length=2)
    preferred_vocabulary: list[str] = Field(..., min_length=3)
    words_and_claims_to_avoid: list[str] = Field(..., min_length=3)
    content_pillars: list[ContentPillar] = Field(..., min_length=3)
    visual_direction: dict[str, str] = Field(..., min_length=2)
    language_guidelines: LanguageGuidelines
    hashtag_strategy: HashtagStrategy
    posting_cadence: str = Field(..., min_length=5)
    marketing_objectives: list[str] = Field(..., min_length=2)
    factual_constraints: list[str] = Field(..., min_length=2)
    posting_times: list[str] = Field(
        default_factory=lambda: ["12:30 EET", "19:30 EET"],
        description="Posting windows the slot planner alternates between (optimizer may override per format).",
    )
    format_mix: dict[str, int] = Field(
        default_factory=lambda: {"reel": 40, "carousel": 30, "feed_post": 30},
        description="Default relative weights per Instagram format for new campaigns.",
    )

    @field_validator("format_mix")
    @classmethod
    def validate_format_mix(cls, mix: dict[str, int]) -> dict[str, int]:
        """Only allow known format keys and at least one positive weight."""
        allowed = {"reel", "carousel", "feed_post"}
        cleaned = {k: int(v) for k, v in mix.items() if k in allowed and int(v) >= 0}
        if not cleaned or sum(cleaned.values()) <= 0:
            return {"reel": 40, "carousel": 30, "feed_post": 30}
        return cleaned

    @property
    def pillar_names(self) -> list[str]:
        """Return the list of valid content pillar names."""
        return [pillar.name for pillar in self.content_pillars]
