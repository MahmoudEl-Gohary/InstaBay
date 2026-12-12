"""Official Instagram Graph API publisher adapter (disabled unless credentials are set)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.hashing import compute_content_hash
from app.publishing.base import PublisherAdapter
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem, ContentStatus
from app.schemas.operations import ApprovalStatus, PublishingResult, PublishingStatus
from app.storage.repository import MarketingRepository


class MetaGraphPublisher(PublisherAdapter):
    """Publishes approved content via the official Instagram Platform Content Publishing API.

    Note:
        Tokens are never logged or rendered in error messages.
        Requires `META_ACCESS_TOKEN` and `IG_USER_ID` plus a public media URL.
    """

    def __init__(
        self,
        repository: MarketingRepository,
        access_token: str,
        ig_user_id: str,
        graph_version: str = "v21.0",
        default_image_url: str = "",
        default_video_url: str = "",
        http_client: httpx.Client | None = None,
        poll_interval_seconds: float = 2.0,
        max_poll_attempts: int = 15,
    ) -> None:
        self._repo = repository
        self._access_token = access_token.strip()
        self._ig_user_id = ig_user_id.strip()
        self._graph_version = graph_version.strip() or "v21.0"
        self._default_image_url = default_image_url.strip()
        self._default_video_url = default_video_url.strip()
        self._http = http_client or httpx.Client(timeout=30.0)
        self._poll_interval = poll_interval_seconds
        self._max_poll_attempts = max_poll_attempts

    @property
    def base_url(self) -> str:
        """Return versioned Meta Graph API base URL."""
        return f"https://graph.facebook.com/{self._graph_version}"

    def get_publishing_quota(self) -> dict[str, int]:
        """Query GET /{ig-user-id}/content_publishing_limit at runtime (never hardcoded)."""
        if not self._access_token or not self._ig_user_id:
            return {"quota_usage": 0, "quota_total": 0}
        resp = self._http.get(
            f"{self.base_url}/{self._ig_user_id}/content_publishing_limit",
            params={"fields": "quota_usage,config", "access_token": self._access_token},
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])
        if not data:
            return {"quota_usage": 0, "quota_total": 0}
        entry = data[0]
        cfg = entry.get("config", {})
        return {
            "quota_usage": int(entry.get("quota_usage", 0)),
            "quota_total": int(cfg.get("quota_total", 0)),
        }

    def publish(self, content_id: str) -> PublishingResult:
        """Verify approval + content hash + quota, then create container and publish."""
        if not self._access_token or not self._ig_user_id:
            return PublishingResult(
                content_id=content_id,
                status=PublishingStatus.BLOCKED,
                is_mock=False,
                error_message="Meta Graph API disabled: META_ACCESS_TOKEN and IG_USER_ID are not set.",
            )

        item = self._repo.get_content_item(content_id)
        if item is None:
            return PublishingResult(
                content_id=content_id,
                status=PublishingStatus.FAILED,
                is_mock=False,
                error_message=f"ContentItem '{content_id}' not found.",
            )

        existing = self._repo.get_latest_publishing_result(content_id)
        if existing is not None and existing.status == PublishingStatus.PUBLISHED and not existing.is_mock:
            return existing

        latest_approval = self._repo.get_latest_approval(content_id)
        if latest_approval is None or latest_approval.status != ApprovalStatus.APPROVED:
            blocked = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.BLOCKED,
                is_mock=False,
                error_message="Publishing blocked: explicit human approval is required.",
            )
            self._repo.save_publishing_result(blocked)
            return blocked

        if latest_approval.content_hash and latest_approval.content_hash != compute_content_hash(item):
            blocked = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.BLOCKED,
                is_mock=False,
                error_message="Publishing blocked: content changed after approval (hash mismatch).",
            )
            self._repo.save_publishing_result(blocked)
            return blocked

        try:
            quota = self.get_publishing_quota()
            if quota["quota_total"] > 0 and quota["quota_usage"] >= quota["quota_total"]:
                blocked = PublishingResult(
                    content_id=content_id,
                    status=PublishingStatus.BLOCKED,
                    is_mock=False,
                    error_message=(
                        f"Meta publishing quota reached ({quota['quota_usage']}/{quota['quota_total']} in 24h)."
                    ),
                )
                self._repo.save_publishing_result(blocked)
                return blocked

            creation_id = self._create_container(item)
            if item.content_format == ContentFormat.REEL:
                self._wait_for_container(creation_id)
            media_id = self._publish_container(creation_id)
        except Exception as exc:  # noqa: BLE001
            # Scrub token if ever present in exception text
            safe_err = str(exc).replace(self._access_token, "[REDACTED]")
            failed = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.FAILED,
                is_mock=False,
                error_message=f"Meta Graph API error: {safe_err}",
            )
            self._repo.save_publishing_result(failed)
            return failed

        published = PublishingResult(
            content_id=content_id,
            status=PublishingStatus.PUBLISHED,
            media_id=media_id,
            is_mock=False,
        )
        self._repo.save_publishing_result(published)
        self._repo.update_content_status(content_id, ContentStatus.PUBLISHED)
        return published

    def _build_caption(self, item: ContentItem) -> str:
        tags = " ".join(item.post.hashtags)
        return f"{item.post.arabic_caption}\n\n{item.post.english_caption}\n\n{tags}".strip()

    def _create_container(self, item: ContentItem) -> str:
        caption = self._build_caption(item)
        params: dict[str, Any] = {"caption": caption, "access_token": self._access_token}

        if item.content_format == ContentFormat.REEL:
            if not self._default_video_url:
                raise ValueError("Public video_url is required to publish a Reel via Meta Graph API.")
            params["media_type"] = "REELS"
            params["video_url"] = self._default_video_url
        elif item.content_format == ContentFormat.CAROUSEL:
            if not self._default_image_url:
                raise ValueError("Public image_url is required to publish a Carousel via Meta Graph API.")
            child_ids: list[str] = []
            for _ in range(2):
                c_resp = self._http.post(
                    f"{self.base_url}/{self._ig_user_id}/media",
                    data={
                        "image_url": self._default_image_url,
                        "is_carousel_item": "true",
                        "access_token": self._access_token,
                    },
                )
                c_resp.raise_for_status()
                child_ids.append(str(c_resp.json()["id"]))
            params["media_type"] = "CAROUSEL"
            params["children"] = ",".join(child_ids)
        else:
            if not self._default_image_url:
                raise ValueError("Public image_url is required to publish a Feed Post via Meta Graph API.")
            params["image_url"] = self._default_image_url

        resp = self._http.post(f"{self.base_url}/{self._ig_user_id}/media", data=params)
        resp.raise_for_status()
        return str(resp.json()["id"])

    def _wait_for_container(self, creation_id: str) -> None:
        for _ in range(self._max_poll_attempts):
            resp = self._http.get(
                f"{self.base_url}/{creation_id}",
                params={"fields": "status_code", "access_token": self._access_token},
            )
            resp.raise_for_status()
            code = str(resp.json().get("status_code", "")).upper()
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Media container {creation_id} failed with status_code={code}.")
            if self._poll_interval > 0:
                time.sleep(self._poll_interval)
        raise TimeoutError(f"Media container {creation_id} remained IN_PROGRESS after polling.")

    def _publish_container(self, creation_id: str) -> str:
        resp = self._http.post(
            f"{self.base_url}/{self._ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": self._access_token},
        )
        resp.raise_for_status()
        return str(resp.json()["id"])
