"""Pydantic data contracts for the reusable image / video pool."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field


class MediaKind(str, Enum):
    """Kind of creative asset Instagram can publish."""

    IMAGE = "image"
    VIDEO = "video"


class MediaSource(str, Enum):
    """Where an asset lives: an external public URL, or a file uploaded to this app."""

    URL = "url"
    UPLOAD = "upload"


class MediaAsset(BaseModel):
    """One image or video in the pool that a human can attach to a post before publishing.

    For ``source == URL`` the ``url`` is used as-is. For ``source == UPLOAD`` the file lives in the
    local media folder; Instagram can only fetch it if ``PUBLIC_BASE_URL`` points at this app.
    """

    asset_id: str = Field(default_factory=lambda: f"med_{uuid4().hex[:10]}")
    kind: MediaKind
    source: MediaSource = MediaSource.URL
    url: str = Field(default="", description="Public URL for URL assets; empty for uploads.")
    filename: str = Field(
        default="", description="File path relative to the media folder (POSIX separators) for local assets."
    )
    imported: bool = Field(
        default=False,
        description="Found by a folder scan: the file belongs to the user, so removing the asset never deletes it.",
    )
    label: str = Field(default="")
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
