"""Synchronous facade over MarketingService for scripts, benchmarks and end-to-end tests.

There is exactly one pipeline implementation (``MarketingService``); this class only runs it
synchronously and returns the per-item quality outcomes, so benchmark numbers always describe
the same code path the web app uses.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.core.llm_client import BaseLLMClient
from app.generator.revision import QualityPipelineOutcome
from app.publishing.base import PublisherAdapter
from app.schemas.campaign import Campaign
from app.schemas.operations import (
    AnalyticsSummary,
    ApprovalDecision,
    ApprovalStatus,
    OptimizationRecommendation,
    PublishingResult,
)
from app.services.marketing_service import MarketingService


@dataclass
class CampaignRunResult:
    """Artifacts produced by running the planning, generation, and quality pipeline."""

    campaign: Campaign
    outcomes: list[QualityPipelineOutcome]
    planner_tokens: int = 0
    failed_slots: int = 0


class MarketingOrchestrator:
    """Explicit, traceable driver for the Insta Bay marketing lifecycle."""

    def __init__(
        self,
        settings: Settings,
        llm_client: BaseLLMClient | None = None,
        publisher: PublisherAdapter | None = None,
        random_state: int = 42,
    ) -> None:
        self.settings = settings
        self.service = MarketingService(settings, llm_client=llm_client, publisher=publisher, random_state=random_state)
        self.repo = self.service.repo
        self.brand = self.service.get_brand()
        self.llm_client = self.service._get_llm_client()
        self.approval_manager = self.service.approval_manager
        self.analytics_engine = self.service.analytics_engine
        self.optimizer = self.service.optimizer
        self.validator = self.service.validator

    def run_campaign_pipeline(
        self,
        name: str,
        objective: str,
        target_audience: str = "All Segments",
        duration_days: int = 7,
        optimization_insights: list[str] | None = None,
        pillar_mix: dict[str, float] | None = None,
        format_mix: dict[str, float] | None = None,
        posting_time_by_format: dict[str, str] | None = None,
        source_campaign_id: str | None = None,
        start_date: str | None = None,
    ) -> CampaignRunResult:
        """Plan a campaign, generate all bilingual assets, validate/evaluate, and persist (synchronously)."""
        campaign, job = self.service.create_campaign_job(
            name=name,
            objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            optimization_insights=optimization_insights,
            run_async=False,
            actor="orchestrator",
            pillar_mix=pillar_mix,
            format_mix=format_mix,
            posting_time_by_format=posting_time_by_format,
            source_campaign_id=source_campaign_id,
            start_date=start_date,
        )
        outcomes = self.service.job_outcomes.get(job.job_id, [])
        final_job = self.repo.get_job(job.job_id) or job
        saved = self.repo.get_campaign(campaign.campaign_id) or campaign
        return CampaignRunResult(
            campaign=saved,
            outcomes=outcomes,
            planner_tokens=job.tokens,
            failed_slots=final_job.failed,
        )

    def approve_content(
        self,
        content_id: str,
        status: ApprovalStatus,
        reviewer: str = "human_reviewer",
        feedback: str = "",
    ) -> ApprovalDecision:
        """Record a human approval decision for a content item."""
        if status == ApprovalStatus.APPROVED:
            return self.service.approve(content_id, reviewer=reviewer, feedback=feedback)
        return self.approval_manager.record_decision(content_id, status, reviewer=reviewer, feedback=feedback)

    def publish_content(self, content_id: str) -> PublishingResult:
        """Publish an approved content item through the configured PublisherAdapter."""
        return self.service.publish_item(content_id, actor="orchestrator")

    def simulate_and_analyze_campaign(self, campaign_id: str) -> tuple[AnalyticsSummary, OptimizationRecommendation]:
        """Ingest metrics for published items, analyze, and produce the next-campaign recommendation."""
        self.service.ingest_metrics(campaign_id, actor="orchestrator")
        summary = self.service.run_analysis(campaign_id)
        recommendation = self.service.get_recommendations(campaign_id)
        return summary, recommendation
