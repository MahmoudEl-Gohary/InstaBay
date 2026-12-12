"""Integration tests for SQLite persistence, human approval, and mock publisher."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.approval.manager import ApprovalManager
from app.media.stand_in import attach_stand_in_media
from app.publishing.mock_instagram import MockInstagramPublisher
from app.schemas.campaign import Campaign, ContentFormat
from app.schemas.content import ContentItem, ContentStatus, GeneratedPost
from app.schemas.operations import ApprovalStatus, PublishingStatus
from app.storage.repository import MarketingRepository


def _seed_campaign_and_item(repo: MarketingRepository) -> tuple[Campaign, ContentItem]:
    campaign = Campaign(
        name="Storage Test Campaign",
        objective="Test persistence and approval",
        target_audience="All Segments",
    )
    repo.save_campaign(campaign)
    item = ContentItem(
        campaign_id=campaign.campaign_id,
        calendar_item_id="cal_01",
        day_number=1,
        pillar="Red Sea & Reef Discovery",
        content_format=ContentFormat.FEED_POST,
        status=ContentStatus.PENDING_APPROVAL,
        post=GeneratedPost(
            arabic_caption="صباح الخير من البحر الأحمر في الغردقة.",
            english_caption="Good morning from the Red Sea in Hurghada.",
            hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
            cta="Save for later.",
            visual_brief="Clear turquoise water at sunrise.",
            content_objective="Drive saves",
            target_audience="European Tourists",
        ),
    )
    repo.save_content_item(item)
    return campaign, item


def test_sqlite_persistence_and_foreign_keys(tmp_path: Path) -> None:
    """Verify campaign/content round-trip and foreign-key enforcement."""
    repo = MarketingRepository(tmp_path / "test.db")
    campaign, item = _seed_campaign_and_item(repo)

    loaded_campaign = repo.get_campaign(campaign.campaign_id)
    assert loaded_campaign is not None
    assert loaded_campaign.name == campaign.name

    loaded_item = repo.get_content_item(item.content_id)
    assert loaded_item is not None
    assert loaded_item.post.english_caption == item.post.english_caption

    orphan = item.model_copy(deep=True)
    orphan.content_id = "cnt_orphan"
    orphan.campaign_id = "cmp_missing"
    with pytest.raises(sqlite3.IntegrityError):
        repo.save_content_item(orphan)


def test_approval_blocks_unapproved_and_allows_approved_publish(tmp_path: Path) -> None:
    """Verify publisher blocks pending/rejected content, publishes approved once, and handles failures."""
    repo = MarketingRepository(tmp_path / "test.db")
    _, item = _seed_campaign_and_item(repo)
    approval = ApprovalManager(repo)
    publisher = MockInstagramPublisher(repo)
    attach_stand_in_media(repo, item)

    # Pending -> blocked
    res_pending = publisher.publish(item.content_id)
    assert res_pending.status == PublishingStatus.BLOCKED

    # Rejected -> blocked
    approval.record_decision(item.content_id, ApprovalStatus.REJECTED, feedback="Needs warmer Arabic.")
    res_rejected = publisher.publish(item.content_id)
    assert res_rejected.status == PublishingStatus.BLOCKED

    # Approved -> published
    approval.record_decision(item.content_id, ApprovalStatus.APPROVED, feedback="Looks great.")
    assert approval.is_approved(item.content_id) is True

    res_pub = publisher.publish(item.content_id)
    assert res_pub.status == PublishingStatus.PUBLISHED
    assert res_pub.media_id is not None

    # Repeated publish is idempotent (no duplicate media ID)
    res_dup = publisher.publish(item.content_id)
    assert res_dup.publish_id == res_pub.publish_id

    # Simulated failure on another approved item
    _, item2 = _seed_campaign_and_item(repo)
    approval.record_decision(item2.content_id, ApprovalStatus.APPROVED)
    attach_stand_in_media(repo, item2)
    failing_pub = MockInstagramPublisher(repo, simulate_failure=True)
    res_fail = failing_pub.publish(item2.content_id)
    assert res_fail.status == PublishingStatus.FAILED
    assert res_fail.error_message is not None
