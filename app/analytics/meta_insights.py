"""Instagram Graph API insights client for live media metrics."""

from __future__ import annotations

import httpx

from app.publishing.meta_graph import raise_for_graph_error
from app.schemas.campaign import ContentFormat
from app.schemas.operations import DataSourceType, EngagementMetrics


class MetaInsightsClient:
    """Fetches organic media insights via GET /{ig-media-id}/insights."""

    def __init__(
        self,
        access_token: str,
        graph_version: str = "v21.0",
        http_client: httpx.Client | None = None,
    ) -> None:
        self._access_token = access_token.strip()
        self._graph_version = graph_version.strip() or "v21.0"
        self._http = http_client or httpx.Client(timeout=30.0)

    def fetch_media_metrics(
        self,
        media_id: str,
        content_id: str,
        campaign_id: str,
        pillar: str,
        content_format: ContentFormat,
        target_audience: str,
        declared_duration_seconds: int | None = None,
    ) -> EngagementMetrics:
        """Query Instagram Insights for a published media ID.

        Note:
            Uses `views` (replacing deprecated `impressions`/`plays`).
            `watch_through_rate` is not a native Meta metric; if `ig_reels_avg_watch_time`
            and `declared_duration_seconds` are available, it is derived as
            `min(1.0, avg_watch_seconds / declared_duration_seconds)`.
        """
        if not self._access_token:
            raise ValueError("META_ACCESS_TOKEN is required for MetaInsightsClient.")

        metrics_param = "views,reach,saved,shares,likes,comments"
        if content_format == ContentFormat.REEL:
            metrics_param += ",ig_reels_avg_watch_time"

        url = f"https://graph.facebook.com/{self._graph_version}/{media_id}/insights"
        resp = self._http.get(
            url,
            params={"metric": metrics_param, "access_token": self._access_token},
        )
        raise_for_graph_error(resp)

        parsed: dict[str, float] = {}
        for item in resp.json().get("data", []):
            name = str(item.get("name", ""))
            values = item.get("values", [])
            if values:
                parsed[name] = float(values[0].get("value", 0) or 0)

        watch_through: float | None = None
        if (
            content_format == ContentFormat.REEL
            and "ig_reels_avg_watch_time" in parsed
            and declared_duration_seconds
            and declared_duration_seconds > 0
        ):
            # ig_reels_avg_watch_time is returned in milliseconds
            avg_sec = parsed["ig_reels_avg_watch_time"] / 1000.0
            watch_through = round(min(1.0, max(0.0, avg_sec / declared_duration_seconds)), 3)

        return EngagementMetrics(
            content_id=content_id,
            campaign_id=campaign_id,
            pillar=pillar,
            content_format=content_format,
            target_audience=target_audience,
            reach=int(parsed.get("reach", 0)),
            likes=int(parsed.get("likes", 0)),
            comments=int(parsed.get("comments", 0)),
            saves=int(parsed.get("saved", 0)),
            shares=int(parsed.get("shares", 0)),
            views=int(parsed.get("views", 0)),
            watch_through_rate=watch_through,
            data_source=DataSourceType.REAL,
        )
