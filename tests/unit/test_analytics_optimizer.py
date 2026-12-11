"""Unit tests for synthetic engagement data, analytics engine, and optimizer."""

from __future__ import annotations

from app.analytics.engine import AnalyticsEngine, compute_engagement_rate, compute_save_rate
from app.analytics.synthetic import SyntheticEngagementGenerator
from app.optimizer.engine import OptimizationEngine
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem, GeneratedPost
from app.schemas.operations import DataSourceType


def _sample_items() -> list[ContentItem]:
    specs = [
        ("Red Sea & Reef Discovery", ContentFormat.REEL, "European Tourists"),
        ("Red Sea & Reef Discovery", ContentFormat.CAROUSEL, "Egyptian Domestic Travelers"),
        ("Golden Hour & Dining", ContentFormat.FEED_POST, "GCC Visitors"),
        ("Relaxed-Luxury Stays & Spa", ContentFormat.FEED_POST, "GCC Visitors"),
    ]
    items: list[ContentItem] = []
    for idx, (pillar, fmt, aud) in enumerate(specs, start=1):
        items.append(
            ContentItem(
                campaign_id="cmp_ana01",
                calendar_item_id=f"cal_{idx}",
                day_number=idx,
                pillar=pillar,
                content_format=fmt,
                post=GeneratedPost(
                    arabic_caption="محتوى تجريبي من البحر الأحمر.",
                    english_caption="Sample Red Sea content.",
                    hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
                    cta="Save this post.",
                    visual_brief="Turquoise water shot.",
                    content_objective="Engage",
                    target_audience=aud,
                ),
            )
        )
    return items


def test_metric_formulas_and_zero_reach() -> None:
    """Verify engagement rate and save rate formulas including zero-denominator safety."""
    assert compute_engagement_rate(likes=50, comments=10, saves=20, shares=20, reach=1000) == 10.0
    assert compute_save_rate(saves=25, reach=1000) == 2.5
    assert compute_engagement_rate(likes=10, comments=0, saves=0, shares=0, reach=0) == 0.0
    assert compute_save_rate(saves=10, reach=0) == 0.0


def test_synthetic_data_reproducibility_and_analytics() -> None:
    """Verify same seed produces identical synthetic dataset and accurate analytics."""
    items = _sample_items()
    gen1 = SyntheticEngagementGenerator(random_state=42)
    gen2 = SyntheticEngagementGenerator(random_state=42)
    m1 = gen1.generate_for_items(items)
    m2 = gen2.generate_for_items(items)

    assert [(x.reach, x.saves, x.likes) for x in m1] == [(x.reach, x.saves, x.likes) for x in m2]
    assert all(x.data_source == DataSourceType.SYNTHETIC for x in m1)

    engine = AnalyticsEngine()
    summary = engine.analyze(m1)
    assert summary.total_items == 4
    assert summary.data_sources_present == [DataSourceType.SYNTHETIC]
    assert "Red Sea & Reef Discovery" in summary.by_pillar
    assert "reel" in summary.by_format

    empty_summary = engine.analyze([])
    assert empty_summary.total_items == 0
    assert empty_summary.average_reach == 0.0


def test_optimizer_recommendations_and_insufficient_samples() -> None:
    """Verify optimizer produces actionable insights and handles insufficient data safely."""
    engine = AnalyticsEngine()
    optimizer = OptimizationEngine(min_samples=2, experimentation_reserve_pct=25)

    empty_rec = optimizer.recommend("cmp_empty", engine.analyze([]))
    assert empty_rec.top_performing_pillar is None
    assert "Insufficient" in empty_rec.action_items[0]

    items = _sample_items()
    metrics = SyntheticEngagementGenerator(random_state=42).generate_for_items(items)
    summary = engine.analyze(metrics)
    rec = optimizer.recommend("cmp_ana01", summary)
    assert rec.top_performing_pillar is not None
    assert rec.experimentation_reserve_pct == 25
    assert len(rec.action_items) >= 3
    assert rec.is_synthetic_basis is True
