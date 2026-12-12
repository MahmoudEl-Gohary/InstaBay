"""Unit tests for Phase 1 UI helpers: status badges, event humanizer, and relative timestamps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.web.ui_helpers import humanize_event, status_badge_class, time_ago


def test_status_badge_class_mapping() -> None:
    """Verify every status in the fixed vocabulary maps to the expected badge class."""
    assert status_badge_class("Ready for review") == "badge-warn"
    assert status_badge_class("Validation failed") == "badge-bad"
    assert status_badge_class("Approved") == "badge-ok"
    assert status_badge_class("Rejected") == "badge-bad"
    assert status_badge_class("Published (dry run)") == "badge-info"
    assert status_badge_class("Queued") == "badge-muted"
    assert status_badge_class("Running") == "badge-info"
    assert status_badge_class("Done") == "badge-ok"
    assert status_badge_class("Done with errors") == "badge-warn"
    assert status_badge_class("Failed") == "badge-bad"
    assert status_badge_class("Cancelled") == "badge-muted"
    assert status_badge_class("Unknown status") == "badge-muted"


def test_humanize_event_handles_malformed_json() -> None:
    """Verify humanize_event produces readable strings and never raises on bad JSON."""
    assert "Approved content" in humanize_event(
        {"event": "content_approved", "entity_type": "content", "entity_id": "cnt_1", "detail_json": "{bad"}
    )
    assert "Published cnt_2" in humanize_event(
        {"event": "publish_attempt", "entity_type": "content", "entity_id": "cnt_2", "detail_json": '{"status":"published"}'}
    )


def test_time_ago_buckets() -> None:
    """Verify relative time formatting buckets."""
    now = datetime.now(timezone.utc)
    assert time_ago(now.isoformat()) == "just now"
    assert time_ago((now - timedelta(minutes=5)).isoformat()) == "5 min ago"
    assert time_ago((now - timedelta(hours=3)).isoformat()) == "3 h ago"
    old = (now - timedelta(days=5)).strftime("%Y-%m-%d")
    assert time_ago((now - timedelta(days=5)).isoformat()) == old
    assert time_ago("") == "-"
