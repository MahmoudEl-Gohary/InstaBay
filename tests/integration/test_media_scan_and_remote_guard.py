"""Folder scan into the media pool, and the guard that keeps the console private behind a tunnel."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, load_settings
from app.core.llm_client import OfflineDemoLLMClient
from app.media.pool import preview_url, public_url
from app.schemas.media import MediaKind, MediaSource
from app.services.marketing_service import MarketingService
from app.web.main import SERVED_BY_HEADER, create_app


def _service(tmp_path: Path, **overrides: object) -> MarketingService:
    base = load_settings()
    settings = Settings(
        gemini_api_key="",
        gemini_model=base.gemini_model,
        database_path=tmp_path / "scan.db",
        brand_path=base.brand_path,
        prompts_dir=base.prompts_dir,
        eval_pass_threshold=base.eval_pass_threshold,
        max_revisions=1,
        media_dir=tmp_path / "media",
    )
    settings = replace(settings, **overrides)  # type: ignore[arg-type]
    return MarketingService(settings=settings, llm_client=OfflineDemoLLMClient())


def _write(path: Path, data: bytes = b"\xff\xd8\xff fake jpeg") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_scan_registers_files_in_place_with_folder_tags(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    media = svc.settings.media_dir
    _write(media / "sunset_marina.jpg")
    _write(media / "reef" / "turtle swim.JPEG")
    _write(media / "reels" / "spa-tour.mp4", b"video")
    _write(media / "notes.txt", b"ignore me")
    _write(media / ".hidden" / "x.jpg")
    _write(media / "empty.jpg", b"")

    report = svc.scan_media_dir()
    by_file = {a.filename: a for a in report.added}
    assert set(by_file) == {"sunset_marina.jpg", "reef/turtle swim.JPEG", "reels/spa-tour.mp4"}
    assert by_file["reef/turtle swim.JPEG"].tags == ["reef"] and by_file["reef/turtle swim.JPEG"].kind == MediaKind.IMAGE
    assert by_file["reels/spa-tour.mp4"].kind == MediaKind.VIDEO
    assert by_file["sunset_marina.jpg"].label == "sunset marina"
    assert all(a.imported and a.source == MediaSource.UPLOAD for a in report.added)
    assert report.rejected == [("empty.jpg", "empty file")]
    # Spaces are percent-encoded in both the in-app preview and the URL Meta fetches
    turtle = by_file["reef/turtle swim.JPEG"]
    assert preview_url(turtle) == "/media-files/reef/turtle%20swim.JPEG"
    assert public_url(turtle, "https://x.trycloudflare.com") == "https://x.trycloudflare.com/media-files/reef/turtle%20swim.JPEG"

    # Idempotent: a second scan adds nothing
    again = svc.scan_media_dir()
    assert again.added == [] and again.already_in_pool == 3


def test_removing_an_imported_file_keeps_it_on_disk_and_out_of_later_scans(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    photo = _write(svc.settings.media_dir / "pool.jpg")
    asset = svc.scan_media_dir().added[0]

    svc.delete_media(asset.asset_id)
    assert photo.exists(), "a folder file belongs to the user and must never be deleted"
    assert svc.scan_media_dir().ignored == 1 and svc.list_media() == []

    restored = svc.scan_media_dir(include_removed=True)
    assert [a.filename for a in restored.added] == ["pool.jpg"]


def test_scan_reports_library_files_that_vanished(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    photo = _write(svc.settings.media_dir / "gone.jpg")
    svc.scan_media_dir()
    photo.unlink()
    assert svc.scan_media_dir().missing_files == ["gone.jpg"]


def test_scan_from_the_ui_and_api(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    _write(svc.settings.media_dir / "a.jpg")
    client = TestClient(create_app(settings=svc.settings, service=svc))

    assert "Scan folder" in client.get("/media").text
    resp = client.post("/media/scan", data={"next": "/media"}, follow_redirects=False)
    assert resp.status_code == 303 and "added+1" in resp.headers["location"]
    assert client.get("/media-files/a.jpg").status_code == 200

    _write(svc.settings.media_dir / "b.jpg")
    body = client.post("/api/media/scan").json()
    assert [a["filename"] for a in body["added"]] == ["b.jpg"] and body["already_in_pool"] == 1


def test_tunnel_requests_only_reach_media_files(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    _write(svc.settings.media_dir / "a.jpg")
    svc.scan_media_dir()
    client = TestClient(create_app(settings=svc.settings, service=svc))
    tunnel = {"x-forwarded-for": "203.0.113.7", "host": "abc.trycloudflare.com"}

    # Local browser: full console
    assert client.get("/").status_code == 200
    # Through the tunnel: media files yes, console / API / static / writes no
    media = client.get("/media-files/a.jpg", headers=tunnel)
    assert media.status_code == 200 and media.headers[SERVED_BY_HEADER] == "instabay"
    for path in ("/", "/campaigns", "/api/campaigns", "/docs", "/static/style.css", "/settings"):
        blocked = client.get(path, headers=tunnel)
        assert blocked.status_code == 404 and blocked.text == "Not found", path
    assert client.post("/media/scan", headers=tunnel).status_code == 404
    # A missing media file gives a bare 404, never the app's HTML error page
    missing = client.get("/media-files/nope.jpg", headers=tunnel)
    assert missing.status_code == 404 and "<html" not in missing.text.lower()
    # A public Host header alone also counts as remote
    assert client.get("/", headers={"host": "abc.trycloudflare.com"}).status_code == 404


def test_allow_remote_ui_lifts_the_guard(tmp_path: Path) -> None:
    svc = _service(tmp_path, allow_remote_ui=True)
    client = TestClient(create_app(settings=svc.settings, service=svc))
    assert client.get("/", headers={"x-forwarded-for": "203.0.113.7"}).status_code == 200
