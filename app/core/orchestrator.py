"""Plain-Python orchestrator coordinating the end-to-end Insta Bay workflow."""

from __future__ import annotations

from dataclasses import dataclass

from app.analytics.engine import AnalyticsEngine
from app.analytics.synthetic import SyntheticEngagementGenerator
from app.approval.manager import ApprovalManager
from app.brand.loader import load_brand_identity
from app.core.config import Settings
from app.core.llm_client import BaseLLMClient, create_llm_client
from app.evaluator.llm_evaluator import LLMContentEvaluator
from app.evaluator.validator import ContentValidator
from app.generator.generator import ContentGenerator
from app.generator.revision import QualityPipelineOutcome, RevisionWorkflow
from app.optimizer.engine import OptimizationEngine
from app.planner.planner import CampaignPlanner
from app.publishing.base import PublisherAdapter
from app.publishing.mock_instagram import MockInstagramPublisher
from app.schemas.brand import BrandIdentity
from app.schemas.campaign import Campaign, CampaignStatus
from app.schemas.content import ContentItem
from app.schemas.operations import (
    AnalyticsSummary,
    ApprovalDecision,
    ApprovalStatus,
    OptimizationRecommendation,
    PublishingResult,
)
from app.storage.repository import MarketingRepository


@dataclass
class CampaignRunResult:
    """Artifacts produced by running the planning, generation, and quality pipeline."""

    campaign: Campaign
    outcomes: list[QualityPipelineOutcome]


class MarketingOrchestrator:
    """Explicit, traceable orchestrator for the Insta Bay marketing lifecycle."""

    def __init__(
        self,
        settings: Settings,
        llm_client: BaseLLMClient | None = None,
        publisher: PublisherAdapter | None = None,
        random_state: int = 42,
    ) -> None:
        """Initialize all domain components with explicit dependency injection."""
        self.settings = settings
        self.brand: BrandIdentity = load_brand_identity(settings.brand_path)
        self.repo = MarketingRepository(settings.database_path)
        self.llm_client = llm_client or create_llm_client(
            api_key=settings.gemini_api_key,
            model_name=settings.gemini_model,
        )
        self.planner = CampaignPlanner(self.llm_client, settings.prompts_dir)
        self.generator = ContentGenerator(self.llm_client, settings.prompts_dir)
        self.validator = ContentValidator()
        self.evaluator = LLMContentEvaluator(
            self.llm_client,
            settings.prompts_dir,
            pass_threshold=settings.eval_pass_threshold,
        )
        self.revision_workflow = RevisionWorkflow(
            llm_client=self.llm_client,
            validator=self.validator,
            evaluator=self.evaluator,
            prompts_dir=settings.prompts_dir,
            max_revisions=settings.max_revisions,
        )
        self.approval_manager = ApprovalManager(self.repo)
        self.publisher: PublisherAdapter = publisher or MockInstagramPublisher(self.repo)
        self.synthetic_generator = SyntheticEngagementGenerator(random_state=random_state)
        self.analytics_engine = AnalyticsEngine()
        self.optimizer = OptimizationEngine()

    def run_campaign_pipeline(
        self,
        name: str,
        objective: str,
        target_audience: str = "All Segments",
        duration_days: int = 7,
        optimization_insights: list[str] | None = None,
    ) -> CampaignRunResult:
        """Plan a campaign, generate all bilingual assets, validate/evaluate, and persist."""
        campaign = self.planner.create_campaign(
            brand=self.brand,
            name=name,
            objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            optimization_insights=optimization_insights,
        )
        campaign.status = CampaignStatus.ACTIVE
        self.repo.save_campaign(campaign)

        outcomes: list[QualityPipelineOutcome] = []
        for slot in campaign.calendar_items:
            raw_item = self.generator.generate(self.brand, campaign.campaign_id, slot)
            outcome = self.revision_workflow.run(raw_item, self.brand)
            self.repo.save_content_item(outcome.item)
            if outcome.evaluation is not None:
                self.repo.save_evaluation(outcome.evaluation)
            outcomes.append(outcome)

        return CampaignRunResult(campaign=campaign, outcomes=outcomes)

    def approve_content(
        self,
        content_id: str,
        status: ApprovalStatus,
        reviewer: str = "human_reviewer",
        feedback: str = "",
    ) -> ApprovalDecision:
        """Record a human approval decision for a content item."""
        return self.approval_manager.record_decision(
            content_id=content_id,
            status=status,
            reviewer=reviewer,
            feedback=feedback,
        )

    def publish_content(self, content_id: str) -> PublishingResult:
        """Publish an approved content item through the configured PublisherAdapter."""
        return self.publisher.publish(content_id)

    def simulate_and_analyze_campaign(self, campaign_id: str) -> tuple[AnalyticsSummary, OptimizationRecommendation]:
        """Generate synthetic engagement metrics for a campaign, analyze, and optimize."""
        items: list[ContentItem] = self.repo.list_content_for_campaign(campaign_id)
        metrics = self.synthetic_generator.generate_for_items(items)
        for m in metrics:
            self.repo.save_engagement_metrics(m)

        summary = self.analytics_engine.analyze(metrics)
        recommendation = self.optimizer.recommend(campaign_id, summary)
        self.repo.save_optimization_recommendation(recommendation)
        return summary, recommendation
