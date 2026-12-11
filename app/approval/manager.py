"""Mandatory human approval manager separating evaluation from publishing."""

from __future__ import annotations

from app.schemas.content import ContentStatus
from app.schemas.operations import ApprovalDecision, ApprovalStatus
from app.storage.repository import MarketingRepository


class ApprovalManager:
    """Handles human approval, rejection, and revision requests."""

    def __init__(self, repository: MarketingRepository) -> None:
        """Initialize with a MarketingRepository instance."""
        self._repo = repository

    def record_decision(
        self,
        content_id: str,
        status: ApprovalStatus,
        reviewer: str = "human_reviewer",
        feedback: str = "",
    ) -> ApprovalDecision:
        """Record an explicit human decision and update the ContentItem status.

        Args:
            content_id: Target ContentItem ID.
            status: ApprovalStatus decision.
            reviewer: Name or ID of the human reviewer.
            feedback: Optional reviewer notes.

        Returns:
            Persisted ApprovalDecision.

        Raises:
            ValueError: If the content item does not exist.
        """
        item = self._repo.get_content_item(content_id)
        if item is None:
            raise ValueError(f"Cannot record approval for unknown content_id '{content_id}'.")

        decision = ApprovalDecision(
            content_id=content_id,
            status=status,
            reviewer=reviewer,
            feedback=feedback,
        )
        self._repo.save_approval_decision(decision)

        status_map = {
            ApprovalStatus.PENDING: ContentStatus.PENDING_APPROVAL,
            ApprovalStatus.APPROVED: ContentStatus.APPROVED,
            ApprovalStatus.REJECTED: ContentStatus.REJECTED,
            ApprovalStatus.REVISION_REQUESTED: ContentStatus.REVISION_REQUESTED,
        }
        self._repo.update_content_status(content_id, status_map[status])
        return decision

    def is_approved(self, content_id: str) -> bool:
        """Independently verify whether a content item has an active APPROVED decision."""
        latest = self._repo.get_latest_approval(content_id)
        return latest is not None and latest.status == ApprovalStatus.APPROVED
