"""Pydantic data contracts for generated bilingual posts and Reels."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from app.schemas.campaign import ContentFormat


class ContentStatus(str, Enum):
    """Lifecycle status of an individual content asset."""

    DRAFT = "draft"
    VALIDATED = "validated"
    VALIDATION_FAILED = "validation_failed"
    EVALUATED = "evaluated"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVISION_REQUESTED = "revision_requested"
    PUBLISHED = "published"


class ReelScene(BaseModel):
    """Single ordered scene in a Reel storyboard."""

    scene_number: int = Field(..., ge=1)
    duration_seconds: int = Field(..., ge=1, le=60)
    visual_description: str = Field(..., min_length=5)
    arabic_voiceover: str = Field(..., min_length=2)
    english_voiceover: str = Field(..., min_length=2)
    text_overlay: str = Field(..., min_length=1)
    editing_notes: str = Field(..., min_length=3)


class ReelStoryboard(BaseModel):
    """Complete bilingual Reel script and scene-by-scene storyboard."""

    hook: str = Field(..., min_length=5)
    suggested_duration_seconds: int = Field(..., ge=5, le=90)
    audio_mood: str = Field(..., min_length=3)
    scenes: list[ReelScene] = Field(..., min_length=3)
    cta: str = Field(..., min_length=3)


class GeneratedPost(BaseModel):
    """Bilingual social media copy and creative brief."""

    arabic_caption: str = Field(..., min_length=5)
    english_caption: str = Field(..., min_length=5)
    hashtags: list[str] = Field(..., min_length=3)
    cta: str = Field(..., min_length=3)
    visual_brief: str = Field(..., min_length=10)
    content_objective: str = Field(..., min_length=5)
    target_audience: str = Field(..., min_length=2)

    @field_validator("hashtags")
    @classmethod
    def validate_hashtags(cls, tags: list[str]) -> list[str]:
        """Ensure hashtags are non-empty strings."""
        return [tag.strip() for tag in tags if tag.strip()]


class ContentItem(BaseModel):
    """Persisted content asset tying a calendar slot to generated copy/storyboard."""

    content_id: str = Field(default_factory=lambda: f"cnt_{uuid4().hex[:8]}")
    campaign_id: str = Field(..., min_length=3)
    calendar_item_id: str = Field(..., min_length=3)
    day_number: int = Field(..., ge=1, le=30)
    pillar: str = Field(..., min_length=2)
    content_format: ContentFormat
    post: GeneratedPost
    reel_storyboard: ReelStoryboard | None = None
    status: ContentStatus = ContentStatus.DRAFT
    revision_count: int = Field(default=0, ge=0)
    generation_latency_ms: float = Field(default=0.0, ge=0.0)
    token_usage: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    generation_model: str = Field(default="")
    llm_mode: str = Field(default="offline")
    content_hash: str = Field(default="")
    status_reason: str = Field(default="")
    planned_date: str | None = None
    scheduled_at: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
