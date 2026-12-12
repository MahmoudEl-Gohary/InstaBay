"""Tests for Phase 7 UI polish: visual hierarchy, badges, progressive disclosure, and mobile-safe markup."""

from __future__ import annotations

import re
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, load_settings
from app.core.llm_client import OfflineDemoLLMClient
from app.services.marketing_service import MarketingService
from app.web.main import create_app
from app.web.ui_helpers import humanize_event, status_badge_class, time_ago


def _client(tmp_path: Path) -> TestClient:
    base = load_settings()
    settings = Settings(
        gemini_api_key="",
        gemini_model=base.gemini_model,
        database_path=tmp_path / "polish.db",
        brand_path=base.brand_path,
        prompts_dir=base.prompts_dir,
        eval_pass_threshold=base.eval_pass_threshold,
        max_revisions=1,
    )
    svc = MarketingService(settings=settings, llm_client=OfflineDemoLLMClient())
    return TestClient(create_app(settings=settings, service=svc))


def test_core_pages_have_stepper_and_status_line(tmp_path: Path) -> None:
    """Every core page must render step-bar and status-line."""
    client = _client(tmp_path)
    for path in ["/", "/brand", "/campaigns", "/campaigns/new", "/benchmarks", "/settings", "/activity"]:
        resp = client.get(path)
        assert resp.status_code == 200
        assert "step-bar" in resp.text
        assert 'class="status-line"' in resp.text


def test_new_campaign_progressive_disclosure_and_fields(tmp_path: Path) -> None:
    """Verify /campaigns/new collapses advanced options while preserving required field names."""
    client = _client(tmp_path)
    html = client.get("/campaigns/new").text
    assert "<details" in html
    assert 'name="pillar_0"' in html
    assert 'name="audiences"' in html
    assert "What will happen" in html


def test_review_queue_item_and_job_partial_polish(tmp_path: Path) -> None:
    """Verify review item, review queue, and job partial meet UI polish requirements."""
    client = _client(tmp_path)
    resp = client.post(
        "/campaigns/new",
        data={
            "name": "Polish Test",
            "objective_preset": "Grow saves through practical Red Sea guides",
            "duration_days": "3",
            "start_date": "2026-12-12",
            "audiences": ["Egyptian Domestic Travelers"],
            "pillar_0": "30",
            "pillar_1": "25",
            "pillar_2": "25",
            "pillar_3": "20",
            "mode": "offline_demo",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    job_id = resp.headers["location"].split("/")[-1]

    partial_html = ""
    for _ in range(50):
        partial_html = client.get(f"/jobs/{job_id}/partial").text
        if "Done" in partial_html:
            break
        time.sleep(0.05)

    assert "Done" in partial_html
    assert "<progress" in partial_html

    cid = client.get("/api/campaigns").json()[0]["campaign_id"]
    queue_html = client.get(f"/campaigns/{cid}/review").text
    assert 'class="badge' in queue_html
    # Offline demo banner may appear above table, but visible table cell text should use n/a badge
    td_matches = re.findall(r"<td[^>]*>(.*?)</td>", queue_html, re.DOTALL)
    assert td_matches
    for td in td_matches:
        visible = re.sub(r"<[^>]+>", "", td).strip()
        assert "Offline demo, not evaluated" not in visible

    item_id = client.get(f"/api/campaigns/{cid}").json()["items"][0]["content_id"]
    item_html = client.get(f"/content/{item_id}").text
    assert 'class="badge' in item_html
    assert "action-bar" in item_html
    assert "Meta panel" in item_html
    assert "History panel" in item_html
    assert 'dir="rtl"' in item_html
    assert f'/content/{item_id}/approve' in item_html


def test_ui_helpers_resilience() -> None:
    """Verify ui_helpers handle unknown/garbage inputs safely."""
    assert status_badge_class("Approved") == "badge-ok"
    assert status_badge_class("NotARealStatus") == "badge-muted"
    assert humanize_event({"event": "weird_event", "detail_json": "not-json"})
    assert time_ago("invalid-date") == "invalid-da"
