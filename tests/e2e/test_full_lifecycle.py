"""End-to-end tests covering the complete Insta Bay campaign lifecycle and failure modes."""

from __future__ import annotations

from pathlib import Path

from app.core.config import Settings, load_settings
from app.core.orchestrator import MarketingOrchestrator
from app.media.stand_in import attach_stand_in_media
from app.publishing.mock_instagram import MockInstagramPublisher
from app.schemas.content import ContentStatus
from app.schemas.operations import ApprovalStatus, PublishingStatus


def _isolated_settings(tmp_path: Path) -> Settings:
    base = load_settings()
    return Settings(
        gemini_api_key="",
        gemini_model=base.gemini_model,
        database_path=tmp_path / "e2e.db",
        brand_path=base.brand_path,
        prompts_dir=base.prompts_dir,
        eval_pass_threshold=base.eval_pass_threshold,
        max_revisions=1,
    )


def test_complete_end_to_end_feedback_loop(tmp_path: Path) -> None:
    """Verify full lifecycle: Brand -> Plan -> Generate -> Validate -> Evaluate -> Approve -> Publish -> Analyze -> Optimize -> Next Campaign."""
    settings = _isolated_settings(tmp_path)
    orch = MarketingOrchestrator(settings=settings, random_state=42)

    # Campaign 1 (Baseline)
    run1 = orch.run_campaign_pipeline(
        name="E2E Baseline Campaign",
        objective="Establish Red Sea presence",
        target_audience="All Segments",
        duration_days=7,
    )
    assert len(run1.outcomes) == 7
    first_item = run1.outcomes[0].item
    second_item = run1.outcomes[1].item

    # Unapproved publish attempt must be blocked
    blocked = orch.publish_content(first_item.content_id)
    assert blocked.status == PublishingStatus.BLOCKED

    # Reject second item and verify it remains blocked
    orch.approve_content(second_item.content_id, ApprovalStatus.REJECTED, feedback="Off-angle")
    rejected_pub = orch.publish_content(second_item.content_id)
    assert rejected_pub.status == PublishingStatus.BLOCKED

    # Approved but no media chosen yet -> blocked by the media gate
    orch.approve_content(first_item.content_id, ApprovalStatus.APPROVED, feedback="Ready")
    no_media = orch.publish_content(first_item.content_id)
    assert no_media.status == PublishingStatus.BLOCKED
    assert "media" in (no_media.error_message or "").lower()

    # Media chosen -> mock-publish succeeds
    attach_stand_in_media(orch.repo, first_item)
    published = orch.publish_content(first_item.content_id)
    assert published.status == PublishingStatus.PUBLISHED
    assert orch.repo.get_content_item(first_item.content_id).status == ContentStatus.PUBLISHED  # type: ignore[union-attr]

    # Only published items are measured: publish the rest of the approved batch
    for outcome in run1.outcomes[2:]:
        orch.approve_content(outcome.item.content_id, ApprovalStatus.APPROVED)
        attach_stand_in_media(orch.repo, outcome.item)
        assert orch.publish_content(outcome.item.content_id).status == PublishingStatus.PUBLISHED

    summary1, rec1 = orch.simulate_and_analyze_campaign(run1.campaign.campaign_id)
    assert summary1.total_items == 6  # the rejected item is never measured
    assert rec1.top_performing_pillar is not None
    assert len(rec1.action_items) >= 3
    assert sum(rec1.recommended_pillar_mix.values()) == 100
    assert sum(rec1.recommended_format_mix.values()) == 100

    # Re-ingesting is idempotent (stable metric ids per item)
    orch.simulate_and_analyze_campaign(run1.campaign.campaign_id)
    assert len(orch.repo.list_metrics_for_campaign(run1.campaign.campaign_id)) == 6

    # Campaign 2 consumes the structured recommendation
    run2 = orch.run_campaign_pipeline(
        name="E2E Optimized Campaign",
        objective="Increase save rate using prior campaign insights",
        target_audience="All Segments",
        duration_days=7,
        optimization_insights=rec1.action_items,
        pillar_mix=rec1.recommended_pillar_mix,
        format_mix=rec1.recommended_format_mix,
        posting_time_by_format=rec1.recommended_posting_times,
        source_campaign_id=run1.campaign.campaign_id,
    )
    assert run2.campaign.optimization_context == rec1.action_items
    assert run2.campaign.source_campaign_id == run1.campaign.campaign_id
    assert len(run2.outcomes) == 7


def test_e2e_publishing_failure_and_insufficient_analytics(tmp_path: Path) -> None:
    """Verify publishing failure handling and safe optimization with zero analytics."""
    settings = _isolated_settings(tmp_path)
    orch = MarketingOrchestrator(settings=settings, random_state=42)
    run = orch.run_campaign_pipeline(
        name="Failure Mode Campaign",
        objective="Test failure paths",
        duration_days=3,
    )
    item = run.outcomes[0].item
    orch.approve_content(item.content_id, ApprovalStatus.APPROVED)
    attach_stand_in_media(orch.repo, item)

    failing_pub = MockInstagramPublisher(orch.repo, simulate_failure=True)
    fail_res = failing_pub.publish(item.content_id)
    assert fail_res.status == PublishingStatus.FAILED

    # Empty analytics optimization
    empty_summary = orch.analytics_engine.analyze([])
    empty_rec = orch.optimizer.recommend("cmp_none", empty_summary)
    assert empty_rec.top_performing_pillar is None
    assert "Not enough" in empty_rec.action_items[0]
