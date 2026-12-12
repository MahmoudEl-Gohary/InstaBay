"""Pydantic data contracts for approval, publishing, analytics, and optimization."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from app.schemas.campaign import ContentFormat


class ApprovalStatus(str, Enum):
    """Human-in-the-loop approval state."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVISION_REQUESTED = "revision_requested"


class ApprovalDecision(BaseModel):
    """Audit record for a human approval action."""

    decision_id: str = Field(default_factory=lambda: f"apr_{uuid4().hex[:8]}")
    content_id: str
    status: ApprovalStatus
    reviewer: str = Field(default="human_reviewer")
    feedback: str = Field(default="")
    content_hash: str = Field(default="")
    decided_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PublishingStatus(str, Enum):
    """State of a publishing attempt."""

    NOT_PUBLISHED = "not_published"
    PUBLISHED = "published"
    FAILED = "failed"
    BLOCKED = "blocked"


class PublishingResult(BaseModel):
    """Result returned by a PublisherAdapter implementation.

    ``request_plan`` lists the exact Graph API calls that were (live) or would have been (dry run)
    made, with the access token redacted, so dry runs are auditable against the real flow.
    """

    publish_id: str = Field(default_factory=lambda: f"pub_{uuid4().hex[:8]}")
    content_id: str
    status: PublishingStatus
    media_id: str | None = None
    is_mock: bool = True
    error_message: str | None = None
    request_plan: list[dict[str, Any]] = Field(default_factory=list)
    published_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DataSourceType(str, Enum):
    """Distinguishes synthetic simulation data from live API metrics."""

    SYNTHETIC = "synthetic"
    REAL = "real"


class EngagementMetrics(BaseModel):
    """Instagram engagement metrics for a single published asset."""

    metric_id: str = Field(default_factory=lambda: f"met_{uuid4().hex[:8]}")
    content_id: str
    campaign_id: str
    pillar: str
    content_format: ContentFormat
    target_audience: str
    reach: int = Field(..., ge=0)
    likes: int = Field(..., ge=0)
    comments: int = Field(..., ge=0)
    saves: int = Field(..., ge=0)
    shares: int = Field(..., ge=0)
    views: int = Field(default=0, ge=0)
    watch_through_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    posting_hour: str = Field(default="na", description="Hour bucket (HH, Cairo time) the asset was posted in.")
    data_source: DataSourceType = DataSourceType.SYNTHETIC
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AnalyticsSummary(BaseModel):
    """Aggregated performance report across a campaign or dataset."""

    total_items: int = Field(..., ge=0)
    average_reach: float = Field(..., ge=0.0)
    average_engagement_rate: float = Field(..., ge=0.0)
    average_save_rate: float = Field(..., ge=0.0)
    by_pillar: dict[str, dict[str, float]] = Field(default_factory=dict)
    by_format: dict[str, dict[str, float]] = Field(default_factory=dict)
    by_audience: dict[str, dict[str, float]] = Field(default_factory=dict)
    by_format_hour: dict[str, dict[str, float]] = Field(default_factory=dict)
    by_cta_intent: dict[str, dict[str, float]] = Field(default_factory=dict)
    average_watch_through: float | None = None
    data_sources_present: list[DataSourceType] = Field(default_factory=list)


class OptimizationRecommendation(BaseModel):
    """Actionable insight produced by the rule-based optimization engine."""

    recommendation_id: str = Field(default_factory=lambda: f"opt_{uuid4().hex[:8]}")
    campaign_id: str
    top_performing_pillar: str | None = None
    weakest_performing_pillar: str | None = None
    recommended_format_mix: dict[str, float] = Field(default_factory=dict)
    recommended_pillar_mix: dict[str, float] = Field(default_factory=dict)
    recommended_posting_times: dict[str, str] = Field(default_factory=dict)
    sample_size: int = 0
    experimentation_reserve_pct: int = Field(default=25, ge=10, le=50)
    action_items: list[str] = Field(default_factory=list)
    rationale: str = Field(..., min_length=5)
    is_synthetic_basis: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class JobStatus(str, Enum):
    """Fixed vocabulary status for background generation jobs."""

    QUEUED = "Queued"
    RUNNING = "Running"
    DONE = "Done"
    DONE_WITH_ERRORS = "Done with errors"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


class JobItemStatus(str, Enum):
    """Per-slot status within a background generation job."""

    QUEUED = "Queued"
    GENERATING = "Generating"
    VALIDATING = "Validating"
    EVALUATING = "Evaluating"
    REVISING = "Revising"
    DONE = "Done"
    FAILED = "Failed"


class JobItemRecord(BaseModel):
    """Tracks execution state for a single calendar slot inside a job."""

    job_id: str
    slot_id: str
    day_number: int = 1
    pillar: str = ""
    content_format: str = ""
    status: JobItemStatus = JobItemStatus.QUEUED
    error: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    tokens: int = 0
    latency_ms: float = 0.0
    content_id: str | None = None


class JobRecord(BaseModel):
    """Tracks overall state of a background generation job."""

    job_id: str = Field(default_factory=lambda: f"job_{uuid4().hex[:8]}")
    kind: str = "campaign_generation"
    campaign_id: str
    status: JobStatus = JobStatus.QUEUED
    total: int = 0
    done: int = 0
    failed: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    error: str = ""
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: str | None = None
    finished_at: str | None = None


class AuditEvent(BaseModel):
    """Immutable audit log entry for traceability."""

    id: int | None = None
    ts: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    actor: str = "system"
    event: str
    entity_type: str
    entity_id: str
    detail_json: str = "{}"
