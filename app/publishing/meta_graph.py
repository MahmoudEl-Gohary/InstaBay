"""Official Instagram Graph API publisher adapter (disabled unless credentials are set)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.media.pool import media_block_reason, public_url
from app.publishing.base import PublisherAdapter
from app.publishing.graph_plan import approval_block_reason, build_caption, build_request_plan, caption_problems
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem, ContentStatus
from app.schemas.operations import PublishingResult, PublishingStatus
from app.storage.repository import MarketingRepository


def raise_for_graph_error(resp: httpx.Response) -> None:
    """Raise with Meta's own error message (e.g. "media could not be fetched") instead of a bare status."""
    if resp.is_success:
        return
    try:
        err = resp.json().get("error", {})
        detail = err.get("error_user_msg") or err.get("message") or resp.text[:300]
    except ValueError:
        detail = resp.text[:300]
    raise RuntimeError(f"HTTP {resp.status_code}: {detail}")


class MetaGraphPublisher(PublisherAdapter):
    """Publishes approved content via the official Instagram Platform Content Publishing API.

    Note:
        Tokens are never logged or rendered in error messages.
        Requires `META_ACCESS_TOKEN` and `IG_USER_ID`. Media comes from the post's selection in the
        media pool; every chosen file must be reachable by Meta over a public URL.
    """

    def __init__(
        self,
        repository: MarketingRepository,
        access_token: str,
        ig_user_id: str,
        graph_version: str = "v21.0",
        public_base_url: str = "",
        http_client: httpx.Client | None = None,
        poll_interval_seconds: float = 2.0,
        max_poll_attempts: int = 15,
    ) -> None:
        self._repo = repository
        self._access_token = access_token.strip()
        self._ig_user_id = ig_user_id.strip()
        self._graph_version = graph_version.strip() or "v21.0"
        self._public_base_url = public_base_url.strip()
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
        raise_for_graph_error(resp)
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

        assets = self._repo.get_content_media(content_id)
        media_urls = [public_url(a, self._public_base_url) for a in assets]
        plan = build_request_plan(item, self._ig_user_id, self._graph_version, media_urls)
        reason = (
            approval_block_reason(self._repo, item)
            or media_block_reason(item.content_format, assets, self._public_base_url, require_public=True)
            or (("Publishing blocked: " + " ".join(caption_problems(item))) if caption_problems(item) else None)
        )
        if reason:
            blocked = PublishingResult(
                content_id=content_id,
                status=PublishingStatus.BLOCKED,
                is_mock=False,
                error_message=reason,
                request_plan=plan,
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
                    request_plan=plan,
                )
                self._repo.save_publishing_result(blocked)
                return blocked

            creation_id = self._create_container(item, media_urls)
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
                request_plan=plan,
            )
            self._repo.save_publishing_result(failed)
            return failed

        published = PublishingResult(
            content_id=content_id,
            status=PublishingStatus.PUBLISHED,
            media_id=media_id,
            is_mock=False,
            request_plan=plan,
        )
        self._repo.save_publishing_result(published)
        self._repo.update_content_status(content_id, ContentStatus.PUBLISHED)
        return published

    def _build_caption(self, item: ContentItem) -> str:
        return build_caption(item)

    def _create_container(self, item: ContentItem, media_urls: list[str]) -> str:
        caption = self._build_caption(item)
        params: dict[str, Any] = {"caption": caption, "access_token": self._access_token}
        if not media_urls:
            raise ValueError("No media selected for this post.")

        if item.content_format == ContentFormat.REEL:
            params["media_type"] = "REELS"
            params["video_url"] = media_urls[0]
            params["share_to_feed"] = "true"
        elif item.content_format == ContentFormat.CAROUSEL:
            child_ids: list[str] = []
            for child_url in media_urls:
                c_resp = self._http.post(
                    f"{self.base_url}/{self._ig_user_id}/media",
                    data={
                        "image_url": child_url,
                        "is_carousel_item": "true",
                        "access_token": self._access_token,
                    },
                )
                raise_for_graph_error(c_resp)
                child_ids.append(str(c_resp.json()["id"]))
            params["media_type"] = "CAROUSEL"
            params["children"] = ",".join(child_ids)
        else:
            params["image_url"] = media_urls[0]

        resp = self._http.post(f"{self.base_url}/{self._ig_user_id}/media", data=params)
        raise_for_graph_error(resp)
        return str(resp.json()["id"])

    def _wait_for_container(self, creation_id: str) -> None:
        for _ in range(self._max_poll_attempts):
            resp = self._http.get(
                f"{self.base_url}/{creation_id}",
                params={"fields": "status_code", "access_token": self._access_token},
            )
            raise_for_graph_error(resp)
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
        raise_for_graph_error(resp)
        return str(resp.json()["id"])
