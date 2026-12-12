"""JSON API routes under /api/... with Pydantic response models."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.schemas.operations import (
    AnalyticsSummary,
    ApprovalDecision,
    AuditEvent,
    JobItemRecord,
    JobRecord,
    OptimizationRecommendation,
    PublishingResult,
)
from app.schemas.media import MediaAsset, MediaKind
from app.services.marketing_service import METRIC_SOURCES, ApprovalBlockedError, MarketingService, MediaError


router = APIRouter(prefix="/api", tags=["api"])


def _service(request: Request) -> MarketingService:
    return request.app.state.service


class CreateCampaignJobRequest(BaseModel):
    """Request body for POST /api/campaigns."""

    name: str = Field(..., min_length=3)
    objective: str = Field(..., min_length=5)
    target_audience: str = "All Segments"
    duration_days: int = Field(default=7, ge=1, le=30)
    start_date: str | None = None
    optimization_insights: list[str] = Field(default_factory=list)
    mode: str | None = None


class CreateCampaignJobResponse(BaseModel):
    """Response for POST /api/campaigns."""

    campaign_id: str
    job_id: str
    status: str


class JobStatusResponse(BaseModel):
    """Response for GET /api/jobs/{job_id}."""

    job: JobRecord
    items: list[JobItemRecord]


class ApproveRequest(BaseModel):
    """Request body for approving a content item."""

    reviewer: str = "api_reviewer"
    feedback: str = ""


class RejectRequest(BaseModel):
    """Request body for rejecting a content item."""

    reviewer: str = "api_reviewer"
    reason: str = Field(..., min_length=1)


class EditContentRequest(BaseModel):
    """Request body for manually editing a content item."""

    arabic_caption: str = Field(..., min_length=5)
    english_caption: str = Field(..., min_length=5)
    hashtags: list[str] = Field(..., min_length=1)
    cta: str = Field(..., min_length=3)
    visual_brief: str | None = None
    actor: str = "api_reviewer"


class RegenerateRequest(BaseModel):
    """Request body for regenerating a content item."""

    instruction: str = ""
    mode: str | None = None
    actor: str = "api_reviewer"


@router.get("/health")
def health() -> dict[str, str]:
    """Basic health check endpoint."""
    return {"status": "ok"}


@router.get("/campaigns")
def list_campaigns(request: Request) -> list[dict[str, Any]]:
    """List all campaigns."""
    svc = _service(request)
    return [c.model_dump(mode="json") for c in svc.repo.list_campaigns()]


@router.post("/campaigns", response_model=CreateCampaignJobResponse, status_code=202)
def create_campaign_job(body: CreateCampaignJobRequest, request: Request) -> CreateCampaignJobResponse:
    """Create a campaign and enqueue a background generation job."""
    svc = _service(request)
    try:
        campaign, job = svc.create_campaign_job(
            name=body.name,
            objective=body.objective,
            target_audience=body.target_audience,
            duration_days=body.duration_days,
            start_date=body.start_date,
            optimization_insights=body.optimization_insights,
            mode=body.mode,
            actor="api",
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CreateCampaignJobResponse(
        campaign_id=campaign.campaign_id,
        job_id=job.job_id,
        status=job.status.value,
    )


@router.get("/campaigns/{campaign_id}")
def get_campaign(campaign_id: str, request: Request) -> dict[str, Any]:
    """Fetch a single campaign with its review items."""
    svc = _service(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    items = svc.repo.list_content_for_campaign(campaign_id)
    return {
        "campaign": campaign.model_dump(mode="json"),
        "items": [i.model_dump(mode="json") for i in items],
    }


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
def get_job(job_id: str, request: Request) -> JobStatusResponse:
    """Poll background job status and per-slot progress."""
    svc = _service(request)
    job, items = svc.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobStatusResponse(job=job, items=items)


@router.post("/jobs/{job_id}/cancel", response_model=JobRecord)
def cancel_job(job_id: str, request: Request) -> JobRecord:
    """Request cancellation of a running job."""
    svc = _service(request)
    job = svc.cancel_job(job_id, actor="api")
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/jobs/{job_id}/retry", response_model=JobRecord)
def retry_job(job_id: str, request: Request, mode: str | None = None) -> JobRecord:
    """Retry failed slots in a job."""
    svc = _service(request)
    job = svc.retry_failed_items(job_id, mode=mode, actor="api")
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/content/{content_id}")
def get_content(content_id: str, request: Request) -> dict[str, Any]:
    """Fetch a single content item with validation, evaluation, and latest approval."""
    svc = _service(request)
    item = svc.repo.get_content_item(content_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Content item not found")
    val = svc.validator.validate(item, svc.get_brand())
    ev = svc.repo.get_latest_evaluation(content_id)
    approval = svc.repo.get_latest_approval(content_id)
    pub = svc.repo.get_latest_publishing_result(content_id)
    return {
        "item": item.model_dump(mode="json"),
        "validation": val.model_dump(mode="json"),
        "evaluation": ev.model_dump(mode="json") if ev else None,
        "approval": approval.model_dump(mode="json") if approval else None,
        "publishing": pub.model_dump(mode="json") if pub else None,
    }


@router.post("/content/{content_id}/approve", response_model=ApprovalDecision)
def approve_content(content_id: str, body: ApproveRequest, request: Request) -> ApprovalDecision:
    """Approve a content item bound to its current content hash."""
    svc = _service(request)
    try:
        return svc.approve(content_id, reviewer=body.reviewer, feedback=body.feedback)
    except ApprovalBlockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/content/{content_id}/reject", response_model=ApprovalDecision)
def reject_content(content_id: str, body: RejectRequest, request: Request) -> ApprovalDecision:
    """Reject a content item with a reason."""
    svc = _service(request)
    try:
        return svc.reject(content_id, reason=body.reason, reviewer=body.reviewer)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/content/{content_id}/edit")
def edit_content(content_id: str, body: EditContentRequest, request: Request) -> dict[str, Any]:
    """Manually edit a content item (resets approval via new content hash)."""
    svc = _service(request)
    try:
        item = svc.edit_content(
            content_id=content_id,
            arabic_caption=body.arabic_caption,
            english_caption=body.english_caption,
            hashtags=body.hashtags,
            cta=body.cta,
            visual_brief=body.visual_brief,
            actor=body.actor,
        )
        return item.model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/content/{content_id}/regenerate")
def regenerate_content(content_id: str, body: RegenerateRequest, request: Request) -> dict[str, Any]:
    """Regenerate a single content item."""
    svc = _service(request)
    try:
        item = svc.regenerate_item(
            content_id=content_id,
            instruction=body.instruction,
            actor=body.actor,
            mode=body.mode,
        )
        return item.model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/content/{content_id}/publish", response_model=PublishingResult)
def publish_content(content_id: str, request: Request) -> PublishingResult:
    """Publish a content item (requires valid approval matching current content hash)."""
    svc = _service(request)
    return svc.publish_item(content_id, actor="api")


@router.post("/campaigns/{campaign_id}/publish-approved", response_model=list[PublishingResult])
def publish_all_approved(campaign_id: str, request: Request) -> list[PublishingResult]:
    """Publish all approved items in a campaign."""
    svc = _service(request)
    return svc.publish_all_approved(campaign_id, actor="api")


@router.post("/campaigns/{campaign_id}/metrics/ingest")
def ingest_metrics(campaign_id: str, request: Request, source: str = "auto") -> dict[str, Any]:
    """Ingest metrics for published items.

    ``source``: ``live`` (Instagram Insights for live posts), ``synthetic`` (simulator for every
    published post) or ``auto`` (live where possible, simulator for the rest).
    """
    if source not in METRIC_SOURCES:
        raise HTTPException(status_code=422, detail=f"source must be one of {', '.join(METRIC_SOURCES)}")
    svc = _service(request)
    report = svc.ingest_metrics_report(campaign_id, actor="api", source=source)
    return {
        "source": source,
        "count": len(report.metrics),
        "real": report.real_count,
        "synthetic": report.synthetic_count,
        "skipped_not_live": report.skipped_not_live,
        "failed": [{"content_id": cid, "error": err} for cid, err in report.failed],
        "error": report.error,
    }


class AddMediaRequest(BaseModel):
    """Request body for POST /api/media (publicly hosted asset)."""

    kind: MediaKind
    url: str
    label: str = ""
    tags: list[str] = Field(default_factory=list)


class SetMediaRequest(BaseModel):
    """Request body for PUT /api/content/{content_id}/media: ordered pool asset ids."""

    asset_ids: list[str]


@router.get("/media", response_model=list[MediaAsset])
def list_media(request: Request, kind: MediaKind | None = None) -> list[MediaAsset]:
    """List the media pool, newest first."""
    return _service(request).list_media(kind)


@router.post("/media", response_model=MediaAsset)
def add_media(body: AddMediaRequest, request: Request) -> MediaAsset:
    """Add a publicly hosted image / video to the pool."""
    try:
        return _service(request).add_media_url(body.kind, body.url, label=body.label, tags=body.tags, actor="api")
    except MediaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class MediaScanResponse(BaseModel):
    """Result of POST /api/media/scan."""

    folder: str
    added: list[MediaAsset]
    already_in_pool: int
    ignored: int
    rejected: list[dict[str, str]]
    missing_files: list[str]


@router.post("/media/scan", response_model=MediaScanResponse)
def scan_media(request: Request, include_removed: bool = False) -> MediaScanResponse:
    """Add every JPEG / MP4 / MOV under MEDIA_DIR that is not in the pool yet (used in place, sub-folder = tag)."""
    rep = _service(request).scan_media_dir(actor="api", include_removed=include_removed)
    return MediaScanResponse(
        folder=rep.folder,
        added=rep.added,
        already_in_pool=rep.already_in_pool,
        ignored=rep.ignored,
        rejected=[{"file": f, "reason": r} for f, r in rep.rejected],
        missing_files=rep.missing_files,
    )


@router.get("/content/{content_id}/media", response_model=list[MediaAsset])
def get_content_media(content_id: str, request: Request) -> list[MediaAsset]:
    """Return a post's selected media in publishing order."""
    return _service(request).repo.get_content_media(content_id)


