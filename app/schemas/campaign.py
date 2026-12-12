"""Pydantic data contracts for campaigns and weekly content calendars."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field


class ContentFormat(str, Enum):
    """Supported Instagram content formats."""

    FEED_POST = "feed_post"
    CAROUSEL = "carousel"
    REEL = "reel"


class CampaignStatus(str, Enum):
    """Lifecycle status of a marketing campaign."""

    DRAFT = "draft"
    PLANNED = "planned"
    ACTIVE = "active"
    COMPLETED = "completed"


class ContentCalendarItem(BaseModel):
    """Single planned slot in a campaign content calendar."""

    item_id: str = Field(default_factory=lambda: f"cal_{uuid4().hex[:8]}")
    day_number: int = Field(..., ge=1, le=30)
    pillar: str = Field(..., min_length=2)
    content_format: ContentFormat
    target_audience: str = Field(..., min_length=2)
    marketing_objective: str = Field(..., min_length=5)
    content_idea: str = Field(..., min_length=10)
    suggested_cta: str = Field(..., min_length=3)
    suggested_posting_time: str = Field(..., min_length=3)
    planned_date: str | None = None
    scheduled_at: str | None = None


class Campaign(BaseModel):
    """Top-level marketing campaign container."""

    campaign_id: str = Field(default_factory=lambda: f"cmp_{uuid4().hex[:8]}")
    name: str = Field(..., min_length=3)
    objective: str = Field(..., min_length=5)
    target_audience: str = Field(..., min_length=2)
    duration_days: int = Field(default=7, ge=1, le=30)
    status: CampaignStatus = CampaignStatus.DRAFT
    optimization_context: list[str] = Field(default_factory=list)
    source_campaign_id: str | None = None
    pillar_mix: dict[str, float] = Field(default_factory=dict)
    format_mix: dict[str, float] = Field(default_factory=dict)
    posting_time_by_format: dict[str, str] = Field(default_factory=dict)
    calendar_items: list[ContentCalendarItem] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
