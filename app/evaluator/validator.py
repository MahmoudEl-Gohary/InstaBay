"""Deterministic content validation before LLM evaluation."""

from __future__ import annotations

import re

from app.schemas.brand import BrandIdentity
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem
from app.schemas.evaluation import ValidationResult


_ARABIC_PATTERN = re.compile(r"[\u0600-\u06FF]")
_ENGLISH_PATTERN = re.compile(r"[A-Za-z]")
_UNVERIFIED_OFFER_PATTERN = re.compile(
    r"(\b\d{1,3}%\s*off\b|\bfree\s+flight|\bguaranteed\s+lowest|\$\s*\d+|خصم\s*\d+%)",
    re.IGNORECASE,
)
_MAX_CAPTION_CHARS = 2200
_MIN_CAPTION_WARN_CHARS = 20


class ContentValidator:
    """Zero-cost deterministic validator enforcing structural and brand rules."""

    def validate(self, item: ContentItem, brand: BrandIdentity) -> ValidationResult:
        """Validate a ContentItem against structural and brand constraints.

        Args:
            item: Generated ContentItem to check.
            brand: BrandIdentity containing prohibited phrases and hashtag limits.

        Returns:
            ValidationResult with errors (blocking) and warnings (non-blocking).
        """
        errors: list[str] = []
        warnings: list[str] = []

        post = item.post
        ar_text = post.arabic_caption.strip()
        en_text = post.english_caption.strip()

        if not ar_text:
            errors.append("Arabic caption is empty.")
        elif not _ARABIC_PATTERN.search(ar_text):
            errors.append("Arabic caption does not contain Arabic script.")
        elif len(ar_text) > _MAX_CAPTION_CHARS:
            errors.append(f"Arabic caption exceeds Instagram limit ({len(ar_text)} > {_MAX_CAPTION_CHARS} chars).")
        elif len(ar_text) < _MIN_CAPTION_WARN_CHARS:
            warnings.append(f"Arabic caption is very short ({len(ar_text)} chars).")

        if not en_text:
            errors.append("English caption is empty.")
        elif not _ENGLISH_PATTERN.search(en_text):
            errors.append("English caption does not contain English text.")
        elif len(en_text) > _MAX_CAPTION_CHARS:
            errors.append(f"English caption exceeds Instagram limit ({len(en_text)} > {_MAX_CAPTION_CHARS} chars).")
        elif len(en_text) < _MIN_CAPTION_WARN_CHARS:
            warnings.append(f"English caption is very short ({len(en_text)} chars).")

        if not post.cta.strip():
            errors.append("Call to action (CTA) is missing.")

        if not post.hashtags:
            errors.append("At least one hashtag is required.")
        else:
            for tag in post.hashtags:
                if not tag.startswith("#") or len(tag) < 2 or " " in tag:
                    errors.append(f"Invalid hashtag format: '{tag}'.")
            lowered = [t.lower() for t in post.hashtags]
            if len(set(lowered)) != len(lowered):
                warnings.append("Duplicate hashtags detected.")
            branded = {t.lower() for t in brand.hashtag_strategy.branded_tags}
            if branded and not branded.intersection(lowered):
                warnings.append("No branded hashtag used (brand hashtag system expects at least one).")
            max_tags = brand.hashtag_strategy.max_hashtags_per_post
            if len(post.hashtags) > max_tags:
                warnings.append(f"Hashtag count ({len(post.hashtags)}) exceeds brand limit ({max_tags}).")

        if item.content_format == ContentFormat.REEL:
            self._validate_reel(item, errors)

        combined_text = f"{ar_text}\n{en_text}\n{post.cta}\n{post.visual_brief}".lower()
        for forbidden in brand.words_and_claims_to_avoid:
            if forbidden.lower() in combined_text:
                errors.append(f"Prohibited phrase or claim detected: '{forbidden}'.")

        if _UNVERIFIED_OFFER_PATTERN.search(combined_text):
            errors.append("Unsupported pricing or promotional claim detected.")

        return ValidationResult(
            content_id=item.content_id,
            is_valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
        )

    def find_campaign_duplicates(self, items: list[ContentItem]) -> dict[str, list[str]]:
        """Detect duplicate Arabic or English captions across a single campaign.

        Returns:
            Mapping of content_id -> list of duplicate error messages.
        """
        ar_seen: dict[str, str] = {}
        en_seen: dict[str, str] = {}
        duplicates: dict[str, list[str]] = {}
        for item in items:
            ar_key = " ".join(item.post.arabic_caption.lower().split())
            en_key = " ".join(item.post.english_caption.lower().split())
            if ar_key in ar_seen:
                duplicates.setdefault(item.content_id, []).append(
                    f"Duplicate Arabic caption matches {ar_seen[ar_key]}."
                )
            else:
                ar_seen[ar_key] = item.content_id
            if en_key in en_seen:
                duplicates.setdefault(item.content_id, []).append(
                    f"Duplicate English caption matches {en_seen[en_key]}."
                )
            else:
                en_seen[en_key] = item.content_id
        return duplicates

    def _validate_reel(self, item: ContentItem, errors: list[str]) -> None:
        """Validate Reel storyboard completeness, scene ordering, and duration sum."""
        sb = item.reel_storyboard
        if sb is None:
            errors.append("Reel format requires a reel_storyboard.")
            return
        if not sb.hook.strip():
            errors.append("Reel hook is missing.")
        if len(sb.scenes) < 3:
            errors.append("Reel storyboard must contain at least 3 scenes.")
            return

        expected_nums = list(range(1, len(sb.scenes) + 1))
        actual_nums = [scene.scene_number for scene in sb.scenes]
        if actual_nums != expected_nums:
            errors.append(f"Reel scene numbers must be sequential {expected_nums}, got {actual_nums}.")

        total_scene_seconds = sum(scene.duration_seconds for scene in sb.scenes)
        if abs(total_scene_seconds - sb.suggested_duration_seconds) > 1:
            errors.append(
                f"Reel duration mismatch: declared {sb.suggested_duration_seconds}s vs "
                f"sum of scenes {total_scene_seconds}s (tolerance +/-1s)."
            )

        for scene in sb.scenes:
            if not _ARABIC_PATTERN.search(scene.arabic_voiceover):
                errors.append(f"Reel scene {scene.scene_number} missing Arabic voiceover.")
            if not _ENGLISH_PATTERN.search(scene.english_voiceover):
                errors.append(f"Reel scene {scene.scene_number} missing English voiceover.")
