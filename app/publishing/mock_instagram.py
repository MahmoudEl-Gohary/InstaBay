"""Dry-run Instagram publisher: same gates and request plan as the live adapter, nothing sent.

It enforces, exactly like ``MetaGraphPublisher``:
* human approval bound to the current content hash,
* a valid per-post media selection from the media pool (kind + count for the format),
* Instagram caption / hashtag hard limits,
* the rolling 24-hour API publishing cap (50 posts per account per Meta's current docs; the live
  adapter reads the real value from ``GET /{ig-user-id}/content_publishing_limit``),
and records the exact Graph API request sequence it *would* have sent.
"""

from __future__ import annotations

from uuid import uuid4

from app.media.pool import media_block_reason, plan_url
from app.publishing.base import PublisherAdapter
from app.publishing.graph_plan import approval_block_reason, build_request_plan, caption_problems
from app.schemas.content import ContentStatus
from app.schemas.operations import PublishingResult, PublishingStatus
from app.storage.repository import MarketingRepository


class MockInstagramPublisher(PublisherAdapter):
    """Simulates Instagram publishing while enforcing approval, limits and idempotency."""

    def __init__(
        self,
        repository: MarketingRepository,
        simulate_failure: bool = False,
        graph_version: str = "v21.0",
        ig_user_id: str = "",
        public_base_url: str = "",
        daily_limit: int = 50,
    ) -> None:
        self._repo = repository
        self._simulate_failure = simulate_failure
        self._graph_version = graph_version
        self._ig_user_id = ig_user_id
        self._public_base_url = public_base_url
        self._daily_limit = daily_limit

    def publish(self, content_id: str) -> PublishingResult:
        """Dry-run publish a content item after verifying every gate."""
        item = self._repo.get_content_item(content_id)
        if item is None:
            return PublishingResult(
                content_id=content_id,
                status=PublishingStatus.FAILED,
                is_mock=True,
                error_message=f"ContentItem '{content_id}' not found.",
            )

        existing = self._repo.get_latest_publishing_result(content_id)
        if existing is not None and existing.status == PublishingStatus.PUBLISHED:
            return existing

        assets = self._repo.get_content_media(content_id)
        plan = build_request_plan(
            item, self._ig_user_id, self._graph_version, [plan_url(a, self._public_base_url) for a in assets]
        )

        def _blocked(reason: str) -> PublishingResult:
            res = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.BLOCKED,
                is_mock=True,
                error_message=reason,
                request_plan=plan,
            )
            self._repo.save_publishing_result(res)
            return res

        # Dry run sends nothing, so uploads need not be publicly reachable yet; everything else matches live.
        reason = approval_block_reason(self._repo, item) or media_block_reason(
            item.content_format, assets, self._public_base_url, require_public=False
        )
        if reason:
            return _blocked(reason)
        limits = caption_problems(item)
        if limits:
            return _blocked("Publishing blocked: " + " ".join(limits))
        used = self._repo.count_published_last_24h()
        if self._daily_limit > 0 and used >= self._daily_limit:
            return _blocked(f"Publishing blocked: 24h API publishing cap reached ({used}/{self._daily_limit}).")

        if self._simulate_failure:
            failed = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.FAILED,
                is_mock=True,
                error_message="Simulated Meta Graph API transient error (503).",
                request_plan=plan,
            )
            self._repo.save_publishing_result(failed)
            return failed

        published = PublishingResult(
            content_id=content_id,
            status=PublishingStatus.PUBLISHED,
            media_id=f"ig_dryrun_{uuid4().hex[:10]}",
            is_mock=True,
            request_plan=plan,
        )
        self._repo.save_publishing_result(published)
        self._repo.update_content_status(content_id, ContentStatus.PUBLISHED)
        return published
