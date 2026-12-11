"""Reproducible synthetic Instagram engagement data generator (simulation only)."""

from __future__ import annotations

import numpy as np

from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem
from app.schemas.operations import DataSourceType, EngagementMetrics


class SyntheticEngagementGenerator:
    """Generates seeded synthetic engagement metrics with explicit simulation priors.

    Note:
        All outputs are tagged `DataSourceType.SYNTHETIC` and represent controlled
        simulation assumptions rather than real Instagram performance.
    """

    def __init__(self, random_state: int = 42) -> None:
        """Initialize generator with a fixed random seed for reproducibility."""
        self._random_state = random_state

    def generate_for_items(self, items: list[ContentItem]) -> list[EngagementMetrics]:
        """Generate reproducible synthetic metrics for a list of ContentItems.

        Args:
            items: ContentItems belonging to a campaign.

        Returns:
            List of EngagementMetrics tagged as SYNTHETIC.
        """
        rng = np.random.default_rng(self._random_state)
        results: list[EngagementMetrics] = []

        for item in items:
            base_reach = 2200
            if item.content_format == ContentFormat.REEL:
                base_reach = 4600
            elif item.content_format == ContentFormat.CAROUSEL:
                base_reach = 2900

            reach = int(max(500, rng.normal(loc=base_reach, scale=base_reach * 0.12)))

            # Simulation priors by pillar/format
            like_rate = 0.042
            save_rate = 0.012
            comment_rate = 0.004
            share_rate = 0.006

            if "Reef" in item.pillar or "Hurghada" in item.pillar:
                save_rate = 0.032
                share_rate = 0.012
            if "Dining" in item.pillar:
                like_rate = 0.058
            if item.content_format == ContentFormat.REEL:
                share_rate += 0.008
                save_rate += 0.008
            elif item.content_format == ContentFormat.CAROUSEL:
                save_rate += 0.010

            likes = int(max(0, round(reach * like_rate * rng.uniform(0.9, 1.1))))
            saves = int(max(0, round(reach * save_rate * rng.uniform(0.9, 1.1))))
            comments = int(max(0, round(reach * comment_rate * rng.uniform(0.85, 1.15))))
            shares = int(max(0, round(reach * share_rate * rng.uniform(0.85, 1.15))))

            views = int(reach * rng.uniform(1.15, 1.45)) if item.content_format == ContentFormat.REEL else 0
            watch_through = (
                round(float(rng.uniform(0.42, 0.68)), 3)
                if item.content_format == ContentFormat.REEL
                else None
            )

            results.append(
                EngagementMetrics(
                    content_id=item.content_id,
                    campaign_id=item.campaign_id,
                    pillar=item.pillar,
                    content_format=item.content_format,
                    target_audience=item.post.target_audience,
                    reach=reach,
                    likes=likes,
                    comments=comments,
                    saves=saves,
                    shares=shares,
                    views=views,
                    watch_through_rate=watch_through,
                    data_source=DataSourceType.SYNTHETIC,
                )
            )

        return results
