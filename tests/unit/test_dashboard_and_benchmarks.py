"""Unit tests for dashboard data helpers and reproducible benchmark suite."""

from __future__ import annotations

from pathlib import Path

from app.schemas.campaign import Campaign, ContentCalendarItem, ContentFormat
from app.ui.dashboard import build_calendar_dataframe
from benchmarks.run_benchmark import run_benchmark


def test_build_calendar_dataframe() -> None:
    """Verify calendar DataFrame formatting for Streamlit display."""
    campaign = Campaign(
        name="UI Test",
        objective="Test UI table",
        target_audience="All Segments",
        calendar_items=[
            ContentCalendarItem(
                day_number=1,
                pillar="Red Sea & Reef Discovery",
                content_format=ContentFormat.REEL,
                target_audience="European Tourists",
                marketing_objective="Drive saves",
                content_idea="Morning house reef snorkeling guide from the jetty",
                suggested_cta="Save for your trip",
                suggested_posting_time="12:30 EET",
            )
        ],
    )
    df = build_calendar_dataframe(campaign)
    assert len(df) == 1
    assert list(df.columns) == [
        "Day",
        "Pillar",
        "Format",
        "Audience",
        "Objective",
        "Content Idea",
        "Suggested CTA",
        "Posting Time",
    ]


def test_benchmark_reproducibility(tmp_path: Path) -> None:
    """Verify benchmark runs cleanly and produces identical simulated uplift across runs."""
    r1 = run_benchmark(output_dir=tmp_path / "run1", force_offline=True)
    r2 = run_benchmark(output_dir=tmp_path / "run2", force_offline=True)
    assert r1["is_uplift_simulated"] is True
    assert r1["baseline_save_rate_pct"] == r2["baseline_save_rate_pct"]
    assert r1["optimized_save_rate_pct"] == r2["optimized_save_rate_pct"]
    assert (tmp_path / "run1" / "results.md").exists()
    assert (tmp_path / "run1" / "results.json").exists()
