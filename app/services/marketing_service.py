"""Marketing service layer with background job runner, audit trail, and hash-bound approvals."""

from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.analytics.engine import AnalyticsEngine
from app.analytics.synthetic import SyntheticEngagementGenerator
from app.approval.manager import ApprovalManager
from app.brand.loader import load_brand_identity
from app.core.config import Settings
from app.core.hashing import compute_content_hash
from app.core.llm_client import BaseLLMClient, OfflineDemoLLMClient, create_llm_client
from app.evaluator.llm_evaluator import LLMContentEvaluator
from app.evaluator.validator import ContentValidator
from app.generator.generator import ContentGenerator
from app.generator.revision import RevisionWorkflow
from app.optimizer.engine import OptimizationEngine
from app.planner.planner import CampaignPlanner
from app.publishing.base import PublisherAdapter
from app.publishing.mock_instagram import MockInstagramPublisher
from app.schemas.brand import BrandIdentity
from app.schemas.campaign import Campaign, CampaignStatus, ContentFormat
from app.schemas.content import ContentItem, ContentStatus, GeneratedPost
from app.schemas.operations import (
    AnalyticsSummary,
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
from app.storage.repository import MarketingRepository


# Approximate pay-as-you-go estimate for Gemini Flash ($0.10/1M in, $0.40/1M out)
_EST_COST_PER_TOKEN_USD = 0.00000025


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
        self._publisher = publisher or MockInstagramPublisher(self.repo)
        self._random_state = random_state

        self.validator = ContentValidator()
        self.approval_manager = ApprovalManager(self.repo)
        self.synthetic_generator = SyntheticEngagementGenerator(random_state=random_state)
        self.analytics_engine = AnalyticsEngine()
        self.optimizer = OptimizationEngine()

        self._cancel_flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._worker_threads: list[threading.Thread] = []

    def get_brand(self) -> BrandIdentity:
        """Load and return the current validated BrandIdentity."""
        return load_brand_identity(self.settings.brand_path)

    def _get_llm_client(self, mode: str | None = None) -> BaseLLMClient:
        if self._injected_llm is not None:
            return self._injected_llm
        if mode == "offline_demo":
            return OfflineDemoLLMClient()
        if mode == "live" and self.settings.is_live_llm_enabled:
            return create_llm_client(self.settings.gemini_api_key, self.settings.gemini_model)
        return create_llm_client(self.settings.gemini_api_key, self.settings.gemini_model)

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
        )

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
            detail={"job_id": job.job_id, "duration_days": duration_days, "mode": llm.mode},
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
        evaluator = LLMContentEvaluator(
            llm, self.settings.prompts_dir, pass_threshold=self.settings.eval_pass_threshold
        )
        revision_wf = RevisionWorkflow(
            llm_client=llm,
            validator=self.validator,
            evaluator=evaluator,
            prompts_dir=self.settings.prompts_dir,
            max_revisions=self.settings.max_revisions,
        )

        job.status = JobStatus.RUNNING
        job.started_at = job.started_at or _now_iso()
        job.error = ""
        self.repo.save_job(job)

        slot_map = {s.item_id: s for s in campaign.calendar_items}
        job_items = self.repo.list_job_items(job_id)

        done_count = sum(1 for ji in job_items if ji.status == JobItemStatus.DONE)
        failed_count = 0
        total_tokens = job.tokens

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

                outcome = revision_wf.run(raw_item, brand)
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

                ji.status = JobItemStatus.DONE
                ji.content_id = item.content_id
                ji.tokens = item.token_usage
                ji.latency_ms = item.generation_latency_ms
                ji.finished_at = _now_iso()
                self.repo.save_job_item(ji)

                done_count += 1
                total_tokens += item.token_usage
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
            job.cost_usd = round(total_tokens * _EST_COST_PER_TOKEN_USD, 6)
            self.repo.save_job(job)

        job.done = done_count
        job.failed = failed_count
        job.tokens = total_tokens
        job.cost_usd = round(total_tokens * _EST_COST_PER_TOKEN_USD, 6)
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
        """Approve a content item bound to its current content hash."""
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

        item.post = fresh.post
        item.reel_storyboard = fresh.reel_storyboard
        item.revision_count += 1
        item.generation_latency_ms = fresh.generation_latency_ms
        item.token_usage += fresh.token_usage
        item.llm_mode = fresh.llm_mode
        item.content_hash = compute_content_hash(item)
        item.updated_at = datetime.now(timezone.utc)

        val = self.validator.validate(item, brand)
        item.status = ContentStatus.PENDING_APPROVAL if val.is_valid else ContentStatus.VALIDATION_FAILED
        item.status_reason = "; ".join(val.errors) if val.errors else "Regenerated; approval reset."

        self.repo.save_content_item(item)
        self.repo.log_audit(
            actor=actor,
            event="content_regenerated",
            entity_type="content",
            entity_id=content_id,
            detail={"instruction": instruction[:200], "new_hash": item.content_hash[:12]},
        )
        return item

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

    def ingest_metrics(self, campaign_id: str, actor: str = "system") -> list[EngagementMetrics]:
        """Generate and persist seeded synthetic engagement metrics for a campaign."""
        items = self.repo.list_content_for_campaign(campaign_id)
        metrics = self.synthetic_generator.generate_for_items(items)
        for m in metrics:
            self.repo.save_engagement_metrics(m)
        self.repo.log_audit(
            actor=actor,
            event="metrics_ingested",
            entity_type="campaign",
            entity_id=campaign_id,
            detail={"count": len(metrics), "source": "synthetic"},
        )
        return metrics

    def run_analysis(self, campaign_id: str) -> AnalyticsSummary:
        """Compute analytics summary for a campaign's persisted metrics."""
        metrics = self.repo.list_metrics_for_campaign(campaign_id)
        return self.analytics_engine.analyze(metrics)

    def get_recommendations(self, campaign_id: str) -> OptimizationRecommendation:
        """Compute and persist optimization recommendations from campaign metrics."""
        summary = self.run_analysis(campaign_id)
        rec = self.optimizer.recommend(campaign_id, summary)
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
    ) -> tuple[Campaign, JobRecord]:
        """Create a follow-up campaign preloaded with recommendations from a prior campaign."""
        rec = self.repo.get_latest_optimization(previous_campaign_id)
        if rec is None:
            rec = self.get_recommendations(previous_campaign_id)
        campaign_name = name or f"Follow-up from {previous_campaign_id}"
        return self.create_campaign_job(
            name=campaign_name,
            objective="Apply optimization insights from previous campaign",
            target_audience="All Segments",
            duration_days=duration_days,
            optimization_insights=rec.action_items,
            mode=mode,
            actor=actor,
            run_async=run_async,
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
