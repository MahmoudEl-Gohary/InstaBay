"""Repository layer abstracting SQLite CRUD operations."""

from __future__ import annotations

from pathlib import Path

from app.schemas.campaign import Campaign
from app.schemas.content import ContentItem, ContentStatus
from app.schemas.evaluation import ContentEvaluation
from app.schemas.operations import (
    ApprovalDecision,
    ApprovalStatus,
    EngagementMetrics,
    OptimizationRecommendation,
    PublishingResult,
    PublishingStatus,
)
from app.storage.database import get_connection, init_database


class MarketingRepository:
    """Typed SQLite repository for all Insta Bay marketing entities."""

    def __init__(self, db_path: Path) -> None:
        """Initialize repository and ensure schema exists."""
        self._db_path = db_path
        init_database(db_path)

    def save_campaign(self, campaign: Campaign) -> None:
        """Insert or update a Campaign record."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO campaigns (
                    campaign_id, name, objective, target_audience,
                    duration_days, status, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(campaign_id) DO UPDATE SET
                    name=excluded.name,
                    objective=excluded.objective,
                    target_audience=excluded.target_audience,
                    duration_days=excluded.duration_days,
                    status=excluded.status,
                    payload_json=excluded.payload_json
                """,
                (
                    campaign.campaign_id,
                    campaign.name,
                    campaign.objective,
                    campaign.target_audience,
                    campaign.duration_days,
                    campaign.status.value,
                    campaign.model_dump_json(),
                    campaign.created_at.isoformat(),
                ),
            )

    def get_campaign(self, campaign_id: str) -> Campaign | None:
        """Retrieve a Campaign by ID, or None if missing."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                "SELECT payload_json FROM campaigns WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
        return Campaign.model_validate_json(row["payload_json"]) if row else None

    def list_campaigns(self) -> list[Campaign]:
        """Return all campaigns ordered newest first."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT payload_json FROM campaigns ORDER BY created_at DESC"
            ).fetchall()
        return [Campaign.model_validate_json(r["payload_json"]) for r in rows]

    def save_content_item(self, item: ContentItem) -> None:
        """Insert or update a ContentItem record."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO content_items (
                    content_id, campaign_id, calendar_item_id, day_number,
                    pillar, content_format, status, revision_count, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_id) DO UPDATE SET
                    status=excluded.status,
                    revision_count=excluded.revision_count,
                    payload_json=excluded.payload_json
                """,
                (
                    item.content_id,
                    item.campaign_id,
                    item.calendar_item_id,
                    item.day_number,
                    item.pillar,
                    item.content_format.value,
                    item.status.value,
                    item.revision_count,
                    item.model_dump_json(),
                    item.created_at.isoformat(),
                ),
            )

    def get_content_item(self, content_id: str) -> ContentItem | None:
        """Retrieve a ContentItem by ID."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                "SELECT payload_json FROM content_items WHERE content_id = ?",
                (content_id,),
            ).fetchone()
        return ContentItem.model_validate_json(row["payload_json"]) if row else None

    def list_content_for_campaign(self, campaign_id: str) -> list[ContentItem]:
        """List all ContentItems belonging to a campaign, ordered by day_number."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT payload_json FROM content_items WHERE campaign_id = ? ORDER BY day_number ASC",
                (campaign_id,),
            ).fetchall()
        return [ContentItem.model_validate_json(r["payload_json"]) for r in rows]

    def update_content_status(self, content_id: str, status: ContentStatus) -> None:
        """Update status on a persisted ContentItem."""
        item = self.get_content_item(content_id)
        if item is None:
            raise ValueError(f"ContentItem not found: {content_id}")
        item.status = status
        self.save_content_item(item)

    def save_evaluation(self, evaluation: ContentEvaluation) -> None:
        """Persist an evaluation record."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO evaluations (
                    content_id, average_score, recommendation, payload_json, evaluated_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    evaluation.content_id,
                    evaluation.scores.average_score,
                    evaluation.recommendation.value,
                    evaluation.model_dump_json(),
                    evaluation.evaluated_at.isoformat(),
                ),
            )

    def get_latest_evaluation(self, content_id: str) -> ContentEvaluation | None:
        """Return the most recent ContentEvaluation for a content item."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                "SELECT payload_json FROM evaluations WHERE content_id = ? ORDER BY id DESC LIMIT 1",
                (content_id,),
            ).fetchone()
        return ContentEvaluation.model_validate_json(row["payload_json"]) if row else None

    def save_approval_decision(self, decision: ApprovalDecision) -> None:
        """Persist a human approval decision."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO approval_events (
                    decision_id, content_id, status, reviewer, feedback, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.decision_id,
                    decision.content_id,
                    decision.status.value,
                    decision.reviewer,
                    decision.feedback,
                    decision.decided_at.isoformat(),
                ),
            )

    def get_latest_approval(self, content_id: str) -> ApprovalDecision | None:
        """Return the latest ApprovalDecision for a content item."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT decision_id, content_id, status, reviewer, feedback, decided_at
                FROM approval_events
                WHERE content_id = ?
                ORDER BY decided_at DESC, rowid DESC
                LIMIT 1
                """,
                (content_id,),
            ).fetchone()
        if row is None:
            return None
        return ApprovalDecision(
            decision_id=row["decision_id"],
            content_id=row["content_id"],
            status=ApprovalStatus(row["status"]),
            reviewer=row["reviewer"],
            feedback=row["feedback"],
            decided_at=row["decided_at"],
        )

    def save_publishing_result(self, result: PublishingResult) -> None:
        """Persist a publishing event."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO publishing_events (
                    publish_id, content_id, status, media_id, is_mock, error_message, published_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.publish_id,
                    result.content_id,
                    result.status.value,
                    result.media_id,
                    1 if result.is_mock else 0,
                    result.error_message,
                    result.published_at.isoformat(),
                ),
            )

    def get_latest_publishing_result(self, content_id: str) -> PublishingResult | None:
        """Return the most recent PublishingResult for a content item."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT publish_id, content_id, status, media_id, is_mock, error_message, published_at
                FROM publishing_events
                WHERE content_id = ?
                ORDER BY published_at DESC, rowid DESC
                LIMIT 1
                """,
                (content_id,),
            ).fetchone()
        if row is None:
            return None
        return PublishingResult(
            publish_id=row["publish_id"],
            content_id=row["content_id"],
            status=PublishingStatus(row["status"]),
            media_id=row["media_id"],
            is_mock=bool(row["is_mock"]),
            error_message=row["error_message"],
            published_at=row["published_at"],
        )

    def save_engagement_metrics(self, metrics: EngagementMetrics) -> None:
        """Persist engagement metrics for a content item."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO engagement_metrics (
                    metric_id, content_id, campaign_id, data_source, payload_json, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(metric_id) DO UPDATE SET
                    payload_json=excluded.payload_json
                """,
                (
                    metrics.metric_id,
                    metrics.content_id,
                    metrics.campaign_id,
                    metrics.data_source.value,
                    metrics.model_dump_json(),
                    metrics.recorded_at.isoformat(),
                ),
            )

    def list_metrics_for_campaign(self, campaign_id: str) -> list[EngagementMetrics]:
        """Return all EngagementMetrics for a campaign."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT payload_json FROM engagement_metrics WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchall()
        return [EngagementMetrics.model_validate_json(r["payload_json"]) for r in rows]

    def save_optimization_recommendation(self, rec: OptimizationRecommendation) -> None:
        """Persist an OptimizationRecommendation."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO optimization_recommendations (
                    recommendation_id, campaign_id, payload_json, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    rec.recommendation_id,
                    rec.campaign_id,
                    rec.model_dump_json(),
                    rec.created_at.isoformat(),
                ),
            )

    def get_latest_optimization(self, campaign_id: str) -> OptimizationRecommendation | None:
        """Return the latest OptimizationRecommendation for a campaign."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT payload_json FROM optimization_recommendations
                WHERE campaign_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (campaign_id,),
            ).fetchone()
        return OptimizationRecommendation.model_validate_json(row["payload_json"]) if row else None