@router.put("/content/{content_id}/media", response_model=list[MediaAsset])
def set_content_media(content_id: str, body: SetMediaRequest, request: Request) -> list[MediaAsset]:
    """Choose which pool assets a post publishes with (order = carousel order)."""
    try:
        return _service(request).set_content_media(content_id, body.asset_ids, actor="api")
    except MediaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/campaigns/{campaign_id}/results", response_model=AnalyticsSummary)
def get_results(campaign_id: str, request: Request) -> AnalyticsSummary:
    """Return analytics summary for a campaign."""
    svc = _service(request)
    return svc.run_analysis(campaign_id)


@router.get("/campaigns/{campaign_id}/improve", response_model=OptimizationRecommendation)
def get_recommendations(campaign_id: str, request: Request) -> OptimizationRecommendation:
    """Compute and return optimization recommendations for a campaign (read-only)."""
    svc = _service(request)
    return svc.compute_recommendations(campaign_id)


@router.post("/campaigns/{campaign_id}/next", response_model=CreateCampaignJobResponse, status_code=202)
def create_next_campaign(campaign_id: str, request: Request, duration_days: int = 7) -> CreateCampaignJobResponse:
    """Close the loop: start a follow-up campaign that applies this campaign's recommendations."""
    svc = _service(request)
    if svc.repo.get_campaign(campaign_id) is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    campaign, job = svc.create_next_campaign(campaign_id, duration_days=duration_days, actor="api")
    return CreateCampaignJobResponse(campaign_id=campaign.campaign_id, job_id=job.job_id, status=job.status.value)


