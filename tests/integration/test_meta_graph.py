"""Integration tests for MetaGraphPublisher and MetaInsightsClient using httpx.MockTransport."""

from __future__ import annotations

from pathlib import Path

import httpx

from app.analytics.meta_insights import MetaInsightsClient
from app.approval.manager import ApprovalManager
from app.core.hashing import compute_content_hash
from app.publishing.meta_graph import MetaGraphPublisher
from app.schemas.campaign import Campaign, ContentFormat
from app.schemas.content import ContentItem, ContentStatus, GeneratedPost, ReelScene, ReelStoryboard
from app.schemas.media import MediaAsset, MediaKind
from app.schemas.operations import ApprovalStatus, DataSourceType, PublishingStatus
from app.storage.repository import MarketingRepository


def _seed_reel(repo: MarketingRepository) -> ContentItem:
    camp = Campaign(name="Meta Test", objective="Test Graph API", target_audience="All Segments")
    repo.save_campaign(camp)
    item = ContentItem(
        campaign_id=camp.campaign_id,
        calendar_item_id="cal_meta_1",
        day_number=1,
        pillar="Red Sea & Reef Discovery",
        content_format=ContentFormat.REEL,
        status=ContentStatus.PENDING_APPROVAL,
        post=GeneratedPost(
            arabic_caption="عشر خطوات إلى الشعاب المرجانية في الغردقة.",
            english_caption="Ten steps to the Hurghada house reef.",
            hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
            cta="Save this guide.",
            visual_brief="Morning reef shot.",
            content_objective="Saves",
            target_audience="European Tourists",
        ),
        reel_storyboard=ReelStoryboard(
            hook="Ten steps to the reef.",
            suggested_duration_seconds=12,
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
    item.content_hash = compute_content_hash(item)
    repo.save_content_item(item)
    return item


def test_meta_graph_publisher_blocks_unapproved_and_runs_3_step_reel_flow(tmp_path: Path) -> None:
    """Verify MetaGraphPublisher checks approval, quota, polls container status, and publishes."""
    repo = MarketingRepository(tmp_path / "meta.db")
    item = _seed_reel(repo)

    # Disabled when credentials missing
    disabled_pub = MetaGraphPublisher(repo, access_token="", ig_user_id="")
    assert disabled_pub.publish(item.content_id).status == PublishingStatus.BLOCKED

    poll_calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "content_publishing_limit" in url:
            return httpx.Response(200, json={"data": [{"quota_usage": 2, "config": {"quota_total": 50}}]})
        if url.endswith("/17841400000000001/media"):
            return httpx.Response(200, json={"id": "container_123"})
        if "container_123" in url:
            poll_calls["count"] += 1
            status = "IN_PROGRESS" if poll_calls["count"] == 1 else "FINISHED"
            return httpx.Response(200, json={"status_code": status})
        if url.endswith("/17841400000000001/media_publish"):
            return httpx.Response(200, json={"id": "17900000000000999"})
        return httpx.Response(404, json={"error": "unknown"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    pub = MetaGraphPublisher(
        repo,
        access_token="secret_test_token",
        ig_user_id="17841400000000001",
        http_client=http,
        poll_interval_seconds=0.0,
    )

    # Unapproved -> blocked
    assert pub.publish(item.content_id).status == PublishingStatus.BLOCKED

    # Approved but no media chosen -> blocked before any Graph API call
    ApprovalManager(repo).record_decision(item.content_id, ApprovalStatus.APPROVED)
    no_media = pub.publish(item.content_id)
    assert no_media.status == PublishingStatus.BLOCKED and "media" in (no_media.error_message or "").lower()
    assert poll_calls["count"] == 0

    # Choose the video from the pool -> 3-step Reel flow succeeds with that URL
    video = MediaAsset(kind=MediaKind.VIDEO, url="https://cdn.example.com/reel.mp4")
    repo.save_media_asset(video)
    repo.set_content_media(item.content_id, [video.asset_id])
    res = pub.publish(item.content_id)
    assert res.status == PublishingStatus.PUBLISHED
    assert res.is_mock is False
    assert res.media_id == "17900000000000999"
    assert poll_calls["count"] == 2


def test_meta_insights_client_parses_views_and_derived_watch_through() -> None:
    """Verify MetaInsightsClient reads views and derives watch_through_rate from avg watch time."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {"name": "views", "values": [{"value": 5200}]},
                    {"name": "reach", "values": [{"value": 4100}]},
                    {"name": "saved", "values": [{"value": 180}]},
                    {"name": "shares", "values": [{"value": 95}]},
                    {"name": "likes", "values": [{"value": 310}]},
                    {"name": "comments", "values": [{"value": 24}]},
                    {"name": "ig_reels_avg_watch_time", "values": [{"value": 7200}]},
                ]
            },
        )

    client = MetaInsightsClient(
        access_token="secret_test_token",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    metrics = client.fetch_media_metrics(
        media_id="17900000000000999",
        content_id="cnt_01",
        campaign_id="cmp_01",
        pillar="Red Sea & Reef Discovery",
        content_format=ContentFormat.REEL,
        target_audience="European Tourists",
        declared_duration_seconds=12,
    )
    assert metrics.data_source == DataSourceType.REAL
    assert metrics.views == 5200
    assert metrics.reach == 4100
    assert metrics.saves == 180
    assert metrics.watch_through_rate == 0.6
