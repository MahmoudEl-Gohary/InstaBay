"""Media pool rules: what each Instagram format accepts and how assets resolve to public URLs.

Shared by the dry-run and live publishers so both enforce exactly the same media gate.
"""

from __future__ import annotations

from pathlib import PurePath
from urllib.parse import quote, urlparse

from app.schemas.campaign import ContentFormat
from app.schemas.media import MediaAsset, MediaKind, MediaSource

MEDIA_ROUTE = "/media-files"
PLACEHOLDER_BASE = "<PUBLIC_BASE_URL>"

# Instagram Content Publishing accepts JPEG only for images; MP4/MOV for video.
UPLOAD_EXTENSIONS: dict[str, MediaKind] = {
    ".jpg": MediaKind.IMAGE,
    ".jpeg": MediaKind.IMAGE,
    ".mp4": MediaKind.VIDEO,
    ".mov": MediaKind.VIDEO,
}
MAX_UPLOAD_BYTES: dict[MediaKind, int] = {
    MediaKind.IMAGE: 8 * 1024 * 1024,  # Instagram image limit
    MediaKind.VIDEO: 300 * 1024 * 1024,  # Reels limit for API publishing
}

CAROUSEL_MIN, CAROUSEL_MAX = 2, 10


def format_rule(content_format: ContentFormat) -> tuple[MediaKind, int, int]:
    """Return (accepted kind, min count, max count) for a content format."""
    if content_format == ContentFormat.REEL:
        return MediaKind.VIDEO, 1, 1
    if content_format == ContentFormat.CAROUSEL:
        return MediaKind.IMAGE, CAROUSEL_MIN, CAROUSEL_MAX
    return MediaKind.IMAGE, 1, 1


def format_rule_text(content_format: ContentFormat) -> str:
    """Human-readable rule, e.g. 'Choose 2-10 images'."""
    kind, lo, hi = format_rule(content_format)
    noun = kind.value + ("s" if hi > 1 else "")
    return f"Choose {lo}–{hi} {noun}" if lo != hi else f"Choose 1 {kind.value}"


def is_public_http_url(url: str) -> bool:
    """True for an absolute http(s) URL with a host."""
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def file_path_url(filename: str) -> str:
    """URL path of a local media file (percent-encoded, so scanned names with spaces still work)."""
    return f"{MEDIA_ROUTE}/{quote(filename, safe='/')}"


def preview_url(asset: MediaAsset) -> str:
    """URL the browser uses to show the asset inside this app."""
    if asset.source == MediaSource.UPLOAD:
        return file_path_url(asset.filename)
    return asset.url


def public_url(asset: MediaAsset, public_base_url: str) -> str:
    """URL Meta's servers fetch. Empty for an upload when no PUBLIC_BASE_URL is configured."""
    if asset.source == MediaSource.UPLOAD:
        base = public_base_url.strip().rstrip("/")
        return f"{base}{file_path_url(asset.filename)}" if base else ""
    return asset.url


def plan_url(asset: MediaAsset, public_base_url: str) -> str:
    """URL shown in the (dry-run) request plan: the public URL, or a clear placeholder."""
    return public_url(asset, public_base_url) or f"{PLACEHOLDER_BASE}{file_path_url(asset.filename)}"


def selection_problems(content_format: ContentFormat, assets: list[MediaAsset]) -> list[str]:
    """Validate a media selection against the format's kind and count rules."""
    kind, lo, hi = format_rule(content_format)
    label = content_format.value.replace("_", " ")
    problems: list[str] = []
    wrong = [a for a in assets if a.kind != kind]
    if wrong:
        problems.append(f"A {label} only accepts {kind.value}s ({len(wrong)} {wrong[0].kind.value} selected).")
    if not assets:
        problems.append(f"No media chosen: {format_rule_text(content_format).lower()} from the media pool.")
    elif not (lo <= len(assets) <= hi):
        problems.append(f"{len(assets)} selected; a {label} needs {lo}–{hi}." if lo != hi else f"{len(assets)} selected; a {label} needs exactly 1.")
    return problems


def media_block_reason(
    content_format: ContentFormat,
    assets: list[MediaAsset],
    public_base_url: str,
    require_public: bool,
) -> str | None:
    """Publishing gate. ``require_public`` (live mode) also demands that Meta can fetch every file."""
    problems = selection_problems(content_format, assets)
    if not problems and require_public:
        unreachable = [a for a in assets if not is_public_http_url(public_url(a, public_base_url))]
        if unreachable:
            problems.append(
                f"{len(unreachable)} uploaded file(s) are not reachable by Instagram: set PUBLIC_BASE_URL "
                "to a public HTTPS address of this app, or add the media by public URL instead."
            )
    return ("Publishing blocked: " + " ".join(problems)) if problems else None


def safe_upload_name(asset_id: str, original_name: str) -> tuple[str, MediaKind] | None:
    """Return (stored file name, kind) for an allowed upload, or None if the extension is not allowed."""
    ext = PurePath(original_name or "").suffix.lower()
    kind = UPLOAD_EXTENSIONS.get(ext)
    if kind is None:
        return None
    return f"{asset_id}{'.jpg' if ext == '.jpeg' else ext}", kind