@router.delete("/campaigns/{campaign_id}")
def delete_campaign(campaign_id: str, request: Request) -> dict[str, Any]:
    """Permanently delete a campaign and its derived data (409 while a generation job is running)."""
    svc = _service(request)
    try:
        return svc.delete_campaign(campaign_id, actor="api")
    except ApprovalBlockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/dashboard")
def dashboard(request: Request) -> dict[str, Any]:
    """Portfolio KPIs and per-campaign scorecards (same data as the HTML dashboard)."""
    from app.analytics.portfolio import build_portfolio

    pf = build_portfolio(_service(request))
    return {
        "totals": pf.totals,
        "overall": pf.overall.model_dump() if pf.overall else None,
        "best_campaign_id": pf.best_campaign.campaign.campaign_id if pf.best_campaign else None,
        "best_item": pf.best_item,
        "campaigns": [
            {
                "campaign_id": c.campaign.campaign_id,
                "name": c.campaign.name,
                "stage": c.stage,
                "items": c.items,
                "approved": c.approved,
                "published": c.published,
                "measured": c.measured,
                "avg_judge": c.avg_judge,
                "save_rate": c.save_rate,
                "engagement_rate": c.engagement_rate,
                "best_pillar": c.best_pillar,
                "best_format": c.best_format,
                "source_campaign_id": c.campaign.source_campaign_id,
            }
            for c in pf.cards
        ],
        "lineage": [
            {"parent": l["parent"].campaign.campaign_id, "child": l["child"].campaign.campaign_id,
             "save_uplift_pct": l["save_uplift_pct"], "eng_uplift_pct": l["eng_uplift_pct"]}
            for l in pf.lineage
        ],
    }


@router.get("/audit", response_model=list[AuditEvent])
def list_audit(request: Request, limit: int = 100) -> list[AuditEvent]:
    """Return recent audit log events."""
    svc = _service(request)
    return svc.list_audit_events(limit=limit)
