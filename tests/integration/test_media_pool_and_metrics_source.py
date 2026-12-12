"""Media pool (per-post image/video choice) and the live-vs-synthetic results source."""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.analytics.meta_insights import MetaInsightsClient
from app.approval.manager import ApprovalManager
from app.core.config import Settings, load_settings
from app.core.hashing import compute_content_hash
from app.core.llm_client import OfflineDemoLLMClient
from app.publishing.meta_graph import MetaGraphPublisher
from app.publishing.mock_instagram import MockInstagramPublisher
from app.schemas.campaign import Campaign, ContentFormat
from app.schemas.content import ContentItem, ContentStatus, GeneratedPost
from app.schemas.media import MediaAsset, MediaKind, MediaSource
from app.schemas.operations import (
    ApprovalStatus,
    DataSourceType,
    EngagementMetrics,
    PublishingResult,
    PublishingStatus,
)
from app.services.marketing_service import MarketingService, MediaError
from app.storage.repository import MarketingRepository
from app.web.main import create_app

IG_USER = "17841400000000001"


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    base = load_settings()
    s = Settings(
        gemini_api_key="",
        gemini_model=base.gemini_model,
        database_path=tmp_path / "media.db",
        brand_path=base.brand_path,
        prompts_dir=base.prompts_dir,
        eval_pass_threshold=base.eval_pass_threshold,
        max_revisions=1,
        media_dir=tmp_path / "media",
    )
    return replace(s, **overrides)  # type: ignore[arg-type]


def _seed_item(repo: MarketingRepository, fmt: ContentFormat, day: int = 1) -> ContentItem:
    camp = Campaign(name="Media Test", objective="Test media pool", target_audience="All Segments")
    repo.save_campaign(camp)
    item = ContentItem(
        campaign_id=camp.campaign_id,
        calendar_item_id=f"cal_{day}",
        day_number=day,
        pillar="Red Sea & Reef Discovery",
        content_format=fmt,
        status=ContentStatus.PENDING_APPROVAL,
        scheduled_at="2026-12-14 19:30 EET",
        post=GeneratedPost(
            arabic_caption="غروب الشمس على البحر الأحمر في الغردقة.",
            english_caption="Sunset over the Red Sea in Hurghada.",
            hashtags=["#InstaBayHurghada", "#Hurghada", "#RedSea"],
            cta="Save this for your trip.",
            visual_brief="Golden-hour marina wide shot.",
            content_objective="Saves",
            target_audience="European Tourists",
        ),
    )
    item.content_hash = compute_content_hash(item)
    repo.save_content_item(item)
    ApprovalManager(repo).record_decision(item.content_id, ApprovalStatus.APPROVED)
    return item


def _image(repo: MarketingRepository, name: str) -> MediaAsset:
    asset = MediaAsset(kind=MediaKind.IMAGE, url=f"https://cdn.example.com/{name}.jpg")
    repo.save_media_asset(asset)
    return asset


# --------------------------------------------------------------------------- publishing with chosen media


