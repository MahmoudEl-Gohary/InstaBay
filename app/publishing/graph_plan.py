"""Shared Instagram Graph API publishing rules used by both the dry-run and the live adapter.

Keeping the request plan and the pre-publish gates in one place guarantees that what the dry run
shows is exactly what the live adapter would send.
"""

from __future__ import annotations

from typing import Any

from app.core.hashing import compute_content_hash
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem
from app.schemas.operations import ApprovalStatus
from app.storage.repository import MarketingRepository

IG_CAPTION_MAX_CHARS = 2200
IG_MAX_HASHTAGS = 30
REDACTED = "[REDACTED]"
PLACEHOLDER_IMAGE = "<choose an image from the media pool>"
PLACEHOLDER_VIDEO = "<choose a video from the media pool>"


def build_caption(item: ContentItem) -> str:
    """Instagram caption: Arabic first (primary market), English second, hashtags last."""
    tags = " ".join(item.post.hashtags)
    return f"{item.post.arabic_caption}\n\n{item.post.english_caption}\n\n{tags}".strip()


def caption_problems(item: ContentItem) -> list[str]:
    """Return Instagram hard-limit violations for the combined caption."""
    problems: list[str] = []
    caption = build_caption(item)
    if len(caption) > IG_CAPTION_MAX_CHARS:
        problems.append(f"Combined caption is {len(caption)} chars (Instagram limit {IG_CAPTION_MAX_CHARS}).")
    if len(item.post.hashtags) > IG_MAX_HASHTAGS:
        problems.append(f"{len(item.post.hashtags)} hashtags (Instagram limit {IG_MAX_HASHTAGS}).")
    return problems


def build_request_plan(
    item: ContentItem,
    ig_user_id: str,
    graph_version: str,
    media_urls: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return the ordered Graph API calls needed to publish ``item`` (token redacted).

    ``media_urls`` are the post's chosen pool assets in order (Reel: the video; Feed: the image;
    Carousel: one URL per child). Missing media is shown as a placeholder.

    Flow (Instagram Platform, Content Publishing):
      1. POST /{ig-user-id}/media            -> container id (carousel: one per child + parent)
      2. GET  /{container-id}?fields=status_code  (poll until FINISHED; required for video/Reels)
      3. POST /{ig-user-id}/media_publish    -> IG media id
    Quota is checked first via GET /{ig-user-id}/content_publishing_limit.
    """
    base = f"https://graph.facebook.com/{graph_version}"
    user = ig_user_id or "<IG_USER_ID>"
    caption = build_caption(item)
    urls = [u for u in (media_urls or []) if u]
    image = urls[0] if urls else PLACEHOLDER_IMAGE
    video = urls[0] if urls else PLACEHOLDER_VIDEO
    children = urls if len(urls) >= 2 else (urls + [PLACEHOLDER_IMAGE] * 2)[:2]

    plan: list[dict[str, Any]] = [
        {
            "step": "quota",
            "method": "GET",
            "url": f"{base}/{user}/content_publishing_limit",
            "params": {"fields": "quota_usage,config", "access_token": REDACTED},
        }
    ]
    if item.content_format == ContentFormat.REEL:
        plan.append(
            {
                "step": "1_create_container",
                "method": "POST",
                "url": f"{base}/{user}/media",
                "params": {"media_type": "REELS", "video_url": video, "caption": caption, "share_to_feed": "true", "access_token": REDACTED},
            }
        )
    elif item.content_format == ContentFormat.CAROUSEL:
        for idx, child_url in enumerate(children):
            plan.append(
                {
                    "step": f"1_create_child_{idx + 1}",
                    "method": "POST",
                    "url": f"{base}/{user}/media",
                    "params": {"image_url": child_url, "is_carousel_item": "true", "access_token": REDACTED},
                }
            )
        plan.append(
            {
                "step": "1_create_container",
                "method": "POST",
                "url": f"{base}/{user}/media",
                "params": {"media_type": "CAROUSEL", "children": "<child_ids>", "caption": caption, "access_token": REDACTED},
            }
        )
    else:
        plan.append(
            {
                "step": "1_create_container",
                "method": "POST",
                "url": f"{base}/{user}/media",
                "params": {"image_url": image, "caption": caption, "access_token": REDACTED},
            }
        )
    plan.append(
        {
            "step": "2_poll_status",
            "method": "GET",
            "url": f"{base}/<container_id>",
            "params": {"fields": "status_code", "access_token": REDACTED},
            "note": "Poll until status_code == FINISHED (Reels/video take seconds to minutes).",
        }
    )
    plan.append(
        {
            "step": "3_publish",
            "method": "POST",
            "url": f"{base}/{user}/media_publish",
            "params": {"creation_id": "<container_id>", "access_token": REDACTED},
        }
    )
    return plan


def approval_block_reason(repo: MarketingRepository, item: ContentItem) -> str | None:
    """Independent human-approval gate: approved AND bound to the current content hash."""
    latest = repo.get_latest_approval(item.content_id)
    if latest is None or latest.status != ApprovalStatus.APPROVED:
        return "Publishing blocked: explicit human approval is required."
    if latest.content_hash and latest.content_hash != compute_content_hash(item):
        return "Publishing blocked: content changed after approval (hash mismatch). Re-approve required."
    return None
