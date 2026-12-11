"""Unit tests for deterministic validation, LLM evaluation, and bounded revision."""

from __future__ import annotations

from app.brand.loader import load_brand_identity
from app.core.config import load_settings
from app.core.llm_client import LLMResponse, OfflineDemoLLMClient
from app.evaluator.llm_evaluator import LLMContentEvaluator
from app.evaluator.validator import ContentValidator
from app.generator.revision import RevisionWorkflow
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem, ContentStatus, GeneratedPost, ReelScene, ReelStoryboard
from app.schemas.evaluation import EvaluationRecommendation


def _make_valid_post_item() -> ContentItem:
    return ContentItem(
        campaign_id="cmp_test01",
        calendar_item_id="cal_test01",
        day_number=1,
        pillar="Red Sea & Reef Discovery",
        content_format=ContentFormat.FEED_POST,
        post=GeneratedPost(
            arabic_caption="صباح هادئ على شاطئ البحر الأحمر في الغردقة.",
            english_caption="A calm morning by the turquoise Red Sea in Hurghada.",
            hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
            cta="Save this post for your next Red Sea trip.",
            visual_brief="Morning sunlight over clear turquoise water.",
            content_objective="Drive saves",
            target_audience="Egyptian Domestic Travelers",
        ),
    )


def test_validator_catches_all_invalid_cases() -> None:
    """Verify deterministic validator catches missing Arabic, English, hashtags, prohibited claims, and incomplete Reels."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    validator = ContentValidator()

    valid_item = _make_valid_post_item()
    assert validator.validate(valid_item, brand).is_valid is True

    # Missing Arabic script
    no_ar = _make_valid_post_item()
    no_ar.post.arabic_caption = "English text only here."
    res_ar = validator.validate(no_ar, brand)
    assert res_ar.is_valid is False
    assert any("Arabic" in e for e in res_ar.errors)

    # Prohibited claim
    claim = _make_valid_post_item()
    claim.post.english_caption = "Get 50% off today at the #1 resort in the world!"
    res_claim = validator.validate(claim, brand)
    assert res_claim.is_valid is False
    assert len(res_claim.errors) >= 1

    # Invalid hashtag
    bad_tag = _make_valid_post_item()
    bad_tag.post.hashtags = ["NoHashTag", "#good"]
    res_tag = validator.validate(bad_tag, brand)
    assert res_tag.is_valid is False

    # Incomplete Reel (missing storyboard)
    bad_reel = _make_valid_post_item()
    bad_reel.content_format = ContentFormat.REEL
    bad_reel.reel_storyboard = None
    assert validator.validate(bad_reel, brand).is_valid is False

    # Reel with non-sequential scene numbers
    bad_reel.reel_storyboard = ReelStoryboard(
        hook="Step into the Red Sea.",
        suggested_duration_seconds=15,
        audio_mood="Acoustic",
        cta="Save now.",
        scenes=[
            ReelScene(
                scene_number=1,
                duration_seconds=5,
                visual_description="Shot 1",
                arabic_voiceover="لقطة أولى",
                english_voiceover="First shot",
                text_overlay="1",
                editing_notes="Cut",
            ),
            ReelScene(
                scene_number=3,
                duration_seconds=5,
                visual_description="Shot 2",
                arabic_voiceover="لقطة ثانية",
                english_voiceover="Second shot",
                text_overlay="2",
                editing_notes="Cut",
            ),
            ReelScene(
                scene_number=4,
                duration_seconds=5,
                visual_description="Shot 3",
                arabic_voiceover="لقطة ثالثة",
                english_voiceover="Third shot",
                text_overlay="3",
                editing_notes="Cut",
            ),
        ],
    )
    assert validator.validate(bad_reel, brand).is_valid is False


def test_bounded_revision_workflow_caps_attempts_and_escalates() -> None:
    """Verify passing content is not revised, and failing content caps at max_revisions=1."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    validator = ContentValidator()
    offline = OfflineDemoLLMClient()
    evaluator = LLMContentEvaluator(offline, settings.prompts_dir, pass_threshold=3.5)
    workflow = RevisionWorkflow(offline, validator, evaluator, settings.prompts_dir, max_revisions=1)

    # Passing item should not be revised
    good = _make_valid_post_item()
    outcome_good = workflow.run(good, brand)
    assert outcome_good.item.revision_count == 0
    assert outcome_good.item.status == ContentStatus.PENDING_APPROVAL
    assert outcome_good.escalated_to_human is False

    # Failing item that gets fixed in 1 revision
    bad = _make_valid_post_item()
    bad.post.arabic_caption = "Not Arabic"
    outcome_fixed = workflow.run(bad, brand)
    assert outcome_fixed.item.revision_count == 1
    assert outcome_fixed.validation.is_valid is True
    assert outcome_fixed.item.status == ContentStatus.PENDING_APPROVAL

    # Always-failing evaluator forces escalation after max_revisions=1
    class AlwaysReviseClient(OfflineDemoLLMClient):
        def generate_json(self, prompt: str, task_type: str = "generic") -> LLMResponse:
            if task_type == "evaluator":
                return LLMResponse(
                    raw_text="{}",
                    parsed_json={
                        "scores": {
                            "brand_consistency": 2.0,
                            "arabic_fluency": 2.0,
                            "english_quality": 2.0,
                            "audience_relevance": 2.0,
                            "creativity": 2.0,
                            "cta_relevance": 2.0,
                        },
                        "detected_problems": ["Too generic"],
                        "suggested_improvements": ["Add sensory Red Sea detail"],
                        "recommendation": "revise",
                    },
                    latency_ms=1.0,
                    token_usage=0,
                    mode="offline_demo",
                )
            return super().generate_json(prompt, task_type)

    strict_client = AlwaysReviseClient()
    strict_eval = LLMContentEvaluator(strict_client, settings.prompts_dir, pass_threshold=3.5)
    strict_wf = RevisionWorkflow(strict_client, validator, strict_eval, settings.prompts_dir, max_revisions=1)
    outcome_escalated = strict_wf.run(_make_valid_post_item(), brand)
    assert outcome_escalated.item.revision_count == 1
    assert outcome_escalated.escalated_to_human is True
    assert outcome_escalated.evaluation is not None
    assert outcome_escalated.evaluation.recommendation == EvaluationRecommendation.REVISE
