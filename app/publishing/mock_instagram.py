"""Mock Instagram publisher adapter with independent approval and idempotency checks.

Production Meta Graph API Migration Notes:
1. Requires an Instagram Business Account linked to a Facebook Page and `instagram_content_publish` permission.
2. Feed Posts / Reels use a 3-step container flow:
   - `POST https://graph.facebook.com/v21.0/{ig-user-id}/media` (creates media container ID).
   - `GET https://graph.facebook.com/v21.0/{creation-id}?fields=status_code` (poll until FINISHED).
   - `POST https://graph.facebook.com/v21.0/{ig-user-id}/media_publish` (publishes container).
3. Subject to Meta API rate limits (currently 50 API-published posts per 24-hour rolling window).
"""

from __future__ import annotations

from uuid import uuid4

from app.core.hashing import compute_content_hash
from app.publishing.base import PublisherAdapter
from app.schemas.content import ContentStatus
from app.schemas.operations import ApprovalStatus, PublishingResult, PublishingStatus
from app.storage.repository import MarketingRepository


class MockInstagramPublisher(PublisherAdapter):
    """Simulates Instagram publishing while enforcing approval and idempotency."""

    def __init__(
        self,
        repository: MarketingRepository,
        simulate_failure: bool = False,
    ) -> None:
        """Initialize mock publisher.

        Args:
            repository: MarketingRepository used to verify approval and persist state.
            simulate_failure: If True, simulates a Graph API publishing error.
        """
        self._repo = repository
        self._simulate_failure = simulate_failure

    def publish(self, content_id: str) -> PublishingResult:
        """Attempt to mock-publish a content item after verifying human approval.

        Args:
            content_id: Target ContentItem ID.

        Returns:
            Persisted PublishingResult.
        """
        item = self._repo.get_content_item(content_id)
        if item is None:
            return PublishingResult(
                content_id=content_id,
                status=PublishingStatus.FAILED,
                is_mock=True,
                error_message=f"ContentItem '{content_id}' not found.",
            )

        # Prevent duplicate mock publications on repeated requests
        existing = self._repo.get_latest_publishing_result(content_id)
        if existing is not None and existing.status == PublishingStatus.PUBLISHED:
            return existing

        # Independent approval verification — never trust caller state alone
        latest_approval = self._repo.get_latest_approval(content_id)
        if latest_approval is None or latest_approval.status != ApprovalStatus.APPROVED:
            blocked = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.BLOCKED,
                is_mock=True,
                error_message="Publishing blocked: explicit human approval is required.",
            )
            self._repo.save_publishing_result(blocked)
            return blocked

        # Approval is bound to exact content hash; reject if item changed after approval
        current_hash = compute_content_hash(item)
        if latest_approval.content_hash and latest_approval.content_hash != current_hash:
            blocked = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.BLOCKED,
                is_mock=True,
                error_message="Publishing blocked: content changed after approval (hash mismatch). Re-approve required.",
            )
            self._repo.save_publishing_result(blocked)
            return blocked

        if self._simulate_failure:
            failed = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.FAILED,
                is_mock=True,
                error_message="Simulated Meta Graph API transient error (503).",
            )
            self._repo.save_publishing_result(failed)
            return failed

        media_id = f"ig_mock_{uuid4().hex[:10]}"
        published = PublishingResult(
            content_id=content_id,
            status=PublishingStatus.PUBLISHED,
            media_id=media_id,
            is_mock=True,
        )
        self._repo.save_publishing_result(published)
        self._repo.update_content_status(content_id, ContentStatus.PUBLISHED)
        return published
