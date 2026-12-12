"""Unit and smoke tests for the FastAPI Jinja2 + HTMX UI and benchmark suite."""

from __future__ import annotations

import re
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import PROJECT_ROOT, Settings, load_settings
from app.core.llm_client import OfflineDemoLLMClient
from app.services.marketing_service import MarketingService
from app.web.main import create_app
from benchmarks.run_benchmark import run_benchmark


def _make_client(tmp_path: Path) -> TestClient:
    base = load_settings()
    settings = Settings(
        gemini_api_key="",
        gemini_model=base.gemini_model,
        database_path=tmp_path / "ui.db",
        brand_path=base.brand_path,
        prompts_dir=base.prompts_dir,
        eval_pass_threshold=base.eval_pass_threshold,
        max_revisions=1,
    )
    svc = MarketingService(settings=settings, llm_client=OfflineDemoLLMClient())
    return TestClient(create_app(settings=settings, service=svc))


def test_css_has_no_animations_or_transitions() -> None:
    """Verify stylesheet complies with section 2 (no transition/animation/@keyframes)."""
    css = (PROJECT_ROOT / "app" / "web" / "static" / "style.css").read_text(encoding="utf-8")
    assert re.search(r"transition|animation|@keyframes", css, re.IGNORECASE) is None


def test_all_core_html_pages_render_without_js(tmp_path: Path) -> None:
    """Verify full HTML user journey works via standard GET/POST forms."""
    client = _make_client(tmp_path)

    for path in ["/", "/brand", "/campaigns", "/campaigns/new", "/benchmarks", "/settings", "/activity"]:
        resp = client.get(path)
        assert resp.status_code == 200, f"Failed GET {path}"
        assert "step-bar" in resp.text

    # Create campaign via HTML form -> redirects to /jobs/{id}
    post_resp = client.post(
        "/campaigns/new",
        data={
            "name": "UI Form Campaign",
            "objective_preset": "Grow saves through practical Red Sea guides",
            "duration_days": "3",
            "start_date": "2026-12-12",
            "audiences": ["Egyptian Domestic Travelers", "GCC Visitors", "European Tourists"],
            "pillar_0": "30",
            "pillar_1": "25",
            "pillar_2": "25",
            "pillar_3": "20",
            "mode": "offline_demo",
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 303
    job_url = post_resp.headers["location"]
    assert job_url.startswith("/jobs/")
    job_id = job_url.split("/")[-1]

    # Wait briefly for background job thread
    for _ in range(50):
        partial = client.get(f"/jobs/{job_id}/partial")
        assert partial.status_code == 200
        if "Done" in partial.text:
            break
        time.sleep(0.05)

    assert client.get(job_url).status_code == 200

    # Visit campaign pages
    campaigns = client.get("/api/campaigns").json()
    cid = campaigns[0]["campaign_id"]
    for path in [
        f"/campaigns/{cid}",
        f"/campaigns/{cid}/review",
        f"/campaigns/{cid}/publish",
        f"/campaigns/{cid}/results",
        f"/campaigns/{cid}/improve",
    ]:
        assert client.get(path).status_code == 200, f"Failed GET {path}"

    # Review item page shows all required panels without tabs
    item_id = client.get(f"/api/campaigns/{cid}").json()["items"][0]["content_id"]
    item_html = client.get(f"/content/{item_id}").text
    assert 'dir="rtl"' in item_html
    assert "Deterministic checks" in item_html
    assert "Meta panel" in item_html
    assert "History panel" in item_html

    # 404 returns styled error page
    assert client.get("/campaigns/nonexistent").status_code == 404


def test_benchmark_reproducibility(tmp_path: Path) -> None:
    """Verify benchmark runs cleanly and produces identical simulated uplift across runs."""
    r1 = run_benchmark(output_dir=tmp_path / "run1", force_offline=True)
    r2 = run_benchmark(output_dir=tmp_path / "run2", force_offline=True)
    assert r1["llm_mode"] == "offline_demo"
    assert r1["content_loop"] == r2["content_loop"]
    assert r1["policy_simulation"] == r2["policy_simulation"]
    assert r1["brand_consistency"] is None  # offline never fakes judge scores
    assert (tmp_path / "run1" / "results.md").exists()
    assert (tmp_path / "run1" / "results.json").exists()
