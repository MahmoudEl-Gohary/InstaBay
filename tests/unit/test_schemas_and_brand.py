"""Unit tests for Pydantic data contracts and Insta Bay brand identity."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.brand.loader import load_brand_identity
from app.core.config import load_settings
from app.schemas import (
    Campaign,
    ContentCalendarItem,
    ContentFormat,
    ContentStatus,
    EvaluationRecommendation,
    EvaluationScores,
    GeneratedPost,
    ReelScene,
    ReelStoryboard,
)


def test_brand_identity_loads_and_validates() -> None:
    """Verify data/brand/instabay.json satisfies all BrandIdentity rules."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    assert brand.brand_name == "Insta Bay"
    assert len(brand.content_pillars) >= 4
    assert all(p.description and p.objective for p in brand.content_pillars)
    assert brand.language_guidelines.arabic_register != brand.language_guidelines.english_register
    assert len(brand.factual_constraints) >= 2


def test_missing_brand_file_raises(tmp_path: Path) -> None:
    """Verify missing brand file raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_brand_identity(tmp_path / "nonexistent.json")


def test_campaign_and_calendar_validation() -> None:
    """Verify valid campaign and invalid format rejection."""
    item = ContentCalendarItem(
        day_number=1,
        pillar="Red Sea & Reef Discovery",
        content_format=ContentFormat.REEL,
        target_audience="European Tourists",
        marketing_objective="Drive saves with a snorkeling guide",
        content_idea="Morning reef visibility and 3 calm snorkeling spots near shore",
        suggested_cta="Save this reef checklist for your Hurghada trip.",
        suggested_posting_time="19:30 EET",
    )
    campaign = Campaign(
        name="Red Sea Autumn Escape",
        objective="Grow saves and direct booking inquiries",
        target_audience="All Segments",
        calendar_items=[item],
    )
    serialized = campaign.model_dump_json()
    restored = Campaign.model_validate_json(serialized)
    assert restored.campaign_id == campaign.campaign_id
    assert restored.calendar_items[0].content_format == ContentFormat.REEL

    with pytest.raises(ValidationError):
        ContentCalendarItem(
            day_number=1,
            pillar="Reef",
            content_format="invalid_format",  # type: ignore[arg-type]
            target_audience="All",
            marketing_objective="Objective text",
            content_idea="Idea text long enough",
            suggested_cta="Save now",
            suggested_posting_time="12:30",
        )


def test_reel_storyboard_and_evaluation_scores() -> None:
    """Verify nested ReelStoryboard and EvaluationScores constraints."""
    scenes = [
        ReelScene(
            scene_number=idx,
            duration_seconds=4,
            visual_description=f"Scene {idx} turquoise shoreline shot",
            arabic_voiceover="لقطة هادئة للبحر الأحمر",
            english_voiceover="Calm Red Sea morning light",
            text_overlay="Insta Bay",
            editing_notes="Natural cut",
        )
        for idx in range(1, 4)
    ]
    storyboard = ReelStoryboard(
        hook="Wake up ten steps from the Red Sea reef.",
        suggested_duration_seconds=15,
        audio_mood="Ambient acoustic coastal",
        scenes=scenes,
        cta="Save for your next Red Sea morning.",
    )
    assert len(storyboard.scenes) == 3

    scores = EvaluationScores(
        brand_consistency=4.5,
        arabic_fluency=4.0,
        english_quality=4.5,
        audience_relevance=4.0,
        creativity=4.0,
        cta_relevance=4.5,
    )
    assert scores.average_score == 4.25

    with pytest.raises(ValidationError):
        EvaluationScores(
            brand_consistency=6.0,
            arabic_fluency=4.0,
            english_quality=4.0,
            audience_relevance=4.0,
            creativity=4.0,
            cta_relevance=4.0,
        )

    assert ContentStatus.DRAFT.value == "draft"
    assert EvaluationRecommendation.PASS.value == "pass"
    post = GeneratedPost(
        arabic_caption="صباح هادئ على شاطئ البحر الأحمر في الغردقة.",
        english_caption="A calm Red Sea morning along the Hurghada shoreline.",
        hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
        cta="Save this post for your next Red Sea escape.",
        visual_brief="Sunlit shoreline cabana with clear turquoise shallows.",
        content_objective="Inspire weekend stays",
        target_audience="Egyptian Domestic Travelers",
    )
    assert len(post.hashtags) == 3
