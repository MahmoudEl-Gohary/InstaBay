"""Engagement analytics calculations using Pandas."""

from __future__ import annotations

import pandas as pd

from app.schemas.operations import AnalyticsSummary, DataSourceType, EngagementMetrics


def compute_engagement_rate(
    likes: int,
    comments: int,
    saves: int,
    shares: int,
    reach: int,
) -> float:
    """Compute Instagram engagement rate percentage: (L+C+Sa+Sh) / reach * 100."""
    if reach <= 0:
        return 0.0
    total_interactions = max(0, likes) + max(0, comments) + max(0, saves) + max(0, shares)
    return round((total_interactions / reach) * 100.0, 2)


def compute_save_rate(saves: int, reach: int) -> float:
    """Compute Instagram save rate percentage: saves / reach * 100."""
    if reach <= 0:
        return 0.0
    return round((max(0, saves) / reach) * 100.0, 2)


class AnalyticsEngine:
    """Aggregates engagement metrics across pillars, formats, and audiences."""

    def analyze(self, metrics: list[EngagementMetrics]) -> AnalyticsSummary:
        """Compute summary statistics and dimensional breakdowns.

        Args:
            metrics: List of EngagementMetrics records.

        Returns:
            AnalyticsSummary with zero-safe averages and source labels.
        """
        if not metrics:
            return AnalyticsSummary(
                total_items=0,
                average_reach=0.0,
                average_engagement_rate=0.0,
                average_save_rate=0.0,
                data_sources_present=[],
            )

        rows = []
        sources: set[DataSourceType] = set()
        for m in metrics:
            sources.add(m.data_source)
            rows.append(
                {
                    "pillar": m.pillar,
                    "content_format": m.content_format.value,
                    "target_audience": m.target_audience,
                    "reach": m.reach,
                    "engagement_rate": compute_engagement_rate(
                        m.likes, m.comments, m.saves, m.shares, m.reach
                    ),
                    "save_rate": compute_save_rate(m.saves, m.reach),
                }
            )

        df = pd.DataFrame(rows)
        return AnalyticsSummary(
            total_items=len(df),
            average_reach=round(float(df["reach"].mean()), 2),
            average_engagement_rate=round(float(df["engagement_rate"].mean()), 2),
            average_save_rate=round(float(df["save_rate"].mean()), 2),
            by_pillar=self._group_summary(df, "pillar"),
            by_format=self._group_summary(df, "content_format"),
            by_audience=self._group_summary(df, "target_audience"),
            data_sources_present=sorted(sources, key=lambda s: s.value),
        )

    def _group_summary(self, df: pd.DataFrame, column: str) -> dict[str, dict[str, float]]:
        """Aggregate mean reach, engagement_rate, and save_rate by a categorical column."""
        grouped = df.groupby(column, as_index=True)[["reach", "engagement_rate", "save_rate"]].mean()
        result: dict[str, dict[str, float]] = {}
        for key, row in grouped.iterrows():
            result[str(key)] = {
                "avg_reach": round(float(row["reach"]), 2),
                "avg_engagement_rate": round(float(row["engagement_rate"]), 2),
                "avg_save_rate": round(float(row["save_rate"]), 2),
            }
        return result
