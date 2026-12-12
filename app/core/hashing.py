"""Canonical content hashing for binding human approvals to exact asset content."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.schemas.content import ContentItem


def compute_content_hash(item: ContentItem) -> str:
    """Compute SHA-256 hex digest of canonical JSON for captions, hashtags, CTA, and storyboard.

    Args:
        item: ContentItem whose creative payload is hashed.

    Returns:
        64-character lowercase SHA-256 hex digest.
    """
    payload: dict[str, Any] = {
        "arabic_caption": item.post.arabic_caption.strip(),
        "english_caption": item.post.english_caption.strip(),
        "hashtags": list(item.post.hashtags),
        "cta": item.post.cta.strip(),
        "reel_storyboard": (
            item.reel_storyboard.model_dump(mode="json")
            if item.reel_storyboard is not None
            else None
        ),
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
