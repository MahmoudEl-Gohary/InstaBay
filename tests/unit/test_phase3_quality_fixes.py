"""Tests for Phase 3 correctness and content quality fixes."""

from __future__ import annotations

from app.brand.loader import load_brand_identity
from app.brand.strategist import BrandStrategist
from app.core.config import load_settings
from app.core.llm_client import OfflineDemoLLMClient
from app.evaluator.llm_evaluator import LLMContentEvaluator
from app.evaluator.validator import ContentValidator
from app.generator.generator import ContentGenerator
from app.planner.planner import CampaignPlanner
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem, GeneratedPost, ReelScene, ReelStoryboard


def test_offline_demo_varies_content_and_never_fakes_scores() -> None:
    """Verify offline demo produces varied captions and returns None for evaluation."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    offline = OfflineDemoLLMClient()
    planner = CampaignPlanner(offline, settings.prompts_dir)
    generator = ContentGenerator(offline, settings.prompts_dir)
    evaluator = LLMContentEvaluator(offline, settings.prompts_dir)
    validator = ContentValidator()

    campaign = planner.create_campaign(brand, "Variety Test", "Test variety", "All Segments", duration_days=7)
    items = [generator.generate(brand, campaign.campaign_id, slot) for slot in campaign.calendar_items]

    # Varied Arabic and English captions -> zero campaign duplicates
    duplicates = validator.find_campaign_duplicates(items)
    assert duplicates == {}

    # Offline evaluator must never fake numeric scores
    assert evaluator.evaluate(items[0], brand) is None


def test_validator_arabic_avoid_reel_duration_length_and_duplicates() -> None:
    """Verify new deterministic validator rules."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    validator = ContentValidator()

    # Arabic avoid-list phrase
    ar_bad = ContentItem(
        campaign_id="cmp_01",
        calendar_item_id="cal_01",
        day_number=1,
        pillar="Red Sea & Reef Discovery",
        content_format=ContentFormat.FEED_POST,
        post=GeneratedPost(
            arabic_caption="أرخص إقامة في الغردقة على البحر الأحمر.",
            english_caption="A calm Red Sea morning in Hurghada.",
            hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
            cta="Save for later.",
            visual_brief="Morning light over clear water.",
            content_objective="Awareness",
            target_audience="Egyptian Domestic Travelers",
        ),
    )
    res_ar = validator.validate(ar_bad, brand)
    assert res_ar.is_valid is False
    assert any("Arabic" in e for e in res_ar.errors)

    # Reel duration mismatch (>1s)
    reel_mismatch = ContentItem(
        campaign_id="cmp_01",
        calendar_item_id="cal_02",
        day_number=2,
        pillar="Red Sea & Reef Discovery",
        content_format=ContentFormat.REEL,
        post=GeneratedPost(
            arabic_caption="صباح هادئ في الغردقة على البحر الأحمر.",
            english_caption="Calm morning in Hurghada by the Red Sea.",
            hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
            cta="Save this guide.",
            visual_brief="Morning reef shot.",
            content_objective="Saves",
            target_audience="European Tourists",
        ),
        reel_storyboard=ReelStoryboard(
            hook="Ten steps to the reef.",
            suggested_duration_seconds=30,
            audio_mood="Acoustic",
            cta="Save now.",
            scenes=[
                ReelScene(
                    scene_number=i,
                    duration_seconds=4,
                    visual_description="Turquoise shot",
                    arabic_voiceover="لقطة هادئة",
                    english_voiceover="Calm shot",
                    text_overlay="Insta Bay",
                    editing_notes="Cut",
                )
                for i in range(1, 4)
            ],
        ),
    )
    res_reel = validator.validate(reel_mismatch, brand)
    assert res_reel.is_valid is False
    assert any("duration mismatch" in e.lower() for e in res_reel.errors)

    # Duplicate detection
    dup_a = ar_bad.model_copy(deep=True)
    dup_a.content_id = "cnt_a"
    dup_b = ar_bad.model_copy(deep=True)
    dup_b.content_id = "cnt_b"
    dups = validator.find_campaign_duplicates([dup_a, dup_b])
    assert "cnt_b" in dups


def test_audience_arabic_register_and_brand_strategist() -> None:
    """Verify distinct audience arabic_register and BrandStrategist offline fallback."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    registers = {s.name: s.arabic_register for s in brand.audience_segments}
    assert "Egyptian" in registers["Egyptian Domestic Travelers"]
    assert "Gulf" in registers["GCC Visitors"]

    strategist = BrandStrategist(OfflineDemoLLMClient())
    draft, is_live = strategist.generate_from_brief("Insta Bay Red Sea resort")
    assert is_live is False
    assert draft.brand_name == "Insta Bay"
