"""Unit tests for LLM client, campaign planner, and bilingual content generator."""

from __future__ import annotations

import pytest

from app.brand.loader import load_brand_identity
from app.core.config import load_settings
from app.core.llm_client import (
    GeminiLLMClient,
    LLMClientError,
    OfflineDemoLLMClient,
    create_llm_client,
    extract_json_payload,
)
from app.generator.generator import ContentGenerator
from app.planner.planner import CampaignPlanner
from app.schemas.campaign import ContentFormat


def test_llm_client_factory_and_error_handling() -> None:
    """Verify offline fallback, missing API key error, and malformed JSON handling."""
    client = create_llm_client(api_key="")
    assert isinstance(client, OfflineDemoLLMClient)
    assert client.mode == "offline_demo"

    with pytest.raises(LLMClientError):
        GeminiLLMClient(api_key="   ")

    with pytest.raises(LLMClientError):
        extract_json_payload("not valid json {")

    parsed = extract_json_payload("```json\n{\"ok\": true}\n```")
    assert parsed == {"ok": True}


def test_planner_generates_valid_seven_day_calendar() -> None:
    """Verify planner creates 7 valid items and adapts to optimization insights."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    planner = CampaignPlanner(OfflineDemoLLMClient(), settings.prompts_dir)

    baseline = planner.create_campaign(
        brand=brand,
        name="Baseline Autumn Campaign",
        objective="Grow saves and brand awareness",
        target_audience="All Segments",
        duration_days=7,
    )
    assert len(baseline.calendar_items) == 7
    assert all(item.pillar in brand.pillar_names for item in baseline.calendar_items)
    assert any(item.content_format == ContentFormat.REEL for item in baseline.calendar_items)

    # The optimizer's structured mix is honoured exactly by the slot planner
    optimized = planner.create_campaign(
        brand=brand,
        name="Optimized Campaign",
        objective="Increase save rate",
        target_audience="All Segments",
        duration_days=10,
        optimization_insights=["Lean into reels"],
        pillar_mix={brand.pillar_names[0]: 50, brand.pillar_names[1]: 30, brand.pillar_names[2]: 10, brand.pillar_names[3]: 10},
        format_mix={"reel": 60, "carousel": 20, "feed_post": 20},
        posting_time_by_format={"reel": "19:30 EET"},
    )
    formats = [i.content_format for i in optimized.calendar_items]
    assert formats.count(ContentFormat.REEL) == 6
    assert [i.pillar for i in optimized.calendar_items].count(brand.pillar_names[0]) == 5
    assert all(i.suggested_posting_time == "19:30 EET" for i in optimized.calendar_items if i.content_format == ContentFormat.REEL)
    # Same format never runs on consecutive days when avoidable
    assert all(a != b or a == ContentFormat.REEL for a, b in zip(formats, formats[1:]))


def test_generator_creates_bilingual_post_and_reel() -> None:
    """Verify generator produces bilingual Feed Post and complete Reel storyboard."""
    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    planner = CampaignPlanner(OfflineDemoLLMClient(), settings.prompts_dir)
    generator = ContentGenerator(OfflineDemoLLMClient(), settings.prompts_dir)

    campaign = planner.create_campaign(
        brand=brand,
        name="Test Campaign",
        objective="Test bilingual generation",
        target_audience="All Segments",
    )

    reel_slot = next(i for i in campaign.calendar_items if i.content_format == ContentFormat.REEL)
    post_slot = next(i for i in campaign.calendar_items if i.content_format == ContentFormat.FEED_POST)

    reel_item = generator.generate(brand, campaign.campaign_id, reel_slot)
    assert reel_item.post.arabic_caption
    assert reel_item.post.english_caption
    assert reel_item.reel_storyboard is not None
    assert len(reel_item.reel_storyboard.scenes) >= 3
    assert [s.scene_number for s in reel_item.reel_storyboard.scenes] == [1, 2, 3, 4]

    post_item = generator.generate(brand, campaign.campaign_id, post_slot)
    assert post_item.reel_storyboard is None
    assert all(tag.startswith("#") for tag in post_item.post.hashtags)
