"""Abstract publisher adapter for Instagram publishing."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.schemas.operations import PublishingResult


class PublisherAdapter(ABC):
    """Interface allowing mock and live Meta Graph API publishers to be swapped."""

    @abstractmethod
    def publish(self, content_id: str) -> PublishingResult:
        """Publish an approved content item to Instagram.

        Implementations must independently verify human approval before publishing.
        """
        raise NotImplementedError
