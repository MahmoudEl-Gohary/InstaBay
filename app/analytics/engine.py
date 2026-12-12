"""Engagement analytics calculations using Pandas."""

from __future__ import annotations

import pandas as pd

from app.analytics.features import cta_intents
from app.schemas.content import ContentItem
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


def _rate(value: int, reach: int) -> float:
    return round((max(0, value) / reach) * 100.0, 3) if reach > 0 else 0.0


class AnalyticsEngine:
    """Aggregates engagement metrics across pillars, formats, posting hours, audiences and CTA intents."""

    def analyze(
        self,
        metrics: list[EngagementMetrics],
        items: list[ContentItem] | None = None,
    ) -> AnalyticsSummary:
        """Compute summary statistics and dimensional breakdowns.

        Args:
            metrics: EngagementMetrics records (one per published asset).
            items: Optional content items, used to break results down by CTA intent.
        """
        if not metrics:
            return AnalyticsSummary(
                total_items=0,
                average_reach=0.0,
                average_engagement_rate=0.0,
                average_save_rate=0.0,
                data_sources_present=[],
            )

        cta_by_id: dict[str, str] = {}
        for item in items or []:
            intents = sorted(cta_intents(item.post.cta)) or ["none"]
            cta_by_id[item.content_id] = "+".join(intents)

        rows = []
        sources: set[DataSourceType] = set()
        for m in metrics:
            sources.add(m.data_source)
            rows.append(
                {
                    "pillar": m.pillar,
                    "content_format": m.content_format.value,
                    "format_hour": f"{m.content_format.value}@{m.posting_hour}",
                    "target_audience": m.target_audience,
                    "cta_intent": cta_by_id.get(m.content_id, "unknown"),
                    "reach": m.reach,
                    "engagement_rate": compute_engagement_rate(m.likes, m.comments, m.saves, m.shares, m.reach),
                    "save_rate": compute_save_rate(m.saves, m.reach),
                    "share_rate": _rate(m.shares, m.reach),
                    "comment_rate": _rate(m.comments, m.reach),
                    "watch_through": m.watch_through_rate,
                }
            )

        df = pd.DataFrame(rows)
        wtr = df["watch_through"].dropna()
        return AnalyticsSummary(
            total_items=len(df),
            average_reach=round(float(df["reach"].mean()), 2),
            average_engagement_rate=round(float(df["engagement_rate"].mean()), 2),
            average_save_rate=round(float(df["save_rate"].mean()), 2),
            by_pillar=self._group_summary(df, "pillar"),
            by_format=self._group_summary(df, "content_format"),
            by_audience=self._group_summary(df, "target_audience"),
            by_format_hour=self._group_summary(df, "format_hour"),
            by_cta_intent=self._group_summary(df, "cta_intent") if cta_by_id else {},
            average_watch_through=round(float(wtr.mean()), 3) if len(wtr) else None,
            data_sources_present=sorted(sources, key=lambda s: s.value),
        )

    def _group_summary(self, df: pd.DataFrame, column: str) -> dict[str, dict[str, float]]:
        """Aggregate mean rates and sample count by a categorical column."""
        cols = ["reach", "engagement_rate", "save_rate", "share_rate", "comment_rate"]
        grouped = df.groupby(column, as_index=True)[cols].mean()
        counts = df.groupby(column).size()
        result: dict[str, dict[str, float]] = {}
        for key, row in grouped.iterrows():
            result[str(key)] = {
                "avg_reach": round(float(row["reach"]), 2),
                "avg_engagement_rate": round(float(row["engagement_rate"]), 2),
                "avg_save_rate": round(float(row["save_rate"]), 2),
                "avg_share_rate": round(float(row["share_rate"]), 3),
                "avg_comment_rate": round(float(row["comment_rate"]), 3),
                "n": float(counts[key]),
            }
        return result
