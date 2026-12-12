"""Full closed-loop click-through of the HTML UI (offline mode) plus navigation regressions."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, load_settings
from app.core.llm_client import OfflineDemoLLMClient
from app.services.marketing_service import MarketingService
from app.web.main import create_app


def _client(tmp_path: Path) -> tuple[TestClient, MarketingService]:
    base = load_settings()
    settings = Settings(
        gemini_api_key="",
        gemini_model=base.gemini_model,
        database_path=tmp_path / "ui_loop.db",
        brand_path=base.brand_path,
        prompts_dir=base.prompts_dir,
        eval_pass_threshold=base.eval_pass_threshold,
        max_revisions=1,
    )
    svc = MarketingService(settings=settings, llm_client=OfflineDemoLLMClient())
    return TestClient(create_app(settings=settings, service=svc)), svc


def _create(client: TestClient, svc: MarketingService, name: str, days: int = 5) -> str:
    brand = svc.get_brand()
    data: dict[str, object] = {
        "name": name,
        "objective_preset": brand.marketing_objectives[0],
        "duration_days": str(days),
        "start_date": "2026-12-14",
        "audiences": [s.name for s in brand.audience_segments],
        "mode": "offline_demo",
        "mix_reel": "40",
        "mix_carousel": "40",
        "mix_feed_post": "20",
    }
    for idx, p in enumerate(brand.content_pillars):
        data[f"pillar_{idx}"] = str(p.target_share_pct)
    resp = client.post("/campaigns/new", data=data, follow_redirects=False)
    assert resp.status_code == 303, resp.text[:500]
    job_id = resp.headers["location"].rsplit("/", 1)[-1]
    for _ in range(200):
        job, _items = svc.get_job(job_id)
        if job and job.status.value in ("Done", "Done with errors", "Failed"):
            break
        import time

        time.sleep(0.02)
    job, _ = svc.get_job(job_id)
    assert job is not None and job.status.value == "Done"
    return job.campaign_id


def _choose_media_via_ui(client: TestClient, svc: MarketingService, cid: str) -> None:
    """Fill the pool through the HTML forms, then pick media for every post on its chooser page."""
    for i in range(3):
        client.post("/media/add-url", data={"kind": "image", "url": f"https://cdn.example.com/img{i}.jpg", "label": f"Img {i}"})
    client.post("/media/add-url", data={"kind": "video", "url": "https://cdn.example.com/reel.mp4", "label": "Reel"})
    images = [a.asset_id for a in svc.list_media() if a.kind.value == "image"]
    video = next(a.asset_id for a in svc.list_media() if a.kind.value == "video")
    for item in svc.repo.list_content_for_campaign(cid):
        fmt = item.content_format.value
        assert client.get(f"/content/{item.content_id}/media").status_code == 200
        if fmt == "carousel":
            # Carousel order comes from the position inputs, not tick order
            data = {"asset_id": images[:3], f"pos_{images[0]}": "3", f"pos_{images[1]}": "1", f"pos_{images[2]}": "2"}
        else:
            data = {"asset_id": [video if fmt == "reel" else images[0]]}
        resp = client.post(f"/content/{item.content_id}/media", data=data, follow_redirects=False)
        assert "ok=" in resp.headers["location"], resp.headers["location"]
        if fmt == "carousel":
            assert [a.asset_id for a in svc.repo.get_content_media(item.content_id)] == [images[1], images[2], images[0]]


def test_full_loop_through_html(tmp_path: Path) -> None:
    client, svc = _client(tmp_path)
    cid = _create(client, svc, "Loop A")

    campaign = svc.repo.get_campaign(cid)
    assert campaign is not None
    formats = [s.content_format.value for s in campaign.calendar_items]
    assert formats.count("reel") == 2 and formats.count("carousel") == 2 and formats.count("feed_post") == 1

    # Results before publishing: nothing to measure, button disabled, ingest refuses politely
    results_html = client.get(f"/campaigns/{cid}/results").text
    assert "Publish approved items first" in results_html
    resp = client.post(f"/campaigns/{cid}/results/ingest", follow_redirects=False)
    assert "error=" in resp.headers["location"]

    # Improve before results shows the empty state, not fake recommendations
    assert "no results to learn from yet" in client.get(f"/campaigns/{cid}/improve").text

    # Bulk approve everything, publish all (dry run), ingest, improve
    ids = [i.content_id for i in svc.repo.list_content_for_campaign(cid)]
    resp = client.post(f"/campaigns/{cid}/review/bulk-approve", data={"content_ids": ids}, follow_redirects=False)
    assert "Approved+5" in resp.headers["location"]

    # Approved but no media chosen: nothing is sent and the page asks for media
    resp = client.post(f"/campaigns/{cid}/publish-approved", follow_redirects=False)
    assert resp.headers["location"].startswith(f"/campaigns/{cid}/publish") and "error=" in resp.headers["location"]
    assert "Choose media" in client.get(f"/campaigns/{cid}/publish").text
    assert not svc.published_items(cid)

    _choose_media_via_ui(client, svc, cid)
    resp = client.post(f"/campaigns/{cid}/publish-approved", follow_redirects=False)
    assert resp.headers["location"].startswith(f"/campaigns/{cid}/results")

    publish_html = client.get(f"/campaigns/{cid}/publish").text
    assert "media_publish" in publish_html  # the recorded Graph API request plan
    assert "content_publishing_limit" in publish_html
    assert "https://cdn.example.com/img1.jpg" in publish_html  # chosen media appears in the request plan

    client.post(f"/campaigns/{cid}/results/ingest")
    client.post(f"/campaigns/{cid}/results/ingest")  # idempotent
    assert len(svc.repo.list_metrics_for_campaign(cid)) == 5
    assert "By format @ posting hour" in client.get(f"/campaigns/{cid}/results").text

    improve_html = client.get(f"/campaigns/{cid}/improve").text
    assert "Generate next campaign with these changes" in improve_html
    assert svc.repo.get_latest_optimization(cid) is None  # GET is read-only

    # One-click loop closure creates a follow-up campaign linked to its source
    resp = client.post(f"/campaigns/{cid}/next", data={"duration_days": "5"}, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"].startswith("/jobs/")
    children = [c for c in svc.repo.list_campaigns() if c.source_campaign_id == cid]
    assert len(children) == 1
    assert children[0].optimization_context

    # Every page renders
    item_id = ids[0]
    job_id = svc.repo.list_jobs(campaign_id=cid, limit=1)[0].job_id
    for path in [
        "/", "/brand", "/campaigns", "/campaigns/new", f"/campaigns/new?previous_campaign_id={cid}",
        f"/campaigns/{cid}", f"/jobs/{job_id}", f"/campaigns/{cid}/review", f"/content/{item_id}",
        f"/campaigns/{cid}/publish", f"/campaigns/{cid}/results", f"/campaigns/{cid}/improve",
        "/benchmarks", "/settings", "/activity", "/media", "/media?kind=video", f"/content/{item_id}/media",
    ]:
        assert client.get(path).status_code == 200, path


def test_step_bar_links_follow_the_viewed_campaign(tmp_path: Path) -> None:
    """Regression: the step bar used to link to the *latest* campaign even while viewing an older one."""
    client, svc = _client(tmp_path)
    old_cid = _create(client, svc, "Older campaign", days=2)
    new_cid = _create(client, svc, "Newer campaign", days=2)
    assert old_cid != new_cid

    html = client.get(f"/campaigns/{old_cid}/review").text
    step_bar = re.search(r'<ol class="step-bar.*?</ol>', html, re.DOTALL)
    assert step_bar is not None
    assert f"/campaigns/{old_cid}/publish" in step_bar.group(0)
    assert f"/campaigns/{old_cid}/results" in step_bar.group(0)
    assert new_cid not in step_bar.group(0)
    # Future steps are reachable links, not dead labels
    assert f'href="/campaigns/{old_cid}/improve"' in step_bar.group(0)


def test_cannot_approve_content_that_fails_blocking_checks(tmp_path: Path) -> None:
    client, svc = _client(tmp_path)
    cid = _create(client, svc, "Guard campaign", days=1)
    item = svc.repo.list_content_for_campaign(cid)[0]
    # Introduce a banned claim via manual edit -> validation fails
    client.post(
        f"/content/{item.content_id}/edit",
        data={
            "arabic_caption": item.post.arabic_caption,
            "english_caption": "Book now: 50% off the cheapest stay on the Red Sea!",
            "hashtags": " ".join(item.post.hashtags),
            "cta": item.post.cta,
        },
    )
    resp = client.post(f"/content/{item.content_id}/approve", data={}, follow_redirects=False)
    assert "error=" in resp.headers["location"]
    assert "Approval disabled" in client.get(f"/content/{item.content_id}").text
    api = client.post(f"/api/content/{item.content_id}/approve", json={})
    assert api.status_code == 409


def _run_loop_to_results(client: TestClient, svc: MarketingService) -> str:
    cid = _create(client, svc, "Dash A")
    ids = [i.content_id for i in svc.repo.list_content_for_campaign(cid)]
    client.post(f"/campaigns/{cid}/review/bulk-approve", data={"content_ids": ids})
    _choose_media_via_ui(client, svc, cid)
    client.post(f"/campaigns/{cid}/publish-approved")
    client.post(f"/campaigns/{cid}/results/ingest")
    return cid


def test_dashboard_charts_and_campaign_delete(tmp_path: Path) -> None:
    """Dashboard shows winners + charts after a measured loop; delete is two-step and removes everything."""
    client, svc = _client(tmp_path)
    cid = _run_loop_to_results(client, svc)

    dash = client.get("/campaigns")
    assert dash.status_code == 200
    assert "What works best" in dash.text and "Save rate by content pillar" in dash.text
    assert "hbar-fill" in dash.text and "Show as table" in dash.text
    res = client.get(f"/campaigns/{cid}/results")
    assert "Highlights" in res.text and "Save rate per post" in res.text
    api = client.get("/api/dashboard").json()
    assert api["totals"]["measured"] >= 1 and api["campaigns"][0]["save_rate"] is not None

    # GET confirm page never deletes; POST without confirmation redirects back to it
    assert "Delete permanently" in client.get(f"/campaigns/{cid}/delete").text
    r = client.post(f"/campaigns/{cid}/delete", data={}, follow_redirects=False)
    assert r.status_code == 303 and svc.repo.get_campaign(cid) is not None

    r = client.post(f"/campaigns/{cid}/delete", data={"confirmed": "yes"}, follow_redirects=False)
    assert r.status_code == 303
    assert svc.repo.get_campaign(cid) is None
    assert svc.repo.list_content_for_campaign(cid) == []
    assert svc.repo.list_metrics_for_campaign(cid) == []
    assert any(e.event == "campaign_deleted" for e in svc.repo.list_audit_events(limit=10))
    assert client.delete(f"/api/campaigns/{cid}").status_code == 404
