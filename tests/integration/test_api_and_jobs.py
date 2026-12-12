"""Integration tests for Phase 1 backend foundation: jobs, hash-bound approval, and JSON API."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, load_settings
from app.core.llm_client import LLMResponse, OfflineDemoLLMClient
from app.schemas.operations import JobItemStatus, JobStatus, PublishingStatus
from app.services.marketing_service import MarketingService
from app.web.main import create_app


def _test_settings(tmp_path: Path) -> Settings:
    base = load_settings()
    return Settings(
        gemini_api_key="",
        gemini_model=base.gemini_model,
        database_path=tmp_path / "phase1.db",
        brand_path=base.brand_path,
        prompts_dir=base.prompts_dir,
        eval_pass_threshold=base.eval_pass_threshold,
        max_revisions=1,
    )


def test_api_campaign_job_approve_and_publish(tmp_path: Path) -> None:
    """Verify full API flow: create job -> poll -> approve -> edit voids approval -> re-approve -> publish."""
    settings = _test_settings(tmp_path)
    svc = MarketingService(settings=settings, llm_client=OfflineDemoLLMClient())
    client = TestClient(create_app(settings=settings, service=svc))

    create_resp = client.post(
        "/api/campaigns",
        json={
            "name": "API Phase 1 Campaign",
            "objective": "Drive saves via bilingual posts",
            "duration_days": 3,
            "mode": "offline_demo",
        },
    )
    assert create_resp.status_code == 202
    data = create_resp.json()
    campaign_id = data["campaign_id"]
    job_id = data["job_id"]

    # Poll until job completes
    job_status = ""
    for _ in range(50):
        poll = client.get(f"/api/jobs/{job_id}")
        assert poll.status_code == 200
        job_status = poll.json()["job"]["status"]
        if job_status in (JobStatus.DONE.value, JobStatus.DONE_WITH_ERRORS.value, JobStatus.FAILED.value):
            break
        time.sleep(0.05)

    assert job_status == JobStatus.DONE.value
    camp_resp = client.get(f"/api/campaigns/{campaign_id}")
    assert camp_resp.status_code == 200
    items = camp_resp.json()["items"]
    assert len(items) == 3
    content_id = items[0]["content_id"]

    # Unapproved publish is blocked
    pub_blocked = client.post(f"/api/content/{content_id}/publish")
    assert pub_blocked.status_code == 200
    assert pub_blocked.json()["status"] == PublishingStatus.BLOCKED.value

    # Approve bound to content hash
    apr = client.post(
        f"/api/content/{content_id}/approve",
        json={"reviewer": "tester", "feedback": "Approved for dry run"},
    )
    assert apr.status_code == 200
    assert len(apr.json()["content_hash"]) == 64

    # Editing content changes hash -> prior approval is void -> publish blocked
    edit = client.post(
        f"/api/content/{content_id}/edit",
        json={
            "arabic_caption": "تم تعديل النص العربي لاختبار البصمة.",
            "english_caption": "Edited English caption to test approval hash invalidation.",
            "hashtags": ["#InstaBayHurghada", "#Hurghada", "#RedSea"],
            "cta": "Save this edited post.",
        },
    )
    assert edit.status_code == 200
    pub_mismatch = client.post(f"/api/content/{content_id}/publish")
    assert pub_mismatch.status_code == 200
    assert pub_mismatch.json()["status"] == PublishingStatus.BLOCKED.value
    assert "hash mismatch" in (pub_mismatch.json()["error_message"] or "").lower()

    # Re-approve: still blocked until media is chosen from the pool
    assert client.post(f"/api/content/{content_id}/approve", json={"reviewer": "tester"}).status_code == 200
    pub_no_media = client.post(f"/api/content/{content_id}/publish")
    assert pub_no_media.json()["status"] == PublishingStatus.BLOCKED.value
    assert "media" in (pub_no_media.json()["error_message"] or "").lower()

    # Build a pool via the API and choose media that fits the item's format
    fmt = items[0]["content_format"]
    img_ids = [
        client.post("/api/media", json={"kind": "image", "url": f"https://cdn.example.com/p{i}.jpg"}).json()["asset_id"]
        for i in range(2)
    ]
    vid_id = client.post("/api/media", json={"kind": "video", "url": "https://cdn.example.com/r.mp4"}).json()["asset_id"]
    assert client.post("/api/media", json={"kind": "image", "url": "not-a-url"}).status_code == 422
    assert len(client.get("/api/media").json()) == 3
    wrong = [img_ids[0]] if fmt == "reel" else [vid_id]
    assert client.put(f"/api/content/{content_id}/media", json={"asset_ids": wrong}).status_code == 422
    chosen = {"reel": [vid_id], "carousel": img_ids, "feed_post": [img_ids[0]]}[fmt]
    sel = client.put(f"/api/content/{content_id}/media", json={"asset_ids": chosen})
    assert sel.status_code == 200 and [a["asset_id"] for a in sel.json()] == chosen

    pub_ok = client.post(f"/api/content/{content_id}/publish")
    assert pub_ok.status_code == 200
    assert pub_ok.json()["status"] == PublishingStatus.PUBLISHED.value

    # Audit log has recorded events
    audit = client.get("/api/audit")
    assert audit.status_code == 200
    events = {e["event"] for e in audit.json()}
    assert "campaign_job_created" in events
    assert "content_approved" in events
    assert "content_edited" in events
    assert "publish_attempt" in events


def test_job_slot_failure_retry_and_stale_recovery(tmp_path: Path) -> None:
    """Verify single slot failure does not fail entire job, retry fixes it, and stale jobs recover."""
    settings = _test_settings(tmp_path)

    class FlakyOnceClient(OfflineDemoLLMClient):
        def __init__(self) -> None:
            self.failed_once = False

        def generate_json(self, prompt: str, task_type: str = "generic") -> LLMResponse:
            if task_type == "post" and not self.failed_once:
                self.failed_once = True
                raise RuntimeError("Transient slot error")
            return super().generate_json(prompt, task_type)

    svc = MarketingService(settings=settings, llm_client=FlakyOnceClient())
    _, job = svc.create_campaign_job(
        name="Flaky Job Campaign",
        objective="Test retry behavior",
        duration_days=3,
        run_async=False,
    )
    job_after, slot_items = svc.get_job(job.job_id)
    assert job_after is not None
    assert job_after.status == JobStatus.DONE_WITH_ERRORS
    assert job_after.failed == 1
    assert any(si.status == JobItemStatus.FAILED for si in slot_items)

    # Retry failed slot
    retried = svc.retry_failed_items(job.job_id, run_async=False)
    assert retried is not None
    assert retried.status == JobStatus.DONE
    assert retried.failed == 0

    # Simulate stale running job left over on server restart
    retried.status = JobStatus.RUNNING
    svc.repo.save_job(retried)
    svc2 = MarketingService(settings=settings, llm_client=OfflineDemoLLMClient())
    recovered, _ = svc2.get_job(job.job_id)
    assert recovered is not None
    assert recovered.status == JobStatus.FAILED
    assert "server restarted" in recovered.error.lower()
