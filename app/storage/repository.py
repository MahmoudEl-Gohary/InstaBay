"""Repository layer abstracting SQLite CRUD operations."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.schemas.campaign import Campaign
from app.schemas.content import ContentItem, ContentStatus
from app.schemas.evaluation import ContentEvaluation
from app.schemas.media import MediaAsset, MediaKind
from app.schemas.operations import (
    ApprovalDecision,
    ApprovalStatus,
    AuditEvent,
    EngagementMetrics,
    JobItemRecord,
    JobItemStatus,
    JobRecord,
    JobStatus,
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

    def delete_campaign(self, campaign_id: str) -> int:
        """Delete a campaign and everything derived from it (content, evaluations, approvals,
        publishing events, metrics, recommendations, jobs). Returns the number of content items removed.

        Child rows are deleted explicitly (not only via ON DELETE CASCADE) so databases created
        before foreign keys were enforced are cleaned up too. The audit log is kept on purpose.
        """
        with get_connection(self._db_path) as conn:
            ids = [r["content_id"] for r in conn.execute(
                "SELECT content_id FROM content_items WHERE campaign_id = ?", (campaign_id,)
            ).fetchall()]
            for table in ("evaluations", "approval_events", "publishing_events", "engagement_metrics", "content_media"):
                conn.executemany(f"DELETE FROM {table} WHERE content_id = ?", [(i,) for i in ids])
            conn.execute("DELETE FROM engagement_metrics WHERE campaign_id = ?", (campaign_id,))
            conn.execute("DELETE FROM optimization_recommendations WHERE campaign_id = ?", (campaign_id,))
            conn.execute(
                "DELETE FROM job_items WHERE job_id IN (SELECT job_id FROM jobs WHERE campaign_id = ?)", (campaign_id,)
            )
            conn.execute("DELETE FROM jobs WHERE campaign_id = ?", (campaign_id,))
            conn.execute("DELETE FROM content_items WHERE campaign_id = ?", (campaign_id,))
            conn.execute("DELETE FROM campaigns WHERE campaign_id = ?", (campaign_id,))
        return len(ids)

    def save_content_item(self, item: ContentItem) -> None:
        """Insert or update a ContentItem record."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO content_items (
                    content_id, campaign_id, calendar_item_id, day_number,
                    pillar, content_format, status, revision_count,
                    content_hash, planned_date, scheduled_at, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_id) DO UPDATE SET
                    status=excluded.status,
                    revision_count=excluded.revision_count,
                    content_hash=excluded.content_hash,
                    planned_date=excluded.planned_date,
                    scheduled_at=excluded.scheduled_at,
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
                    item.content_hash,
                    item.planned_date,
                    item.scheduled_at,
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
                    decision_id, content_id, status, reviewer, feedback, content_hash, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.decision_id,
                    decision.content_id,
                    decision.status.value,
                    decision.reviewer,
                    decision.feedback,
                    decision.content_hash,
                    decision.decided_at.isoformat(),
                ),
            )

    def get_latest_approval(self, content_id: str) -> ApprovalDecision | None:
        """Return the latest ApprovalDecision for a content item."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT decision_id, content_id, status, reviewer, feedback, content_hash, decided_at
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
            content_hash=row["content_hash"] or "",
            decided_at=row["decided_at"],
        )

    def list_approvals_for_content(self, content_id: str) -> list[ApprovalDecision]:
        """Return all approval events for a content item ordered oldest first."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                """
                SELECT decision_id, content_id, status, reviewer, feedback, content_hash, decided_at
                FROM approval_events
                WHERE content_id = ?
                ORDER BY decided_at ASC, rowid ASC
                """,
                (content_id,),
            ).fetchall()
        return [
            ApprovalDecision(
                decision_id=r["decision_id"],
                content_id=r["content_id"],
                status=ApprovalStatus(r["status"]),
                reviewer=r["reviewer"],
                feedback=r["feedback"],
                content_hash=r["content_hash"] or "",
                decided_at=r["decided_at"],
            )
            for r in rows
        ]

    def save_publishing_result(self, result: PublishingResult) -> None:
        """Persist a publishing event."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO publishing_events (
                    publish_id, content_id, status, media_id, is_mock, error_message, published_at,
                    request_plan_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.publish_id,
                    result.content_id,
                    result.status.value,
                    result.media_id,
                    1 if result.is_mock else 0,
                    result.error_message,
                    result.published_at.isoformat(),
                    json.dumps(result.request_plan, ensure_ascii=False),
                ),
            )

    def get_latest_publishing_result(self, content_id: str) -> PublishingResult | None:
        """Return the most recent PublishingResult for a content item."""
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                """
                SELECT publish_id, content_id, status, media_id, is_mock, error_message, published_at,
                       request_plan_json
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
            request_plan=json.loads(row["request_plan_json"] or "[]"),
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
                    payload_json=excluded.payload_json,
                    recorded_at=excluded.recorded_at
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

    def delete_metrics_for_content(self, content_id: str, except_source: str | None = None) -> int:
        """Delete a content item's metrics, optionally keeping rows from ``except_source``."""
        with get_connection(self._db_path) as conn:
            if except_source is None:
                cur = conn.execute("DELETE FROM engagement_metrics WHERE content_id = ?", (content_id,))
            else:
                cur = conn.execute(
                    "DELETE FROM engagement_metrics WHERE content_id = ? AND data_source != ?",
                    (content_id, except_source),
                )
        return cur.rowcount

    # ------------------------------------------------------------------ media pool

    def save_media_asset(self, asset: MediaAsset) -> None:
        """Insert or update a media pool asset."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO media_assets (asset_id, kind, payload_json, created_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(asset_id) DO UPDATE SET kind=excluded.kind, payload_json=excluded.payload_json
                """,
                (asset.asset_id, asset.kind.value, asset.model_dump_json(), asset.created_at.isoformat()),
            )

    def get_media_asset(self, asset_id: str) -> MediaAsset | None:
        """Return one media asset by id."""
        with get_connection(self._db_path) as conn:
            row = conn.execute("SELECT payload_json FROM media_assets WHERE asset_id = ?", (asset_id,)).fetchone()
        return MediaAsset.model_validate_json(row["payload_json"]) if row else None

    def list_media_assets(self, kind: MediaKind | None = None) -> list[MediaAsset]:
        """List pool assets, newest first, optionally filtered by kind."""
        with get_connection(self._db_path) as conn:
            if kind is None:
                rows = conn.execute("SELECT payload_json FROM media_assets ORDER BY created_at DESC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM media_assets WHERE kind = ? ORDER BY created_at DESC", (kind.value,)
                ).fetchall()
        return [MediaAsset.model_validate_json(r["payload_json"]) for r in rows]

    def delete_media_asset(self, asset_id: str) -> None:
        """Delete an asset and every post selection that referenced it."""
        with get_connection(self._db_path) as conn:
            conn.execute("DELETE FROM content_media WHERE asset_id = ?", (asset_id,))
            conn.execute("DELETE FROM media_assets WHERE asset_id = ?", (asset_id,))

    def media_usage_counts(self) -> dict[str, int]:
        """Number of posts each asset is currently selected for."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT asset_id, COUNT(DISTINCT content_id) AS n FROM content_media GROUP BY asset_id"
            ).fetchall()
        return {r["asset_id"]: int(r["n"]) for r in rows}

    def set_content_media(self, content_id: str, asset_ids: list[str]) -> None:
        """Replace a post's ordered media selection."""
        with get_connection(self._db_path) as conn:
            conn.execute("DELETE FROM content_media WHERE content_id = ?", (content_id,))
            conn.executemany(
                "INSERT INTO content_media (content_id, position, asset_id) VALUES (?, ?, ?)",
                [(content_id, pos, aid) for pos, aid in enumerate(asset_ids)],
            )

    def get_content_media(self, content_id: str) -> list[MediaAsset]:
        """Return a post's selected assets in publishing order."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                """
                SELECT m.payload_json FROM content_media c
                JOIN media_assets m ON m.asset_id = c.asset_id
                WHERE c.content_id = ? ORDER BY c.position ASC
                """,
                (content_id,),
            ).fetchall()
        return [MediaAsset.model_validate_json(r["payload_json"]) for r in rows]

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

    def count_published_last_24h(self) -> int:
        """Count published events from the last 24 hours."""
        cutoff = datetime.now(timezone.utc).timestamp() - 86400
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT published_at FROM publishing_events WHERE status = ?",
                (PublishingStatus.PUBLISHED.value,),
            ).fetchall()
        count = 0
        for row in rows:
            try:
                ts = datetime.fromisoformat(row["published_at"]).timestamp()
                if ts >= cutoff:
                    count += 1
            except ValueError:
                continue
        return count

    def save_job(self, job: JobRecord) -> None:
        """Insert or update a background JobRecord."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, kind, campaign_id, status, total, done, failed,
                    tokens, cost_usd, error, created_at, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status=excluded.status,
                    total=excluded.total,
                    done=excluded.done,
                    failed=excluded.failed,
                    tokens=excluded.tokens,
                    cost_usd=excluded.cost_usd,
                    error=excluded.error,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at
                """,
                (
                    job.job_id,
                    job.kind,
                    job.campaign_id,
                    job.status.value,
                    job.total,
                    job.done,
                    job.failed,
                    job.tokens,
                    job.cost_usd,
                    job.error,
                    job.created_at,
                    job.started_at,
                    job.finished_at,
                ),
            )

    def get_job(self, job_id: str) -> JobRecord | None:
        """Retrieve a JobRecord by ID."""
        with get_connection(self._db_path) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        return JobRecord(
            job_id=row["job_id"],
            kind=row["kind"],
            campaign_id=row["campaign_id"],
            status=JobStatus(row["status"]),
            total=row["total"],
            done=row["done"],
            failed=row["failed"],
            tokens=row["tokens"],
            cost_usd=row["cost_usd"],
            error=row["error"],
            created_at=row["created_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )

    def list_jobs(self, campaign_id: str | None = None, limit: int = 20) -> list[JobRecord]:
        """List jobs ordered newest first."""
        with get_connection(self._db_path) as conn:
            if campaign_id:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE campaign_id = ? ORDER BY created_at DESC LIMIT ?",
                    (campaign_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            JobRecord(
                job_id=r["job_id"],
                kind=r["kind"],
                campaign_id=r["campaign_id"],
                status=JobStatus(r["status"]),
                total=r["total"],
                done=r["done"],
                failed=r["failed"],
                tokens=r["tokens"],
                cost_usd=r["cost_usd"],
                error=r["error"],
                created_at=r["created_at"],
                started_at=r["started_at"],
                finished_at=r["finished_at"],
            )
            for r in rows
        ]

    def save_job_item(self, item: JobItemRecord) -> None:
        """Insert or update a JobItemRecord."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO job_items (
                    job_id, slot_id, day_number, pillar, content_format,
                    status, error, started_at, finished_at, tokens, latency_ms, content_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, slot_id) DO UPDATE SET
                    status=excluded.status,
                    error=excluded.error,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at,
                    tokens=excluded.tokens,
                    latency_ms=excluded.latency_ms,
                    content_id=excluded.content_id
                """,
                (
                    item.job_id,
                    item.slot_id,
                    item.day_number,
                    item.pillar,
                    item.content_format,
                    item.status.value,
                    item.error,
                    item.started_at,
                    item.finished_at,
                    item.tokens,
                    item.latency_ms,
                    item.content_id,
                ),
            )

    def list_job_items(self, job_id: str) -> list[JobItemRecord]:
        """List all per-slot job items ordered by day_number."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM job_items WHERE job_id = ? ORDER BY day_number ASC, slot_id ASC",
                (job_id,),
            ).fetchall()
        return [
            JobItemRecord(
                job_id=r["job_id"],
                slot_id=r["slot_id"],
                day_number=r["day_number"],
                pillar=r["pillar"],
                content_format=r["content_format"],
                status=JobItemStatus(r["status"]),
                error=r["error"],
                started_at=r["started_at"],
                finished_at=r["finished_at"],
                tokens=r["tokens"],
                latency_ms=r["latency_ms"],
                content_id=r["content_id"],
            )
            for r in rows
        ]

    def fail_stale_running_jobs(self) -> int:
        """Mark any Running jobs left over from a previous process as Failed."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with get_connection(self._db_path) as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = ?, error = ?, finished_at = ?
                WHERE status = ?
                """,
                (
                    JobStatus.FAILED.value,
                    "Failed (server restarted)",
                    now_iso,
                    JobStatus.RUNNING.value,
                ),
            )
            return int(cur.rowcount or 0)

    def log_audit(
        self,
        actor: str,
        event: str,
        entity_type: str,
        entity_id: str,
        detail: dict[str, Any] | None = None,
    ) -> AuditEvent:
        """Append an immutable audit log record."""
        now_iso = datetime.now(timezone.utc).isoformat()
        detail_json = json.dumps(detail or {}, ensure_ascii=False)
        with get_connection(self._db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_log (ts, actor, event, entity_type, entity_id, detail_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (now_iso, actor, event, entity_type, entity_id, detail_json),
            )
            row_id = int(cur.lastrowid or 0)
        return AuditEvent(
            id=row_id,
            ts=now_iso,
            actor=actor,
            event=event,
            entity_type=entity_type,
            entity_id=entity_id,
            detail_json=detail_json,
        )

    def list_audit_events(
        self,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 100,
    ) -> list[AuditEvent]:
        """Return audit log entries ordered newest first."""
        with get_connection(self._db_path) as conn:
            if entity_type and entity_id:
                rows = conn.execute(
                    """
                    SELECT * FROM audit_log
                    WHERE entity_type = ? AND entity_id = ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (entity_type, entity_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            AuditEvent(
                id=r["id"],
                ts=r["ts"],
                actor=r["actor"],
                event=r["event"],
                entity_type=r["entity_type"],
                entity_id=r["entity_id"],
                detail_json=r["detail_json"],
            )
            for r in rows
        ]

    def set_setting(self, key: str, value: str) -> None:
        """Store a non-secret runtime setting in SQLite."""
        with get_connection(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO settings_kv (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (key, value),
            )

    def get_setting(self, key: str, default: str = "") -> str:
        """Retrieve a non-secret runtime setting from SQLite."""
        with get_connection(self._db_path) as conn:
            row = conn.execute("SELECT value FROM settings_kv WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default
