"""Stand-in media for automated dry runs (benchmarks, tests) where no human picks media.

Real publishing always uses media a person chose on the Publish page; this only exists so automated
loops can exercise the same publishing gate. The URLs use the reserved ``.invalid`` TLD and would be
rejected by Instagram, so they can never leak into a live post unnoticed.
"""

from __future__ import annotations

from typing import Protocol

from app.media.pool import format_rule
from app.schemas.content import ContentItem
from app.schemas.media import MediaAsset, MediaKind

STAND_IN_BASE = "https://stand-in.invalid/media"


class _MediaRepo(Protocol):
    def get_media_asset(self, asset_id: str) -> MediaAsset | None: ...
    def save_media_asset(self, asset: MediaAsset) -> None: ...
    def set_content_media(self, content_id: str, asset_ids: list[str]) -> None: ...


def attach_stand_in_media(repo: _MediaRepo, item: ContentItem) -> list[str]:
    """Attach the minimum valid media selection for the item's format; returns the asset ids."""
    kind, lo, _ = format_rule(item.content_format)
    ext = "mp4" if kind == MediaKind.VIDEO else "jpg"
    ids: list[str] = []
    for idx in range(lo):
        asset_id = f"med_standin_{kind.value}_{idx}"
        if repo.get_media_asset(asset_id) is None:
            repo.save_media_asset(
                MediaAsset(asset_id=asset_id, kind=kind, url=f"{STAND_IN_BASE}/{kind.value}_{idx}.{ext}", label="Stand-in")
            )
        ids.append(asset_id)
    repo.set_content_media(item.content_id, ids)
    return ids
