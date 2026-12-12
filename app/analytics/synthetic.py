"""Synthetic engagement source: runs published items through the content-aware simulator."""

from __future__ import annotations

from app.analytics.simulator import EngagementSimulator
from app.schemas.content import ContentItem
from app.schemas.operations import EngagementMetrics


class SyntheticEngagementGenerator:
    """Generates reproducible simulated metrics, tagged `DataSourceType.SYNTHETIC`.

    Metric IDs are stable per content item, so re-ingesting updates rather than duplicates rows.
    """

    def __init__(self, random_state: int = 42, simulator: EngagementSimulator | None = None) -> None:
        self._random_state = random_state
        self._simulator = simulator or EngagementSimulator()

    def generate_for_items(self, items: list[ContentItem]) -> list[EngagementMetrics]:
        """Simulate metrics for each given item (callers pass only published items)."""
        return [self._simulator.simulate(item, seed=self._random_state) for item in items]
