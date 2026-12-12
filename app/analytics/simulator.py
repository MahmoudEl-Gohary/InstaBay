"""Content-aware simulated Instagram audience (the stand-in for live Insights).

Why this exists: without a verified Business account there is no real engagement data, but the
feedback loop still needs a world that *reacts to what we publish*. This simulator is that world.

Design rules
------------
* **Brand-agnostic.** Hidden pillar / audience / time effects are derived from a stable hash of the
  names, so the simulator works unchanged for any brand the BrandStrategist generates — no pillar
  names are hard-coded.
* **Content-aware.** Observable features of the actual generated asset move the metrics:
  CTA intent (save / share / tag-comment, detected in English *and* Arabic), caption length,
  Reel hook length and Reel duration.
* **Hidden from the optimizer.** `app/optimizer` never imports this module; it only sees the
  resulting metrics, exactly as it would with real Insights.
* **Deterministic.** Noise is seeded per content item, so re-ingesting is idempotent and every
  benchmark is reproducible.

Format-level priors (Reels reach most, carousels earn most saves) follow widely reported 2024-25
Instagram benchmarks; magnitudes are assumptions and are documented in docs/RESEARCH.md.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import numpy as np

from app.analytics.features import cta_intents, posting_hour
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem
from app.schemas.operations import DataSourceType, EngagementMetrics

_BASE_REACH = {"reel": 4600.0, "carousel": 2900.0, "feed_post": 2200.0}
_FORMAT_SAVE_MULT = {"reel": 1.10, "carousel": 1.40, "feed_post": 0.85}
_FORMAT_SHARE_MULT = {"reel": 1.60, "carousel": 1.10, "feed_post": 0.80}

def _unit_hash(*parts: str) -> float:
    """Stable pseudo-random number in [0, 1) derived from the given strings."""
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def _effect(low: float, high: float, *parts: str) -> float:
    return low + (high - low) * _unit_hash(*parts)


@dataclass(frozen=True)
class ArmKey:
    """Planning decision the optimizer controls (what it is allowed to learn about)."""

    pillar: str
    content_format: str
    posting_hour: str
    audience: str = ""


class EngagementSimulator:
    """Hidden-ground-truth audience model shared by the app and the benchmark."""

    def __init__(self, world_seed: str = "instabay-world-v1", noise_scale: float = 0.12) -> None:
        self._world = world_seed
        self._noise = noise_scale

    # ---- hidden structural effects -------------------------------------------------
    def pillar_effect(self, pillar: str) -> float:
        return _effect(0.70, 1.35, self._world, "pillar", pillar)

    def time_effect(self, content_format: str, hour: str) -> float:
        return _effect(0.80, 1.20, self._world, "time", content_format, hour)

    def audience_effect(self, audience: str, pillar: str) -> float:
        if not audience:
            return 1.0
        return _effect(0.85, 1.20, self._world, "aud", audience, pillar)

    def expected_save_rate(self, arm: ArmKey) -> float:
        """True mean save rate (fraction of reach) for a planning arm, ignoring copy features."""
        return (
            0.016
            * _FORMAT_SAVE_MULT.get(arm.content_format, 1.0)
            * self.pillar_effect(arm.pillar)
            * self.time_effect(arm.content_format, arm.posting_hour)
            * self.audience_effect(arm.audience, arm.pillar)
        )

    # ---- per-asset simulation ------------------------------------------------------
    def simulate(self, item: ContentItem, seed: int = 42) -> EngagementMetrics:
        """Simulate one published asset's engagement, deterministic for (item, seed)."""
        fmt = item.content_format.value
        hour = posting_hour(item.scheduled_at)
        audience = item.post.target_audience
        arm = ArmKey(item.pillar, fmt, hour, audience)
        # Seeded on the content itself (not its random id): identical content -> identical metrics
        rng = np.random.default_rng(
            int(
                _unit_hash(
                    str(seed), str(item.day_number), item.pillar, fmt, hour, item.post.cta, item.post.english_caption
                )
                * 2**32
            )
        )

        pillar_eff = self.pillar_effect(item.pillar)
        time_eff = self.time_effect(fmt, hour)
        aud_eff = self.audience_effect(audience, item.pillar)

        # Copy-level features the generator controls
        intents = cta_intents(item.post.cta)
        words = len(item.post.english_caption.split())
        length_eff = 1.0 if 25 <= words <= 110 else 0.90
        hook_eff = 1.0
        watch_through: float | None = None
        if item.content_format == ContentFormat.REEL and item.reel_storyboard is not None:
            sb = item.reel_storyboard
            hook_words = len(sb.hook.split())
            hook_eff = 1.12 if hook_words <= 10 else 0.95
            duration = sb.suggested_duration_seconds
            base_wtr = 0.62 if duration <= 20 else (0.52 if duration <= 35 else 0.38)
            watch_through = float(np.clip(base_wtr * hook_eff * rng.normal(1.0, 0.08), 0.05, 0.98))

        reach_noise = float(rng.lognormal(0.0, self._noise))
        reach = int(max(200, _BASE_REACH.get(fmt, 2200.0) * (pillar_eff**0.5) * time_eff * hook_eff * reach_noise))

        def rate(base: float, mult: float) -> float:
            return max(0.0, base * mult * float(rng.lognormal(0.0, self._noise)))

        save_rate = rate(
            self.expected_save_rate(arm),
            length_eff * (1.30 if "save" in intents else 1.0),
        )
        like_rate = rate(0.040 * pillar_eff * aud_eff, length_eff)
        share_rate = rate(0.005 * _FORMAT_SHARE_MULT.get(fmt, 1.0) * pillar_eff, 1.35 if "share" in intents else 1.0)
        comment_rate = rate(0.0035 * aud_eff, 1.70 if "comment" in intents else 1.0)

        views = int(reach * float(rng.uniform(1.15, 1.45))) if item.content_format == ContentFormat.REEL else 0
        return EngagementMetrics(
            metric_id=f"met_{item.content_id}_synthetic",
            content_id=item.content_id,
            campaign_id=item.campaign_id,
            pillar=item.pillar,
            content_format=item.content_format,
            target_audience=audience,
            reach=reach,
            likes=int(round(reach * like_rate)),
            comments=int(round(reach * comment_rate)),
            saves=int(round(reach * save_rate)),
            shares=int(round(reach * share_rate)),
            views=views,
            watch_through_rate=round(watch_through, 3) if watch_through is not None else None,
            posting_hour=hour,
            data_source=DataSourceType.SYNTHETIC,
        )
