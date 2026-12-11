"""Transparent rule-based campaign optimization engine."""

from __future__ import annotations

from app.schemas.operations import (
    AnalyticsSummary,
    DataSourceType,
    OptimizationRecommendation,
)


class OptimizationEngine:
    """Produces next-campaign adjustments from analytics while preserving experimentation."""

    def __init__(self, min_samples: int = 2, experimentation_reserve_pct: int = 25) -> None:
        """Initialize the optimizer.

        Args:
            min_samples: Minimum analyzed items required to draw pillar conclusions.
            experimentation_reserve_pct: Share of calendar slots reserved for exploration.
        """
        self._min_samples = min_samples
        self._experimentation_reserve_pct = experimentation_reserve_pct

    def recommend(
        self,
        campaign_id: str,
        summary: AnalyticsSummary,
    ) -> OptimizationRecommendation:
        """Generate transparent recommendations for the next campaign.

        Args:
            campaign_id: Analyzed campaign identifier.
            summary: Computed AnalyticsSummary.

        Returns:
            OptimizationRecommendation ready to feed into CampaignPlanner.
        """
        is_synthetic = DataSourceType.SYNTHETIC in summary.data_sources_present

        if summary.total_items < self._min_samples or not summary.by_pillar:
            return OptimizationRecommendation(
                campaign_id=campaign_id,
                top_performing_pillar=None,
                weakest_performing_pillar=None,
                recommended_format_mix={"reel": 0.4, "carousel": 0.3, "feed_post": 0.3},
                experimentation_reserve_pct=self._experimentation_reserve_pct,
                action_items=[
                    "Insufficient analytics samples: maintain balanced pillar and format exploration."
                ],
                rationale=(
                    f"Only {summary.total_items} item(s) available (minimum {self._min_samples} required); "
                    "avoiding premature optimization."
                ),
                is_synthetic_basis=is_synthetic,
            )

        # Rank pillars by combined save rate (weighted 2x for high intent) and engagement rate
        def pillar_score(stats: dict[str, float]) -> float:
            return stats["avg_save_rate"] * 2.0 + stats["avg_engagement_rate"]

        ranked_pillars = sorted(
            summary.by_pillar.items(),
            key=lambda kv: pillar_score(kv[1]),
            reverse=True,
        )
        top_pillar, top_stats = ranked_pillars[0]
        weak_pillar, weak_stats = ranked_pillars[-1]

        ranked_formats = sorted(
            summary.by_format.items(),
            key=lambda kv: pillar_score(kv[1]),
            reverse=True,
        )
        top_format = ranked_formats[0][0] if ranked_formats else "reel"

        format_mix = {"reel": 0.35, "carousel": 0.35, "feed_post": 0.30}
        if top_format == "reel":
            format_mix = {"reel": 0.50, "carousel": 0.30, "feed_post": 0.20}
        elif top_format == "carousel":
            format_mix = {"reel": 0.35, "carousel": 0.45, "feed_post": 0.20}

        action_items = [
            (
                f"Prioritize '{top_pillar}' (avg save rate {top_stats['avg_save_rate']}%, "
                f"engagement {top_stats['avg_engagement_rate']}%)."
            ),
            (
                f"Shift format mix toward '{top_format}' "
                f"(recommended share: {int(format_mix.get(top_format, 0.4) * 100)}%)."
            ),
            (
                f"Refresh creative hook for '{weak_pillar}' "
                f"(avg save rate {weak_stats['avg_save_rate']}%) rather than dropping it."
            ),
            (
                f"Reserve {self._experimentation_reserve_pct}% of weekly slots for new angles "
                "and seasonal experimentation."
            ),
        ]

        rationale = (
            f"Ranked {len(ranked_pillars)} pillars across {summary.total_items} items. "
            f"'{top_pillar}' led combined save+engagement performance while '{top_format}' "
            "delivered the strongest format efficiency."
        )

        return OptimizationRecommendation(
            campaign_id=campaign_id,
            top_performing_pillar=top_pillar,
            weakest_performing_pillar=weak_pillar,
            recommended_format_mix=format_mix,
            experimentation_reserve_pct=self._experimentation_reserve_pct,
            action_items=action_items,
            rationale=rationale,
            is_synthetic_basis=is_synthetic,
        )
