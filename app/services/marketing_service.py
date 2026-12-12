"""Marketing service layer with background job runner, audit trail, and hash-bound approvals."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, BinaryIO

from app.analytics.engine import AnalyticsEngine
from app.analytics.features import posting_hour
from app.analytics.synthetic import SyntheticEngagementGenerator
from app.approval.manager import ApprovalManager
from app.brand.loader import load_brand_identity
from app.core.config import Settings
from app.core.hashing import compute_content_hash
from app.core.llm_client import BaseLLMClient, OfflineDemoLLMClient, create_llm_client
from app.evaluator.llm_evaluator import LLMContentEvaluator
from app.evaluator.validator import ContentValidator
from app.generator.generator import ContentGenerator
from app.generator.revision import QualityPipelineOutcome, RevisionWorkflow
from app.media.pool import (
    MAX_UPLOAD_BYTES,
    UPLOAD_EXTENSIONS,
    is_public_http_url,
    safe_upload_name,
    selection_problems,
)
from app.optimizer.engine import OptimizationEngine
from app.planner.planner import CampaignPlanner
from app.publishing.base import PublisherAdapter
from app.publishing.mock_instagram import MockInstagramPublisher
from app.schemas.brand import BrandIdentity
from app.schemas.campaign import Campaign, CampaignStatus, ContentFormat
from app.schemas.content import ContentItem, ContentStatus, GeneratedPost
from app.schemas.media import MediaAsset, MediaKind, MediaSource
from app.schemas.operations import (
    AnalyticsSummary,
    ApprovalDecision,
    ApprovalStatus,
    AuditEvent,
    DataSourceType,
    EngagementMetrics,
    JobItemRecord,
    JobItemStatus,
    JobRecord,
    JobStatus,
    OptimizationRecommendation,
    PublishingResult,
    PublishingStatus,
)
from app.storage.repository import MarketingRepository


class ApprovalBlockedError(ValueError):
    """Raised when a human tries to approve content that fails blocking validation."""


@dataclass
class MediaScanReport:
    """Outcome of scanning the media folder for files that are not in the pool yet."""

    folder: str
    added: list[MediaAsset] = field(default_factory=list)
    already_in_pool: int = 0
    ignored: int = 0
    rejected: list[tuple[str, str]] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)


_SCAN_IGNORE_KEY = "media_scan_ignore"


class MediaError(ValueError):
    """Raised for an invalid media pool action (bad URL, file type, size, or selection)."""


METRIC_SOURCES = ("auto", "live", "synthetic")


@dataclass
class IngestReport:
    """Outcome of one metrics load: what was saved and what could not be measured from the chosen source."""

    source: str
    metrics: list[EngagementMetrics] = field(default_factory=list)
    skipped_not_live: int = 0  # dry-run posts have no Instagram media to read Insights from
    failed: list[tuple[str, str]] = field(default_factory=list)  # (content_id, error)
    error: str = ""

    @property
    def real_count(self) -> int:
        return sum(1 for m in self.metrics if m.data_source == DataSourceType.REAL)

    @property
    def synthetic_count(self) -> int:
        return sum(1 for m in self.metrics if m.data_source == DataSourceType.SYNTHETIC)


def build_publisher(settings: Settings, repo: MarketingRepository) -> PublisherAdapter:
    """Return the live Meta Graph publisher only when explicitly enabled AND configured, else dry run."""
    if settings.publishing_mode == "live" and settings.is_live_meta_enabled:
        from app.publishing.meta_graph import MetaGraphPublisher

        return MetaGraphPublisher(
            repository=repo,
            access_token=settings.meta_access_token,
            ig_user_id=settings.ig_user_id,
            graph_version=settings.meta_graph_version,
            public_base_url=settings.public_base_url,
        )
    return MockInstagramPublisher(
        repo,
        graph_version=settings.meta_graph_version,
        ig_user_id=settings.ig_user_id,
        public_base_url=settings.public_base_url,
        daily_limit=settings.ig_daily_publish_limit,
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def display_status_for_item(item: ContentItem) -> str:
    """Map internal ContentStatus enum to the exact fixed UI vocabulary (section 3.3)."""
    mapping = {
        ContentStatus.DRAFT: "Draft",
        ContentStatus.VALIDATION_FAILED: "Validation failed",
        ContentStatus.VALIDATED: "Ready for review",
        ContentStatus.EVALUATED: "Ready for review",
        ContentStatus.PENDING_APPROVAL: "Ready for review",
        ContentStatus.APPROVED: "Approved",
        ContentStatus.REJECTED: "Rejected",
        ContentStatus.REVISION_REQUESTED: "Revision requested",
        ContentStatus.PUBLISHED: "Published (dry run)" if item.llm_mode != "live_meta" else "Published (live)",
    }
    return mapping.get(item.status, item.status.value)


class MarketingService:
    """Thread-safe service coordinating campaigns, background jobs, approvals, publishing, and analytics."""

    def __init__(
        self,
        settings: Settings,
        llm_client: BaseLLMClient | None = None,
        publisher: PublisherAdapter | None = None,
        random_state: int = 42,
    ) -> None:
        self.settings = settings
        self.repo = MarketingRepository(settings.database_path)
        self.repo.fail_stale_running_jobs()

        self._injected_llm = llm_client
        self._publisher = publisher or build_publisher(settings, self.repo)
        self._random_state = random_state

        self.validator = ContentValidator()
        self.approval_manager = ApprovalManager(self.repo)
        self.synthetic_generator = SyntheticEngagementGenerator(random_state=random_state)
        self.analytics_engine = AnalyticsEngine()
        self.optimizer = OptimizationEngine()

        self._cancel_flags: dict[str, threading.Event] = {}
        # Per-job quality outcomes kept in memory for benchmark / orchestrator callers
        self.job_outcomes: dict[str, list[QualityPipelineOutcome]] = {}
        self._lock = threading.Lock()
        self._worker_threads: list[threading.Thread] = []
        self._seed_media_from_env()

    def get_brand(self) -> BrandIdentity:
        """Load and return the current validated BrandIdentity."""
        return load_brand_identity(self.settings.brand_path)

    @property
    def publisher(self) -> PublisherAdapter:
        """Active publisher adapter (dry run unless live mode is enabled and configured)."""
        return self._publisher

    @property
    def is_live_publishing(self) -> bool:
        """True only when the live Meta adapter is active."""
        return not isinstance(self._publisher, MockInstagramPublisher)

    def _get_llm_client(self, mode: str | None = None) -> BaseLLMClient:
        """Generator client: live Gemini when a key is set (unless offline demo is requested)."""
        if self._injected_llm is not None:
            return self._injected_llm
        if mode == "offline_demo":
            return OfflineDemoLLMClient()
        return create_llm_client(
            self.settings.gemini_api_key,
            self.settings.gemini_model,
            requests_per_minute=self.settings.gemini_rpm,
            timeout_seconds=self.settings.llm_timeout_seconds,
        )

    def _get_judge_client(self, generator: BaseLLMClient) -> BaseLLMClient:
        """Judge client: a separate model when JUDGE_MODEL is configured (limits self-preference bias)."""
        if self._injected_llm is not None or generator.mode != "gemini_live" or not self.settings.uses_separate_judge:
            return generator
        return create_llm_client(
            self.settings.gemini_api_key,
            self.settings.effective_judge_model,
            requests_per_minute=self.settings.judge_rpm,
            timeout_seconds=self.settings.llm_timeout_seconds,
            temperature=0.0,
        )

    def build_quality_pipeline(self, llm: BaseLLMClient) -> RevisionWorkflow:
        """Validator + cross-model judge (with generator fallback) + bounded revision."""
        judge = self._get_judge_client(llm)
        evaluator = LLMContentEvaluator(
            judge,
            self.settings.prompts_dir,
            pass_threshold=self.settings.eval_pass_threshold,
            fallback_client=llm if judge is not llm else None,
        )
        return RevisionWorkflow(
            llm_client=llm,
            validator=self.validator,
            evaluator=evaluator,
            prompts_dir=self.settings.prompts_dir,
            max_revisions=self.settings.max_revisions,
        )

    def estimate_generation(self, duration_days: int) -> dict[str, Any]:
        """Estimate tokens / cost / time for a new campaign from this installation's own job history."""
        items = [
            ji
            for job in self.repo.list_jobs(limit=50)
            for ji in self.repo.list_job_items(job.job_id)
            if ji.status == JobItemStatus.DONE and ji.tokens > 0
        ]
        if not items:
            return {"has_history": False, "slots": duration_days}
        avg_tokens = sum(ji.tokens for ji in items) / len(items)
        avg_latency_s = sum(ji.latency_ms for ji in items) / len(items) / 1000.0
        # Assume a 4:1 input:output split when only totals are known for history rows
        est_tokens = int(avg_tokens * duration_days)
        return {
            "has_history": True,
            "slots": duration_days,
            "samples": len(items),
            "tokens": est_tokens,
            "cost_usd": self.settings.estimate_cost_usd(int(est_tokens * 0.8), int(est_tokens * 0.2)),
            "seconds": int(avg_latency_s * duration_days),
        }

    def create_campaign_job(
        self,
        name: str,
        objective: str,
        target_audience: str = "All Segments",
        duration_days: int = 7,
        start_date: str | None = None,
        optimization_insights: list[str] | None = None,
        mode: str | None = None,
        actor: str = "user",
        run_async: bool = True,
        pillar_mix: dict[str, float] | None = None,
        format_mix: dict[str, float] | None = None,
        posting_time_by_format: dict[str, str] | None = None,
        source_campaign_id: str | None = None,
    ) -> tuple[Campaign, JobRecord]:
        """Plan a campaign calendar, create a generation job, and start background processing."""
        brand = self.get_brand()
        llm = self._get_llm_client(mode=mode)
        planner = CampaignPlanner(llm, self.settings.prompts_dir)

        campaign = planner.create_campaign(
            brand=brand,
            name=name,
            objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            optimization_insights=optimization_insights,
            pillar_mix=pillar_mix,
            format_mix=format_mix,
            posting_time_by_format=posting_time_by_format,
        )
        campaign.source_campaign_id = source_campaign_id
        campaign.pillar_mix = pillar_mix or {p.name: float(p.target_share_pct) for p in brand.content_pillars}
        campaign.format_mix = format_mix or {k: float(v) for k, v in brand.format_mix.items()}
        campaign.posting_time_by_format = posting_time_by_format or {}

        base_date = date.fromisoformat(start_date) if start_date else date.today()
        for slot in campaign.calendar_items:
            slot_date = base_date + timedelta(days=slot.day_number - 1)
            slot.planned_date = slot_date.isoformat()
            slot.scheduled_at = f"{slot.planned_date} {slot.suggested_posting_time}"

        campaign.status = CampaignStatus.ACTIVE
        self.repo.save_campaign(campaign)

        job = JobRecord(
            kind="campaign_generation",
            campaign_id=campaign.campaign_id,
            status=JobStatus.QUEUED,
            total=len(campaign.calendar_items),
            tokens=planner.last_token_usage,
            cost_usd=self.settings.estimate_cost_usd(int(planner.last_token_usage * 0.8), int(planner.last_token_usage * 0.2)),
        )
        self.repo.save_job(job)

        for slot in campaign.calendar_items:
            self.repo.save_job_item(
                JobItemRecord(
                    job_id=job.job_id,
                    slot_id=slot.item_id,
                    day_number=slot.day_number,
                    pillar=slot.pillar,
                    content_format=slot.content_format.value,
                    status=JobItemStatus.QUEUED,
                )
            )

        self.repo.log_audit(
            actor=actor,
            event="campaign_job_created",
            entity_type="campaign",
            entity_id=campaign.campaign_id,
            detail={
                "job_id": job.job_id,
                "duration_days": duration_days,
                "mode": llm.mode,
                "source_campaign_id": source_campaign_id,
            },
        )

        cancel_event = threading.Event()
        with self._lock:
            self._cancel_flags[job.job_id] = cancel_event

        if run_async:
            thread = threading.Thread(
                target=self._execute_job,
                args=(job.job_id, mode, cancel_event),
                daemon=True,
            )
            self._worker_threads.append(thread)
            thread.start()
        else:
            self._execute_job(job.job_id, mode, cancel_event)

        return campaign, self.repo.get_job(job.job_id) or job

    def _execute_job(
        self,
        job_id: str,
        mode: str | None,
        cancel_event: threading.Event,
    ) -> None:
        """Process every queued or failed slot in a job, continuing past slot failures."""
        job = self.repo.get_job(job_id)
        if job is None:
            return
        campaign = self.repo.get_campaign(job.campaign_id)
        if campaign is None:
            job.status = JobStatus.FAILED
            job.error = f"Campaign '{job.campaign_id}' not found."
            job.finished_at = _now_iso()
            self.repo.save_job(job)
            return

        brand = self.get_brand()
        llm = self._get_llm_client(mode=mode)
        generator = ContentGenerator(llm, self.settings.prompts_dir)
        revision_wf = self.build_quality_pipeline(llm)

        job.status = JobStatus.RUNNING
        job.started_at = job.started_at or _now_iso()
        job.error = ""
        self.repo.save_job(job)

        slot_map = {s.item_id: s for s in campaign.calendar_items}
        job_items = self.repo.list_job_items(job_id)

        done_count = sum(1 for ji in job_items if ji.status == JobItemStatus.DONE)
        failed_count = 0
        total_tokens = job.tokens
        total_cost = job.cost_usd

        for ji in job_items:
            if ji.status == JobItemStatus.DONE:
                continue

            if cancel_event.is_set():
                job.status = JobStatus.CANCELLED
                job.finished_at = _now_iso()
                self.repo.save_job(job)
                self.repo.log_audit(
                    actor="system",
                    event="job_cancelled",
                    entity_type="job",
                    entity_id=job_id,
                    detail={"done": done_count, "total": job.total},
                )
                return

            slot = slot_map.get(ji.slot_id)
            if slot is None:
                ji.status = JobItemStatus.FAILED
                ji.error = f"Calendar slot '{ji.slot_id}' missing."
                ji.finished_at = _now_iso()
                self.repo.save_job_item(ji)
                failed_count += 1
                continue

            ji.status = JobItemStatus.GENERATING
            ji.error = ""
            ji.started_at = _now_iso()
            self.repo.save_job_item(ji)

            try:
                raw_item = generator.generate(brand, campaign.campaign_id, slot)
                ji.status = JobItemStatus.VALIDATING
                self.repo.save_job_item(ji)

                stage_map = {"evaluating": JobItemStatus.EVALUATING, "revising": JobItemStatus.REVISING}

                def _on_stage(stage: str, _ji: JobItemRecord = ji) -> None:
                    _ji.status = stage_map.get(stage, _ji.status)
                    self.repo.save_job_item(_ji)

                outcome = revision_wf.run(raw_item, brand, on_stage=_on_stage)
                item = outcome.item
                item.planned_date = slot.planned_date
                item.scheduled_at = slot.scheduled_at
                item.content_hash = compute_content_hash(item)
                item.generation_model = getattr(llm, "model_name", "") or self.settings.gemini_model
                if outcome.validation.errors:
                    item.status_reason = "; ".join(outcome.validation.errors)
                elif outcome.evaluation is not None and outcome.evaluation.detected_problems:
                    item.status_reason = "; ".join(outcome.evaluation.detected_problems)
                else:
                    item.status_reason = ""

                self.repo.save_content_item(item)
                if outcome.evaluation is not None:
                    self.repo.save_evaluation(outcome.evaluation)
                self.job_outcomes.setdefault(job_id, []).append(outcome)

                ji.status = JobItemStatus.DONE
                ji.content_id = item.content_id
                ji.tokens = item.token_usage + outcome.judge_tokens
                ji.latency_ms = item.generation_latency_ms
                ji.finished_at = _now_iso()
                self.repo.save_job_item(ji)

                done_count += 1
                total_tokens += item.token_usage + outcome.judge_tokens
                total_cost += self.settings.estimate_cost_usd(
                    item.input_tokens + int(outcome.judge_tokens * 0.8),
                    item.output_tokens + int(outcome.judge_tokens * 0.2),
                )
            except Exception as exc:  # noqa: BLE001
                ji.status = JobItemStatus.FAILED
                ji.error = str(exc)
                ji.finished_at = _now_iso()
                self.repo.save_job_item(ji)
                failed_count += 1
                self.repo.log_audit(
                    actor="system",
                    event="job_slot_failed",
                    entity_type="job",
                    entity_id=job_id,
                    detail={"slot_id": ji.slot_id, "error": str(exc)[:300]},
                )

            job.done = done_count
            job.failed = failed_count
            job.tokens = total_tokens
            job.cost_usd = round(total_cost, 6)
            self.repo.save_job(job)

        job.done = done_count
        job.failed = failed_count
        job.tokens = total_tokens
        job.cost_usd = round(total_cost, 6)
        job.finished_at = _now_iso()
        if failed_count == 0:
            job.status = JobStatus.DONE
        elif done_count > 0:
            job.status = JobStatus.DONE_WITH_ERRORS
        else:
            job.status = JobStatus.FAILED
        self.repo.save_job(job)

        self.repo.log_audit(
            actor="system",
            event="job_finished",
            entity_type="job",
            entity_id=job_id,
            detail={
                "status": job.status.value,
                "done": done_count,
                "failed": failed_count,
                "tokens": total_tokens,
            },
        )

    def get_job(self, job_id: str) -> tuple[JobRecord | None, list[JobItemRecord]]:
        """Return a job record and its per-slot item records."""
        job = self.repo.get_job(job_id)
        if job is None:
            return None, []
        return job, self.repo.list_job_items(job_id)

    def delete_campaign(self, campaign_id: str, actor: str = "user") -> dict[str, Any]:
        """Permanently delete a campaign and all its derived data.

        Refuses while a generation job for it is queued or running (cancel it first). Deleting a
        live-published campaign does NOT remove posts from Instagram — only local records.
        Campaigns that were optimized from this one keep working; their "learned from" link is dropped.
        """
        campaign = self.repo.get_campaign(campaign_id)
        if campaign is None:
            raise ValueError("Campaign not found.")
        jobs = self.repo.list_jobs(campaign_id=campaign_id, limit=50)
        if any(j.status in (JobStatus.QUEUED, JobStatus.RUNNING) for j in jobs):
            raise ApprovalBlockedError("A generation job is still running for this campaign. Cancel it first.")
        live_published = sum(1 for _, p in self.published_items(campaign_id) if not p.is_mock)
        removed = self.repo.delete_campaign(campaign_id)
        for j in jobs:
            self.job_outcomes.pop(j.job_id, None)
        for child in self.repo.list_campaigns():
            if child.source_campaign_id == campaign_id:
                child.source_campaign_id = None
                self.repo.save_campaign(child)
        self.repo.log_audit(
            actor=actor,
            event="campaign_deleted",
            entity_type="campaign",
            entity_id=campaign_id,
            detail={"name": campaign.name, "content_items": removed, "live_published_items": live_published},
        )
        return {"name": campaign.name, "content_items": removed, "live_published_items": live_published}

    def cancel_job(self, job_id: str, actor: str = "user") -> JobRecord | None:
        """Signal a running job to cancel cleanly."""
        job = self.repo.get_job(job_id)
        if job is None:
            return None
        with self._lock:
            flag = self._cancel_flags.get(job_id)
            if flag is not None:
                flag.set()
        if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
            job.status = JobStatus.CANCELLED
            job.finished_at = _now_iso()
            self.repo.save_job(job)
            self.repo.log_audit(
                actor=actor,
                event="job_cancel_requested",
                entity_type="job",
                entity_id=job_id,
                detail={},
            )
        return job

    def retry_failed_items(
        self,
        job_id: str,
        mode: str | None = None,
        actor: str = "user",
        run_async: bool = True,
    ) -> JobRecord | None:
        """Reset failed slots in a job back to Queued and re-run them."""
        job = self.repo.get_job(job_id)
        if job is None:
            return None

        items = self.repo.list_job_items(job_id)
        retried = 0
        for ji in items:
            if ji.status == JobItemStatus.FAILED:
                ji.status = JobItemStatus.QUEUED
                ji.error = ""
                ji.finished_at = None
                self.repo.save_job_item(ji)
                retried += 1

        if retried == 0:
            return job

        job.status = JobStatus.QUEUED
        job.failed = 0
        job.finished_at = None
        self.repo.save_job(job)
        self.repo.log_audit(
            actor=actor,
            event="job_retry_failed",
            entity_type="job",
            entity_id=job_id,
            detail={"retried_slots": retried},
        )

        cancel_event = threading.Event()
        with self._lock:
            self._cancel_flags[job.job_id] = cancel_event

        if run_async:
            thread = threading.Thread(
                target=self._execute_job,
                args=(job.job_id, mode, cancel_event),
                daemon=True,
            )
            self._worker_threads.append(thread)
            thread.start()
        else:
            self._execute_job(job.job_id, mode, cancel_event)

        return self.repo.get_job(job_id)

    def list_review_items(
        self,
        campaign_id: str,
        status: str | None = None,
        content_format: str | None = None,
        pillar: str | None = None,
        validation_failed: bool = False,
        score_below_threshold: bool = False,
    ) -> list[dict[str, Any]]:
        """Return enriched review queue items with optional filters."""
        brand = self.get_brand()
        items = self.repo.list_content_for_campaign(campaign_id)
        results: list[dict[str, Any]] = []

        for item in items:
            val = self.validator.validate(item, brand)
            ev = self.repo.get_latest_evaluation(item.content_id)
            avg_score = ev.scores.average_score if ev is not None else None
            approval = self.repo.get_latest_approval(item.content_id)
            pub = self.repo.get_latest_publishing_result(item.content_id)
            label = display_status_for_item(item)

            if status and status.lower() not in (item.status.value.lower(), label.lower()):
                continue
            if content_format and item.content_format.value != content_format:
                continue
            if pillar and item.pillar != pillar:
                continue
            if validation_failed and val.is_valid:
                continue
            if score_below_threshold and (
                avg_score is None or avg_score >= self.settings.eval_pass_threshold
            ):
                continue

            results.append(
                {
                    "item": item,
                    "status_label": label,
                    "validation": val,
                    "evaluation": ev,
                    "avg_score": avg_score,
                    "approval": approval,
                    "publishing": pub,
                }
            )
        return results

    def approve(
        self,
        content_id: str,
        reviewer: str = "human_reviewer",
        feedback: str = "",
    ) -> ApprovalDecision:
        """Approve a content item bound to its current content hash.

        Raises:
            ApprovalBlockedError: If the item fails blocking validation (fix or regenerate first).
        """
        item = self.repo.get_content_item(content_id)
        if item is None:
            raise ValueError(f"ContentItem '{content_id}' not found.")
        validation = self.validator.validate(item, self.get_brand())
        if not validation.is_valid:
            raise ApprovalBlockedError(
                "Cannot approve: content fails blocking checks (" + "; ".join(validation.errors) + ")."
            )
        decision = self.approval_manager.record_decision(
            content_id=content_id,
            status=ApprovalStatus.APPROVED,
            reviewer=reviewer,
            feedback=feedback,
        )
        self.repo.log_audit(
            actor=reviewer,
            event="content_approved",
            entity_type="content",
            entity_id=content_id,
            detail={"content_hash": decision.content_hash[:12], "feedback": feedback},
        )
        return decision

    def reject(
        self,
        content_id: str,
        reason: str,
        reviewer: str = "human_reviewer",
    ) -> ApprovalDecision:
        """Reject a content item with a required reason."""
        if not reason.strip():
            raise ValueError("Rejection reason is required.")
        decision = self.approval_manager.record_decision(
            content_id=content_id,
            status=ApprovalStatus.REJECTED,
            reviewer=reviewer,
            feedback=reason.strip(),
        )
        self.repo.log_audit(
            actor=reviewer,
            event="content_rejected",
            entity_type="content",
            entity_id=content_id,
            detail={"reason": reason.strip()},
        )
        return decision

    def request_revision(
        self,
        content_id: str,
        note: str,
        reviewer: str = "human_reviewer",
        mode: str | None = None,
    ) -> ContentItem:
        """Record revision request and regenerate item using the reviewer note."""
        if not note.strip():
            raise ValueError("Revision note is required.")
        self.approval_manager.record_decision(
            content_id=content_id,
            status=ApprovalStatus.REVISION_REQUESTED,
            reviewer=reviewer,
            feedback=note.strip(),
        )
        self.repo.log_audit(
            actor=reviewer,
            event="revision_requested",
            entity_type="content",
            entity_id=content_id,
            detail={"note": note.strip()},
        )
        return self.regenerate_item(content_id, instruction=note.strip(), actor=reviewer, mode=mode)

    def edit_content(
        self,
        content_id: str,
        arabic_caption: str,
        english_caption: str,
        hashtags: list[str],
        cta: str,
        visual_brief: str | None = None,
        actor: str = "human_reviewer",
    ) -> ContentItem:
        """Manually edit content, void prior approval via new hash, and re-run validation."""
        item = self.repo.get_content_item(content_id)
        if item is None:
            raise ValueError(f"ContentItem '{content_id}' not found.")

        item.post = GeneratedPost(
            arabic_caption=arabic_caption.strip(),
            english_caption=english_caption.strip(),
            hashtags=[t.strip() for t in hashtags if t.strip()],
            cta=cta.strip(),
            visual_brief=(visual_brief.strip() if visual_brief is not None else item.post.visual_brief),
            content_objective=item.post.content_objective,
            target_audience=item.post.target_audience,
        )
        item.content_hash = compute_content_hash(item)
        item.updated_at = datetime.now(timezone.utc)

        brand = self.get_brand()
        val = self.validator.validate(item, brand)
        if val.is_valid:
            item.status = ContentStatus.PENDING_APPROVAL
            item.status_reason = "Edited manually; approval reset."
        else:
            item.status = ContentStatus.VALIDATION_FAILED
            item.status_reason = "; ".join(val.errors)

        self.repo.save_content_item(item)
        self.repo.log_audit(
            actor=actor,
            event="content_edited",
            entity_type="content",
            entity_id=content_id,
            detail={"new_hash": item.content_hash[:12], "valid": val.is_valid},
        )
        return item

    def regenerate_item(
        self,
        content_id: str,
        instruction: str = "",
        actor: str = "user",
        mode: str | None = None,
    ) -> ContentItem:
        """Regenerate a single content item from its campaign slot."""
        item = self.repo.get_content_item(content_id)
        if item is None:
            raise ValueError(f"ContentItem '{content_id}' not found.")
        campaign = self.repo.get_campaign(item.campaign_id)
        if campaign is None:
            raise ValueError(f"Campaign '{item.campaign_id}' not found.")

        slot = next((s for s in campaign.calendar_items if s.item_id == item.calendar_item_id), None)
        if slot is None:
            raise ValueError(f"Calendar slot '{item.calendar_item_id}' not found.")

        if instruction:
            slot = slot.model_copy(deep=True)
            slot.content_idea = f"{slot.content_idea} | Reviewer instruction: {instruction}"

        brand = self.get_brand()
        llm = self._get_llm_client(mode=mode)
        generator = ContentGenerator(llm, self.settings.prompts_dir)
        fresh = generator.generate(brand, campaign.campaign_id, slot)
        # Same quality gate as the batch job: validation, judge, bounded auto-revision
        outcome = self.build_quality_pipeline(llm).run(fresh, brand)
        fresh = outcome.item

        item.post = fresh.post
        item.reel_storyboard = fresh.reel_storyboard
        item.revision_count += 1 + fresh.revision_count
        item.generation_latency_ms = fresh.generation_latency_ms
        item.token_usage += fresh.token_usage + outcome.judge_tokens
        item.input_tokens += fresh.input_tokens
        item.output_tokens += fresh.output_tokens
        item.llm_mode = fresh.llm_mode
        item.generation_model = fresh.generation_model or item.generation_model
        item.content_hash = compute_content_hash(item)
        item.updated_at = datetime.now(timezone.utc)

        val = outcome.validation
        item.status = ContentStatus.PENDING_APPROVAL if val.is_valid else ContentStatus.VALIDATION_FAILED
        if val.errors:
            item.status_reason = "; ".join(val.errors)
        elif outcome.evaluation is not None and outcome.evaluation.detected_problems:
            item.status_reason = "Regenerated; judge notes: " + "; ".join(outcome.evaluation.detected_problems)
        else:
            item.status_reason = "Regenerated; approval reset."

        self.repo.save_content_item(item)
        if outcome.evaluation is not None:
            outcome.evaluation.content_id = item.content_id
            self.repo.save_evaluation(outcome.evaluation)
        self.repo.log_audit(
            actor=actor,
            event="content_regenerated",
            entity_type="content",
            entity_id=content_id,
            detail={"instruction": instruction[:200], "new_hash": item.content_hash[:12]},
        )
        return item

    # ------------------------------------------------------------------ media pool

    def _seed_media_from_env(self) -> None:
        """One-time import of the legacy fixed META_IMAGE_URL / META_VIDEO_URL into the pool."""
        if self.repo.get_setting("media_env_seeded") == "1":
            return
        for kind, url in ((MediaKind.IMAGE, self.settings.meta_image_url), (MediaKind.VIDEO, self.settings.meta_video_url)):
            if url and is_public_http_url(url):
                self.repo.save_media_asset(MediaAsset(kind=kind, url=url, label=f"Imported from .env ({kind.value})"))
        self.repo.set_setting("media_env_seeded", "1")

    def list_media(self, kind: MediaKind | None = None) -> list[MediaAsset]:
        """List pool assets, newest first."""
        return self.repo.list_media_assets(kind)

    @staticmethod
    def _clean_tags(tags: str | list[str]) -> list[str]:
        raw = tags.split(",") if isinstance(tags, str) else tags
        return [t.strip() for t in raw if t and t.strip()][:20]

    def add_media_url(
        self, kind: MediaKind, url: str, label: str = "", tags: str | list[str] = "", actor: str = "user"
    ) -> MediaAsset:
        """Add a publicly hosted image/video (e.g. a CDN or S3 URL) to the pool."""
        url = url.strip()
        if not is_public_http_url(url):
            raise MediaError("Enter a full public URL starting with https:// (Instagram fetches the file from it).")
        if any(a.url == url for a in self.repo.list_media_assets()):
            raise MediaError("That URL is already in the media pool.")
        asset = MediaAsset(kind=kind, url=url, label=label.strip()[:120], tags=self._clean_tags(tags))
        self.repo.save_media_asset(asset)
        self.repo.log_audit(actor, "media_added", "media", asset.asset_id, {"kind": kind.value, "source": "url"})
        return asset

    def add_media_upload(
        self, original_name: str, stream: BinaryIO, label: str = "", tags: str | list[str] = "", actor: str = "user"
    ) -> MediaAsset:
        """Store an uploaded JPEG / MP4 / MOV in the media folder and add it to the pool."""
        asset = MediaAsset(kind=MediaKind.IMAGE, source=MediaSource.UPLOAD)
        resolved = safe_upload_name(asset.asset_id, original_name)
        if resolved is None:
            raise MediaError("Unsupported file type: Instagram accepts JPEG images and MP4/MOV videos.")
        filename, kind = resolved
        limit = MAX_UPLOAD_BYTES[kind]
        media_dir = self.settings.media_dir
        media_dir.mkdir(parents=True, exist_ok=True)
        target = media_dir / filename
        written = 0
        try:
            with target.open("wb") as out:
                while chunk := stream.read(1024 * 1024):
                    written += len(chunk)
                    if written > limit:
                        raise MediaError(f"File too large: {kind.value}s are limited to {limit // (1024 * 1024)} MB.")
                    out.write(chunk)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        if written == 0:
            target.unlink(missing_ok=True)
            raise MediaError("The uploaded file is empty.")
        asset.kind = kind
        asset.filename = filename
        asset.label = (label.strip() or Path(original_name).stem)[:120]
        asset.tags = self._clean_tags(tags)
        self.repo.save_media_asset(asset)
        self.repo.log_audit(
            actor, "media_added", "media", asset.asset_id, {"kind": kind.value, "source": "upload", "bytes": written}
        )
        return asset

    def _scan_ignore_list(self) -> set[str]:
        try:
            return set(json.loads(self.repo.get_setting(_SCAN_IGNORE_KEY, "[]")))
        except (TypeError, ValueError):
            return set()

    def scan_media_dir(self, actor: str = "user", include_removed: bool = False) -> MediaScanReport:
        """Register every JPEG / MP4 / MOV under MEDIA_DIR that is not in the pool yet.

        Files are used in place (never copied or renamed). A sub-folder name becomes a tag, e.g.
        ``data/media/reef/turtle.jpg`` gets the tag ``reef``. Files removed from the pool earlier are
        remembered and skipped, so a scan never brings back something a person deliberately removed.
        """
        root = self.settings.media_dir
        root.mkdir(parents=True, exist_ok=True)
        report = MediaScanReport(folder=str(root))
        known = {a.filename for a in self.repo.list_media_assets() if a.source == MediaSource.UPLOAD and a.filename}
        if include_removed:
            self.repo.set_setting(_SCAN_IGNORE_KEY, "[]")
        ignore = self._scan_ignore_list()
        for path in sorted(root.rglob("*")):
            rel_parts = path.relative_to(root).parts
            if path.is_symlink() or not path.is_file() or any(part.startswith(".") for part in rel_parts):
                continue
            kind = UPLOAD_EXTENSIONS.get(path.suffix.lower())
            rel = "/".join(rel_parts)
            if kind is None:
                continue  # silently skip non-media files (notes, thumbnails, .DS_Store …)
            if rel in known:
                report.already_in_pool += 1
                continue
            if rel in ignore:
                report.ignored += 1
                continue
            size = path.stat().st_size
            if size == 0:
                report.rejected.append((rel, "empty file"))
                continue
            if size > MAX_UPLOAD_BYTES[kind]:
                report.rejected.append((rel, f"over the {MAX_UPLOAD_BYTES[kind] // (1024 * 1024)} MB Instagram limit"))
                continue
            label = path.stem.replace("_", " ").replace("-", " ").strip()[:120] or path.stem
            tags = self._clean_tags([p.replace("_", " ") for p in rel_parts[:-1]])
            asset = MediaAsset(kind=kind, source=MediaSource.UPLOAD, filename=rel, label=label, tags=tags, imported=True)
            self.repo.save_media_asset(asset)
            report.added.append(asset)
        report.missing_files = sorted(
            a.filename
            for a in self.repo.list_media_assets()
            if a.source == MediaSource.UPLOAD and a.filename and not (root / a.filename).is_file()
        )
        self.repo.log_audit(
            actor,
            "media_scanned",
            "media",
            "folder",
            {
                "added": len(report.added),
                "already_in_pool": report.already_in_pool,
                "ignored": report.ignored,
                "rejected": len(report.rejected),
                "missing": len(report.missing_files),
            },
        )
        return report

    def delete_media(self, asset_id: str, actor: str = "user") -> None:
        """Remove an asset from the pool (and from any unpublished post selections).

        Files this app stored (uploads) are deleted. Files found by a folder scan belong to the user:
        they stay on disk and are remembered so the next scan does not add them back.
        """
        asset = self.repo.get_media_asset(asset_id)
        if asset is None:
            raise MediaError("Media not found.")
        self.repo.delete_media_asset(asset_id)
        if asset.source == MediaSource.UPLOAD and asset.filename:
            if asset.imported:
                ignore = self._scan_ignore_list() | {asset.filename}
                self.repo.set_setting(_SCAN_IGNORE_KEY, json.dumps(sorted(ignore)))
            else:
                (self.settings.media_dir / asset.filename).unlink(missing_ok=True)
        self.repo.log_audit(actor, "media_deleted", "media", asset_id, {"kind": asset.kind.value})

    def set_content_media(self, content_id: str, asset_ids: list[str], actor: str = "user") -> list[MediaAsset]:
        """Choose (in order) which pool assets a post will publish with."""
        item = self.repo.get_content_item(content_id)
        if item is None:
            raise MediaError(f"Content '{content_id}' not found.")
        pub = self.repo.get_latest_publishing_result(content_id)
        if pub is not None and pub.status == PublishingStatus.PUBLISHED:
            raise MediaError("This post is already published; its media can no longer be changed.")
        ordered = list(dict.fromkeys(asset_ids))
        assets = [self.repo.get_media_asset(a) for a in ordered]
        if any(a is None for a in assets):
            raise MediaError("One of the selected media items no longer exists.")
        chosen = [a for a in assets if a is not None]
        problems = selection_problems(item.content_format, chosen)
        if problems:
            raise MediaError(" ".join(problems))
        self.repo.set_content_media(content_id, ordered)
        self.repo.log_audit(actor, "media_selected", "content", content_id, {"asset_ids": ordered})
        return chosen

    def media_ok(self, item: ContentItem) -> bool:
        """True when the post's current media selection satisfies its format rule."""
        return not selection_problems(item.content_format, self.repo.get_content_media(item.content_id))

    def publish_item(self, content_id: str, actor: str = "user") -> PublishingResult:
        """Publish an approved content item through the configured PublisherAdapter."""
        result = self._publisher.publish(content_id)
        self.repo.log_audit(
            actor=actor,
            event="publish_attempt",
            entity_type="content",
            entity_id=content_id,
            detail={
                "status": result.status.value,
                "media_id": result.media_id,
                "is_mock": result.is_mock,
                "error": result.error_message,
            },
        )
        return result

    def publish_all_approved(self, campaign_id: str, actor: str = "user") -> list[PublishingResult]:
        """Publish every currently approved (and hash-valid) item in a campaign."""
        items = self.repo.list_content_for_campaign(campaign_id)
        results: list[PublishingResult] = []
        for item in items:
            if self.approval_manager.is_approved(item.content_id):
                pub = self.repo.get_latest_publishing_result(item.content_id)
                if pub is not None and pub.status == PublishingStatus.PUBLISHED:
                    continue
                results.append(self.publish_item(item.content_id, actor=actor))
        return results

    def published_items(self, campaign_id: str) -> list[tuple[ContentItem, PublishingResult]]:
        """Return (item, latest publish result) for every successfully published item in a campaign."""
        pairs: list[tuple[ContentItem, PublishingResult]] = []
        for item in self.repo.list_content_for_campaign(campaign_id):
            pub = self.repo.get_latest_publishing_result(item.content_id)
            if pub is not None and pub.status == PublishingStatus.PUBLISHED:
                pairs.append((item, pub))
        return pairs

    def ingest_metrics(
        self, campaign_id: str, actor: str = "system", source: str = "auto"
    ) -> list[EngagementMetrics]:
        """Ingest engagement for PUBLISHED items and return the saved metrics (see ``ingest_metrics_report``)."""
        return self.ingest_metrics_report(campaign_id, actor=actor, source=source).metrics

    def ingest_metrics_report(self, campaign_id: str, actor: str = "system", source: str = "auto") -> IngestReport:
        """Load engagement for PUBLISHED items from the chosen source.

        * ``live``      - read Instagram Insights for posts published live (needs Meta credentials);
                          dry-run posts are skipped because they have no Instagram media.
        * ``synthetic`` - run every published post through the content-aware simulator.
        * ``auto``      - live Insights where possible, simulator for the rest.

        A post keeps metrics from one source only: loading from a new source replaces the old numbers,
        so real and simulated results are never mixed for the same post. Idempotent per item.
        """
        if source not in METRIC_SOURCES:
            raise ValueError(f"Unknown metrics source '{source}'. Use one of: {', '.join(METRIC_SOURCES)}.")
        report = IngestReport(source=source)
        published = self.published_items(campaign_id)
        live_pairs = [(i, p) for i, p in published if not p.is_mock and p.media_id]
        dry_items = [i for i, p in published if p.is_mock or not p.media_id]

        sim_items: list[ContentItem] = []
        if source == "synthetic":
            sim_items = [i for i, _ in published]
        else:
            if source == "live":
                report.skipped_not_live = len(dry_items)
                if not self.settings.is_live_meta_enabled:
                    report.error = "Live Insights need META_ACCESS_TOKEN and IG_USER_ID in .env."
                elif not live_pairs:
                    report.error = "No posts in this campaign were published live to Instagram yet."
            else:
                sim_items = list(dry_items)
            if live_pairs and self.settings.is_live_meta_enabled:
                report.metrics += self._fetch_live_metrics(live_pairs, report)
            elif source == "auto":
                sim_items += [i for i, _ in live_pairs]

        report.metrics += self.synthetic_generator.generate_for_items(sim_items)
        for m in report.metrics:
            self.repo.delete_metrics_for_content(m.content_id, except_source=m.data_source.value)
            self.repo.save_engagement_metrics(m)
        self.repo.log_audit(
            actor=actor,
            event="metrics_ingested",
            entity_type="campaign",
            entity_id=campaign_id,
            detail={
                "source": source,
                "count": len(report.metrics),
                "real": report.real_count,
                "synthetic": report.synthetic_count,
                "skipped_not_live": report.skipped_not_live,
                "failed": len(report.failed),
            },
        )
        return report

    def _fetch_live_metrics(
        self, live_pairs: list[tuple[ContentItem, PublishingResult]], report: IngestReport
    ) -> list[EngagementMetrics]:
        from app.analytics.meta_insights import MetaInsightsClient

        client = MetaInsightsClient(self.settings.meta_access_token, self.settings.meta_graph_version)
        out: list[EngagementMetrics] = []
        for item, pub in live_pairs:
            try:
                m = client.fetch_media_metrics(
                    media_id=str(pub.media_id),
                    content_id=item.content_id,
                    campaign_id=item.campaign_id,
                    pillar=item.pillar,
                    content_format=item.content_format,
                    target_audience=item.post.target_audience,
                    declared_duration_seconds=(
                        item.reel_storyboard.suggested_duration_seconds if item.reel_storyboard else None
                    ),
                )
                m.metric_id = f"met_{item.content_id}_real"
                m.posting_hour = posting_hour(item.scheduled_at)
                out.append(m)
            except Exception as exc:  # noqa: BLE001
                err = str(exc).replace(self.settings.meta_access_token, "[REDACTED]")[:200]
                report.failed.append((item.content_id, err))
                self.repo.log_audit("system", "insights_failed", "content", item.content_id, {"error": err})
        return out

    def run_analysis(self, campaign_id: str) -> AnalyticsSummary:
        """Compute analytics summary for a campaign's persisted metrics."""
        metrics = self.repo.list_metrics_for_campaign(campaign_id)
        items = self.repo.list_content_for_campaign(campaign_id)
        return self.analytics_engine.analyze(metrics, items=items)

    def compute_recommendations(self, campaign_id: str) -> OptimizationRecommendation:
        """Compute (without persisting) optimization recommendations from campaign metrics."""
        summary = self.run_analysis(campaign_id)
        campaign = self.repo.get_campaign(campaign_id)
        brand = self.get_brand()
        pillar_base = (campaign.pillar_mix if campaign and campaign.pillar_mix else None) or {
            p.name: float(p.target_share_pct) for p in brand.content_pillars
        }
        pillar_base = {k: v for k, v in pillar_base.items() if k in set(brand.pillar_names)} or {
            p.name: float(p.target_share_pct) for p in brand.content_pillars
        }
        format_base = (campaign.format_mix if campaign and campaign.format_mix else None) or {
            k: float(v) for k, v in brand.format_mix.items()
        }
        return self.optimizer.recommend(
            campaign_id,
            summary,
            baseline_pillar_mix=pillar_base,
            baseline_format_mix=format_base,
            posting_times=brand.posting_times,
        )

    def get_recommendations(self, campaign_id: str) -> OptimizationRecommendation:
        """Compute and persist optimization recommendations from campaign metrics."""
        rec = self.compute_recommendations(campaign_id)
        self.repo.save_optimization_recommendation(rec)
        self.repo.log_audit(
            actor="system",
            event="optimization_generated",
            entity_type="campaign",
            entity_id=campaign_id,
            detail={"top_pillar": rec.top_performing_pillar, "actions": len(rec.action_items)},
        )
        return rec

    def create_next_campaign(
        self,
        previous_campaign_id: str,
        name: str | None = None,
        duration_days: int = 7,
        mode: str | None = None,
        actor: str = "user",
        run_async: bool = True,
        start_date: str | None = None,
    ) -> tuple[Campaign, JobRecord]:
        """Create a follow-up campaign that applies the previous campaign's structured recommendations."""
        rec = self.get_recommendations(previous_campaign_id)
        prev = self.repo.get_campaign(previous_campaign_id)
        campaign_name = name or f"{prev.name if prev else previous_campaign_id} — optimized"
        return self.create_campaign_job(
            name=campaign_name,
            objective=prev.objective if prev else "Apply optimization insights from previous campaign",
            target_audience=prev.target_audience if prev else "All Segments",
            duration_days=duration_days,
            start_date=start_date,
            optimization_insights=rec.action_items,
            mode=mode,
            actor=actor,
            run_async=run_async,
            pillar_mix=rec.recommended_pillar_mix or None,
            format_mix=rec.recommended_format_mix or None,
            posting_time_by_format=rec.recommended_posting_times or None,
            source_campaign_id=previous_campaign_id,
        )

    def run_benchmark(self, mode: str = "offline") -> dict[str, Any]:
        """Execute the benchmark suite and return the results dictionary."""
        from benchmarks.run_benchmark import run_benchmark as _run_bm

        return _run_bm(force_offline=(mode == "offline"))

    def list_audit_events(
        self,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 100,
    ) -> list[AuditEvent]:
        """Fetch audit log events."""
        return self.repo.list_audit_events(
            entity_type=entity_type,
            entity_id=entity_id,
            limit=limit,
        )

    def count_published_last_24h(self) -> int:
        """Return number of items published in the trailing 24 hours."""
        return self.repo.count_published_last_24h()