def test_live_carousel_sends_chosen_images_in_order(tmp_path: Path) -> None:
    repo = MarketingRepository(tmp_path / "m.db")
    item = _seed_item(repo, ContentFormat.CAROUSEL)
    imgs = [_image(repo, f"slide{i}") for i in range(3)]
    repo.set_content_media(item.content_id, [imgs[2].asset_id, imgs[0].asset_id, imgs[1].asset_id])

    sent: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "content_publishing_limit" in url:
            return httpx.Response(200, json={"data": [{"quota_usage": 0, "config": {"quota_total": 50}}]})
        if url.endswith(f"/{IG_USER}/media"):
            form = dict(httpx.QueryParams(request.content.decode()))
            sent.append(form)
            return httpx.Response(200, json={"id": f"c{len(sent)}"})
        if url.endswith(f"/{IG_USER}/media_publish"):
            return httpx.Response(200, json={"id": "17900000000000123"})
        return httpx.Response(404, json={})

    pub = MetaGraphPublisher(
        repo, access_token="tok", ig_user_id=IG_USER, http_client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    res = pub.publish(item.content_id)
    assert res.status == PublishingStatus.PUBLISHED, res.error_message
    children = [f["image_url"] for f in sent if f.get("is_carousel_item") == "true"]
    assert children == [imgs[2].url, imgs[0].url, imgs[1].url]
    parent = next(f for f in sent if f.get("media_type") == "CAROUSEL")
    assert parent["children"] == "c1,c2,c3"
    # The recorded plan matches what was sent
    assert [c["params"]["image_url"] for c in res.request_plan if c["step"].startswith("1_create_child")] == children


def test_live_upload_needs_public_base_url(tmp_path: Path) -> None:
    repo = MarketingRepository(tmp_path / "m.db")
    item = _seed_item(repo, ContentFormat.FEED_POST)
    upload = MediaAsset(kind=MediaKind.IMAGE, source=MediaSource.UPLOAD, filename="med_x.jpg")
    repo.save_media_asset(upload)
    repo.set_content_media(item.content_id, [upload.asset_id])

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "content_publishing_limit" in str(request.url):
            return httpx.Response(200, json={"data": []})
        if str(request.url).endswith("/media"):
            return httpx.Response(200, json={"id": "c1"})
        return httpx.Response(200, json={"id": "17900000000000999"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    blocked = MetaGraphPublisher(repo, access_token="tok", ig_user_id=IG_USER, http_client=http).publish(item.content_id)
    assert blocked.status == PublishingStatus.BLOCKED
    assert "PUBLIC_BASE_URL" in (blocked.error_message or "")
    assert calls == []  # nothing was sent to Meta

    # Dry run does not need the file to be public: it sends nothing
    assert MockInstagramPublisher(repo).publish(item.content_id).status == PublishingStatus.PUBLISHED


def test_live_upload_resolves_through_public_base_url(tmp_path: Path) -> None:
    repo = MarketingRepository(tmp_path / "m.db")
    item = _seed_item(repo, ContentFormat.FEED_POST)
    upload = MediaAsset(kind=MediaKind.IMAGE, source=MediaSource.UPLOAD, filename="med_y.jpg")
    repo.save_media_asset(upload)
    repo.set_content_media(item.content_id, [upload.asset_id])
    sent: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "content_publishing_limit" in str(request.url):
            return httpx.Response(200, json={"data": []})
        if str(request.url).endswith("/media"):
            sent.append(dict(httpx.QueryParams(request.content.decode())))
            return httpx.Response(200, json={"id": "c1"})
        return httpx.Response(200, json={"id": "17900000000000777"})

    pub = MetaGraphPublisher(
        repo, access_token="tok", ig_user_id=IG_USER, public_base_url="https://insta.example.org",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert pub.publish(item.content_id).status == PublishingStatus.PUBLISHED
    assert sent[0]["image_url"] == "https://insta.example.org/media-files/med_y.jpg"


def test_meta_error_message_is_surfaced_without_token(tmp_path: Path) -> None:
    repo = MarketingRepository(tmp_path / "m.db")
    item = _seed_item(repo, ContentFormat.FEED_POST)
    repo.set_content_media(item.content_id, [_image(repo, "broken").asset_id])

    def handler(request: httpx.Request) -> httpx.Response:
        if "content_publishing_limit" in str(request.url):
            return httpx.Response(200, json={"data": []})
        return httpx.Response(400, json={"error": {"message": "Media download has failed. secret_tok_123"}})

    pub = MetaGraphPublisher(
        repo, access_token="secret_tok_123", ig_user_id=IG_USER,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    res = pub.publish(item.content_id)
    assert res.status == PublishingStatus.FAILED
    assert "Media download has failed" in (res.error_message or "")
    assert "secret_tok_123" not in (res.error_message or "")


# --------------------------------------------------------------------------- service rules


def test_selection_rules_and_lock_after_publish(tmp_path: Path) -> None:
    svc = MarketingService(_settings(tmp_path), llm_client=OfflineDemoLLMClient())
    reel = _seed_item(svc.repo, ContentFormat.REEL, day=1)
    carousel = _seed_item(svc.repo, ContentFormat.CAROUSEL, day=2)
    img = svc.add_media_url(MediaKind.IMAGE, "https://cdn.example.com/a.jpg")
    img2 = svc.add_media_url(MediaKind.IMAGE, "https://cdn.example.com/b.jpg")
    vid = svc.add_media_url(MediaKind.VIDEO, "https://cdn.example.com/r.mp4")

    with pytest.raises(MediaError, match="already in the media pool"):
        svc.add_media_url(MediaKind.IMAGE, "https://cdn.example.com/a.jpg")
    with pytest.raises(MediaError, match="only accepts videos"):
        svc.set_content_media(reel.content_id, [img.asset_id])
    with pytest.raises(MediaError, match="needs 2"):
        svc.set_content_media(carousel.content_id, [img.asset_id])

    svc.set_content_media(carousel.content_id, [img2.asset_id, img.asset_id])
    svc.set_content_media(reel.content_id, [vid.asset_id])
    assert svc.publish_item(reel.content_id).status == PublishingStatus.PUBLISHED
    with pytest.raises(MediaError, match="already published"):
        svc.set_content_media(reel.content_id, [vid.asset_id])

    # Deleting a pool asset drops it from unpublished selections -> gate blocks again
    svc.delete_media(img.asset_id)
    assert [a.asset_id for a in svc.repo.get_content_media(carousel.content_id)] == [img2.asset_id]
    assert svc.publish_item(carousel.content_id).status == PublishingStatus.BLOCKED


def test_legacy_env_urls_are_imported_into_pool_once(tmp_path: Path) -> None:
    settings = _settings(tmp_path, meta_image_url="https://cdn.example.com/legacy.jpg")
    svc = MarketingService(settings, llm_client=OfflineDemoLLMClient())
    assert [a.url for a in svc.list_media()] == ["https://cdn.example.com/legacy.jpg"]
    svc.delete_media(svc.list_media()[0].asset_id)
    assert MarketingService(settings, llm_client=OfflineDemoLLMClient()).list_media() == []  # not re-imported


def test_upload_through_html_is_stored_served_and_deletable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    svc = MarketingService(settings, llm_client=OfflineDemoLLMClient())
    client = TestClient(create_app(settings=settings, service=svc))
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64

    resp = client.post(
        "/media/upload",
        files=[("files", ("sunset.jpeg", io.BytesIO(jpeg), "image/jpeg")), ("files", ("logo.png", io.BytesIO(b"png"), "image/png"))],
        follow_redirects=False,
    )
    loc = resp.headers["location"]
    assert "Uploaded+1" in loc and "logo.png" in loc  # png rejected, jpeg kept
    [asset] = svc.list_media()
    assert asset.kind == MediaKind.IMAGE and asset.source == MediaSource.UPLOAD and asset.label == "sunset"
    assert (settings.media_dir / asset.filename).read_bytes() == jpeg
    assert client.get(f"/media-files/{asset.filename}").content == jpeg
    assert asset.filename in client.get("/media").text

    client.post(f"/media/{asset.asset_id}/delete")
    assert svc.list_media() == [] and not (settings.media_dir / asset.filename).exists()


# --------------------------------------------------------------------------- results source


def _publish(svc: MarketingService, item: ContentItem, live: bool) -> None:
    svc.repo.save_publishing_result(
        PublishingResult(
            content_id=item.content_id,
            status=PublishingStatus.PUBLISHED,
            media_id="17900000000000111" if live else "ig_dryrun_x",
            is_mock=not live,
        )
    )


def _fake_insights(self: MetaInsightsClient, **kw: object) -> EngagementMetrics:
    return EngagementMetrics(
        content_id=str(kw["content_id"]), campaign_id=str(kw["campaign_id"]), pillar=str(kw["pillar"]),
        content_format=kw["content_format"], target_audience=str(kw["target_audience"]),  # type: ignore[arg-type]
        reach=1000, likes=50, comments=5, saves=40, shares=10, data_source=DataSourceType.REAL,
    )


def test_results_source_live_vs_synthetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = MarketingService(
        _settings(tmp_path, meta_access_token="tok", ig_user_id=IG_USER), llm_client=OfflineDemoLLMClient()
    )
    live_item = _seed_item(svc.repo, ContentFormat.FEED_POST, day=1)
    dry_item = svc.repo.get_content_item(live_item.content_id)
    assert dry_item is not None
    dry_item = dry_item.model_copy(update={"content_id": "cnt_dry0001", "calendar_item_id": "cal_2", "day_number": 2})
    svc.repo.save_content_item(dry_item)
    _publish(svc, live_item, live=True)
    _publish(svc, dry_item, live=False)
    cid = live_item.campaign_id
    monkeypatch.setattr(MetaInsightsClient, "fetch_media_metrics", _fake_insights)

    # Synthetic: every published post is simulated, including the live one
    rep = svc.ingest_metrics_report(cid, source="synthetic")
    assert rep.synthetic_count == 2 and rep.real_count == 0

    # Live: only the live post, and its synthetic row is replaced (never both for one post)
    rep = svc.ingest_metrics_report(cid, source="live")
    assert rep.real_count == 1 and rep.synthetic_count == 0 and rep.skipped_not_live == 1
    by_item = {(m.content_id, m.data_source) for m in svc.repo.list_metrics_for_campaign(cid)}
    assert by_item == {(live_item.content_id, DataSourceType.REAL), (dry_item.content_id, DataSourceType.SYNTHETIC)}
    real = next(m for m in svc.repo.list_metrics_for_campaign(cid) if m.data_source == DataSourceType.REAL)
    assert real.posting_hour == "19"

    # Back to synthetic replaces the live row again
    svc.ingest_metrics_report(cid, source="synthetic")
    assert {m.data_source for m in svc.repo.list_metrics_for_campaign(cid)} == {DataSourceType.SYNTHETIC}
    assert len(svc.repo.list_metrics_for_campaign(cid)) == 2


def test_results_live_source_without_credentials_or_live_posts(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    svc = MarketingService(settings, llm_client=OfflineDemoLLMClient())
    item = _seed_item(svc.repo, ContentFormat.FEED_POST)
    _publish(svc, item, live=False)
    rep = svc.ingest_metrics_report(item.campaign_id, source="live")
    assert rep.metrics == [] and "META_ACCESS_TOKEN" in rep.error

    client = TestClient(create_app(settings=settings, service=svc))
    html = client.get(f"/campaigns/{item.campaign_id}/results").text
    assert "Pull live Instagram Insights" in html and "Generate synthetic metrics" in html
    resp = client.post(f"/campaigns/{item.campaign_id}/results/ingest", data={"source": "live"}, follow_redirects=False)
    assert "error=" in resp.headers["location"]
    resp = client.post(f"/campaigns/{item.campaign_id}/results/ingest", data={"source": "synthetic"}, follow_redirects=False)
    assert "synthetic" in resp.headers["location"] and len(svc.repo.list_metrics_for_campaign(item.campaign_id)) == 1
    api = client.post(f"/api/campaigns/{item.campaign_id}/metrics/ingest?source=bogus")
    assert api.status_code == 422
