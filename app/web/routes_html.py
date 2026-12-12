"""Server-rendered Jinja2 + HTMX HTML routes for the Insta Bay internal tool."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.core.config import PROJECT_ROOT
from app.core.llm_client import create_llm_client
from app.schemas.operations import JobStatus, PublishingStatus
from app.services.marketing_service import MarketingService, display_status_for_item
from app.web.ui_helpers import register_ui_helpers


_TEMPLATES_DIR = PROJECT_ROOT / "app" / "web" / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
register_ui_helpers(templates)
router = APIRouter(tags=["html"])

_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def _svc(request: Request) -> MarketingService:
    return request.app.state.service


def _base_ctx(
    request: Request,
    current_step: int,
    status_line: str = "",
    flash_ok: str = "",
    flash_error: str = "",
) -> dict[str, Any]:
    svc = _svc(request)
    campaigns = svc.repo.list_campaigns()
    latest_cid = campaigns[0].campaign_id if campaigns else None
    jobs = svc.repo.list_jobs(limit=1)
    latest_job_id = jobs[0].job_id if jobs else None
    return {
        "request": request,
        "current_step": current_step,
        "campaigns_count": len(campaigns),
        "llm_label": "Live Gemini" if svc.settings.is_live_llm_enabled else "Offline demo",
        "is_offline_mode": not svc.settings.is_live_llm_enabled,
        "publishing_mode": svc.settings.publishing_mode,
        "show_offline_banner": (not svc.settings.is_live_llm_enabled) and current_step in (3, 4, 5),
        "status_line": status_line or (
            f"Campaigns: {len(campaigns)} | "
            f"LLM: {'Live Gemini' if svc.settings.is_live_llm_enabled else 'Offline demo'} | "
            f"Publishing: {svc.settings.publishing_mode}"
        ),
        "flash_ok": flash_ok or request.query_params.get("ok", ""),
        "flash_error": flash_error or request.query_params.get("error", ""),
        "latest_job_url": f"/jobs/{latest_job_id}" if latest_job_id else "/campaigns",
        "latest_review_url": f"/campaigns/{latest_cid}/review" if latest_cid else "/campaigns",
        "latest_publish_url": f"/campaigns/{latest_cid}/publish" if latest_cid else "/campaigns",
        "latest_results_url": f"/campaigns/{latest_cid}/results" if latest_cid else "/campaigns",
        "latest_improve_url": f"/campaigns/{latest_cid}/improve" if latest_cid else "/campaigns",
    }


@router.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    """Home page showing loop status, next action, counts, and recent audit events."""
    svc = _svc(request)
    campaigns = svc.repo.list_campaigns()
    counts: dict[str, int] = {}
    for c in campaigns:
        for item in svc.repo.list_content_for_campaign(c.campaign_id):
            label = display_status_for_item(item)
            counts[label] = counts.get(label, 0) + 1

    if not campaigns:
        next_label = "Create your first campaign"
        next_url = "/campaigns/new"
        next_reason = "No campaigns exist yet. Start by planning a bilingual campaign."
        step = 1
    else:
        latest = campaigns[0]
        review_items = svc.list_review_items(latest.campaign_id)
        pending = sum(1 for r in review_items if r["status_label"] in ("Ready for review", "Validation failed"))
        approved = sum(1 for r in review_items if r["status_label"] == "Approved")
        if pending > 0:
            next_label = f"Review {pending} pending item(s)"
            next_url = f"/campaigns/{latest.campaign_id}/review"
            next_reason = f"Campaign '{latest.name}' has items waiting for human review."
            step = 4
        elif approved > 0:
            next_label = f"Publish {approved} approved item(s)"
            next_url = f"/campaigns/{latest.campaign_id}/publish"
            next_reason = f"Campaign '{latest.name}' has approved items ready to send."
            step = 5
        else:
            next_label = "Inspect results & improve"
            next_url = f"/campaigns/{latest.campaign_id}/results"
            next_reason = f"Continue the loop for '{latest.name}' by reviewing metrics."
            step = 6

    ctx = _base_ctx(request, current_step=step)
    ctx.update(
        {
            "next_action_label": next_label,
            "next_action_url": next_url,
            "next_action_reason": next_reason,
            "status_counts": counts,
            "recent_events": svc.list_audit_events(limit=10),
        }
    )
    return templates.TemplateResponse(request, "home.html", ctx)


@router.get("/brand", response_class=HTMLResponse)
def brand_page(request: Request) -> HTMLResponse:
    """View and edit brand identity."""
    svc = _svc(request)
    brand = svc.get_brand()
    bpath = svc.settings.brand_path
    mtime = datetime.fromtimestamp(bpath.stat().st_mtime, tz=timezone.utc).isoformat()[:19] if bpath.exists() else "-"
    ctx = _base_ctx(request, current_step=1)
    ctx.update(
        {
            "brand": brand,
            "brand_mtime": mtime,
            "brand_version": svc.repo.get_setting("brand_version", "1"),
            "brand_json": brand.model_dump_json(indent=2),
        }
    )
    return templates.TemplateResponse(request, "brand.html", ctx)


@router.post("/brand")
def brand_update(
    request: Request,
    positioning: str = Form(...),
    mission: str = Form(...),
    posting_cadence: str = Form(...),
    words_to_avoid: str = Form(""),
    arabic_register: str = Form(...),
    english_register: str = Form(...),
) -> RedirectResponse:
    """Save edited brand identity fields."""
    svc = _svc(request)
    brand = svc.get_brand()
    brand.positioning = positioning.strip()
    brand.mission = mission.strip()
    brand.posting_cadence = posting_cadence.strip()
    brand.words_and_claims_to_avoid = [w.strip() for w in words_to_avoid.split(",") if w.strip()]
    brand.language_guidelines.arabic_register = arabic_register.strip()
    brand.language_guidelines.english_register = english_register.strip()
    svc.settings.brand_path.write_text(brand.model_dump_json(indent=2), encoding="utf-8")
    ver = int(svc.repo.get_setting("brand_version", "1")) + 1
    svc.repo.set_setting("brand_version", str(ver))
    svc.repo.log_audit("user", "brand_updated", "brand", brand.brand_name, {"version": ver})
    return RedirectResponse(url="/brand?ok=Brand+identity+saved", status_code=303)


@router.post("/brand/generate")
def brand_generate_draft(request: Request) -> RedirectResponse:
    """Generate a BrandIdentity draft from the challenge brief using BrandStrategist."""
    from app.brand.strategist import BrandStrategist

    svc = _svc(request)
    brief = (
        "Insta Bay is a beach resort & spa on the Red Sea in Hurghada, Egypt. "
        "Turquoise water, snorkeling and diving, relaxed-luxury vibes, every moment worth posting. "
        "Guests: Egyptian domestic travelers, GCC visitors, European tourists."
    )
    try:
        llm = create_llm_client(svc.settings.gemini_api_key, svc.settings.gemini_model)
        strategist = BrandStrategist(llm)
        brand_draft, used_live = strategist.generate_from_brief(brief)
        svc.settings.brand_path.write_text(brand_draft.model_dump_json(indent=2), encoding="utf-8")
        ver = int(svc.repo.get_setting("brand_version", "1")) + 1
        svc.repo.set_setting("brand_version", str(ver))
        svc.repo.log_audit("user", "brand_generated", "brand", brand_draft.brand_name, {"live": used_live, "version": ver})
        msg = "Brand+draft+generated+via+Live+LLM" if used_live else "Offline+demo:+seed+brand+loaded"
        return RedirectResponse(url=f"/brand?ok={msg}", status_code=303)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/brand?error={str(exc)[:180]}", status_code=303)


@router.get("/campaigns", response_class=HTMLResponse)
def campaigns_page(request: Request) -> HTMLResponse:
    """List all campaigns with summary counts."""
    svc = _svc(request)
    rows = []
    for c in svc.repo.list_campaigns():
        review_items = svc.list_review_items(c.campaign_id)
        scores = [r["avg_score"] for r in review_items if r["avg_score"] is not None]
        rows.append(
            {
                "campaign": c,
                "items_count": len(review_items),
                "approved_count": sum(1 for r in review_items if r["status_label"] == "Approved"),
                "published_count": sum(1 for r in review_items if "Published" in r["status_label"]),
                "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
            }
        )
    ctx = _base_ctx(request, current_step=2)
    ctx["rows"] = rows
    return templates.TemplateResponse(request, "campaigns.html", ctx)


@router.get("/campaigns/new", response_class=HTMLResponse)
def campaign_new_form(request: Request, previous_campaign_id: str = "") -> HTMLResponse:
    """Show the new campaign form."""
    svc = _svc(request)
    brand = svc.get_brand()
    today = date.today().isoformat()
    ctx = _base_ctx(request, current_step=2)
    ctx.update(
        {
            "brand": brand,
            "campaigns": svc.repo.list_campaigns(),
            "live_llm_available": svc.settings.is_live_llm_enabled,
            "model_name": svc.settings.gemini_model,
            "form_errors": [],
            "pillar_values": [p.target_share_pct for p in brand.content_pillars],
            "form": {
                "name": f"Week of {today}",
                "objective_preset": "Grow saves through practical Red Sea guides",
                "objective_note": "",
                "duration_days": 7,
                "start_date": today,
                "previous_campaign_id": previous_campaign_id,
            },
        }
    )
    return templates.TemplateResponse(request, "campaign_new.html", ctx)


@router.post("/campaigns/new")
async def campaign_new_submit(request: Request) -> Any:
    """Validate form, create campaign job, and redirect immediately to /jobs/{id}."""
    svc = _svc(request)
    brand = svc.get_brand()
    form_data = await request.form()

    name = str(form_data.get("name", "")).strip()
    objective_preset = str(form_data.get("objective_preset", "")).strip()
    objective_note = str(form_data.get("objective_note", "")).strip()
    objective = f"{objective_preset} — {objective_note}" if objective_note else objective_preset
    duration_days = int(str(form_data.get("duration_days", "7")))
    start_date = str(form_data.get("start_date", date.today().isoformat())).strip()
    audiences = [str(a) for a in form_data.getlist("audiences")]
    previous_campaign_id = str(form_data.get("previous_campaign_id", "")).strip()
    mode = str(form_data.get("mode", "offline_demo")).strip()

    pillar_values: list[int] = []
    for idx in range(len(brand.content_pillars)):
        pillar_values.append(int(str(form_data.get(f"pillar_{idx}", "0"))))

    errors: list[str] = []
    if len(name) < 3:
        errors.append("Campaign name must be at least 3 characters.")
    if sum(pillar_values) != 100:
        errors.append(f"Pillar mix must sum to 100% (currently {sum(pillar_values)}%).")
    if not audiences:
        errors.append("Select at least one target audience.")
    if mode == "live" and not svc.settings.is_live_llm_enabled:
        errors.append("Live LLM mode requires GEMINI_API_KEY in .env.")

    if errors:
        ctx = _base_ctx(request, current_step=2)
        ctx.update(
            {
                "brand": brand,
                "campaigns": svc.repo.list_campaigns(),
                "live_llm_available": svc.settings.is_live_llm_enabled,
                "model_name": svc.settings.gemini_model,
                "form_errors": errors,
                "pillar_values": pillar_values,
                "form": {
                    "name": name,
                    "objective_preset": objective_preset,
                    "objective_note": objective_note,
                    "duration_days": duration_days,
                    "start_date": start_date,
                    "previous_campaign_id": previous_campaign_id,
                },
            }
        )
        return templates.TemplateResponse(request, "campaign_new.html", ctx, status_code=400)

    insights: list[str] = []
    if previous_campaign_id:
        rec = svc.repo.get_latest_optimization(previous_campaign_id)
        if rec is None:
            rec = svc.get_recommendations(previous_campaign_id)
        insights = rec.action_items

    target_audience = "All Segments" if len(audiences) == len(brand.audience_segments) else ", ".join(audiences)
    try:
        _, job = svc.create_campaign_job(
            name=name,
            objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            start_date=start_date,
            optimization_insights=insights,
            mode=mode,
            actor="user",
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/campaigns/new?error={str(exc)[:200]}", status_code=303)

    return RedirectResponse(url=f"/jobs/{job.job_id}", status_code=303)


@router.get("/campaigns/{campaign_id}", response_class=HTMLResponse)
def campaign_overview(request: Request, campaign_id: str) -> HTMLResponse:
    """Campaign calendar overview and progress summary."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {**_base_ctx(request, 2), "status_code": 404, "message": f"Campaign '{campaign_id}' not found."},
            status_code=404,
        )

    items = svc.repo.list_content_for_campaign(campaign_id)
    by_slot = {i.calendar_item_id: i for i in items}
    calendar_rows = []
    approved_count = 0
    published_count = 0
    for slot in campaign.calendar_items:
        item = by_slot.get(slot.item_id)
        avg_score = None
        label = "Queued"
        if item is not None:
            label = display_status_for_item(item)
            ev = svc.repo.get_latest_evaluation(item.content_id)
            avg_score = ev.scores.average_score if ev else None
            if label == "Approved":
                approved_count += 1
            if "Published" in label:
                published_count += 1
        calendar_rows.append({"slot": slot, "item": item, "status_label": label, "avg_score": avg_score})

    pending_count = sum(1 for row in calendar_rows if row["status_label"] in ("Ready for review", "Validation failed"))
    if pending_count > 0:
        next_label = f"Review {pending_count} items"
        next_url = f"/campaigns/{campaign_id}/review"
    elif approved_count > published_count:
        next_label = f"Publish {approved_count - published_count} approved"
        next_url = f"/campaigns/{campaign_id}/publish"
    else:
        next_label = "View results"
        next_url = f"/campaigns/{campaign_id}/results"

    jobs = svc.repo.list_jobs(campaign_id=campaign_id, limit=1)
    ctx = _base_ctx(request, current_step=2)
    ctx.update(
        {
            "campaign": campaign,
            "items": items,
            "calendar_rows": calendar_rows,
            "approved_count": approved_count,
            "published_count": published_count,
            "next_action_label": next_label,
            "next_action_url": next_url,
            "latest_job": jobs[0] if jobs else None,
        }
    )
    return templates.TemplateResponse(request, "campaign_overview.html", ctx)


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str) -> HTMLResponse:
    """Live job progress page."""
    svc = _svc(request)
    job, job_items = svc.get_job(job_id)
    if job is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {**_base_ctx(request, 3), "status_code": 404, "message": f"Job '{job_id}' not found."},
            status_code=404,
        )
    terminal = job.status in (JobStatus.DONE, JobStatus.DONE_WITH_ERRORS, JobStatus.FAILED, JobStatus.CANCELLED)
    ctx = _base_ctx(request, current_step=3, status_line=f"Job {job.job_id}: {job.status.value} ({job.done}/{job.total})")
    ctx.update({"job": job, "job_items": job_items, "is_terminal": terminal})
    return templates.TemplateResponse(request, "job_progress.html", ctx)


@router.get("/jobs/{job_id}/partial", response_class=HTMLResponse)
def job_partial(request: Request, job_id: str) -> HTMLResponse:
    """HTMX polling partial for job progress."""
    svc = _svc(request)
    job, job_items = svc.get_job(job_id)
    if job is None:
        return HTMLResponse("<p class='error-text'>Job not found.</p>", status_code=404)
    terminal = job.status in (JobStatus.DONE, JobStatus.DONE_WITH_ERRORS, JobStatus.FAILED, JobStatus.CANCELLED)
    return templates.TemplateResponse(
        request,
        "_job_status.html",
        {"request": request, "job": job, "job_items": job_items, "is_terminal": terminal},
    )


@router.post("/jobs/{job_id}/cancel")
def job_cancel(request: Request, job_id: str) -> RedirectResponse:
    """Cancel a running job."""
    _svc(request).cancel_job(job_id, actor="user")
    return RedirectResponse(url=f"/jobs/{job_id}?ok=Cancellation+requested", status_code=303)


@router.post("/jobs/{job_id}/retry")
def job_retry(request: Request, job_id: str) -> RedirectResponse:
    """Retry failed slots inside a job."""
    _svc(request).retry_failed_items(job_id, actor="user")
    return RedirectResponse(url=f"/jobs/{job_id}?ok=Retrying+failed+items", status_code=303)


@router.get("/campaigns/{campaign_id}/review", response_class=HTMLResponse)
def review_queue(
    request: Request,
    campaign_id: str,
    status: str = "",
    content_format: str = "",
    pillar: str = "",
    validation_failed: str = "",
    score_below_threshold: str = "",
) -> HTMLResponse:
    """Filterable review queue with bulk approve."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {**_base_ctx(request, 4), "status_code": 404, "message": "Campaign not found."},
            status_code=404,
        )
    rows = svc.list_review_items(
        campaign_id=campaign_id,
        status=status or None,
        content_format=content_format or None,
        pillar=pillar or None,
        validation_failed=bool(validation_failed),
        score_below_threshold=bool(score_below_threshold),
    )
    ctx = _base_ctx(request, current_step=4)
    ctx.update(
        {
            "campaign": campaign,
            "brand": svc.get_brand(),
            "rows": rows,
            "filters": {
                "status": status,
                "content_format": content_format,
                "pillar": pillar,
                "validation_failed": bool(validation_failed),
                "score_below_threshold": bool(score_below_threshold),
            },
        }
    )
    return templates.TemplateResponse(request, "review_queue.html", ctx)


@router.post("/campaigns/{campaign_id}/review/bulk-approve")
async def bulk_approve(request: Request, campaign_id: str) -> RedirectResponse:
    """Approve multiple selected items from the review queue."""
    svc = _svc(request)
    form_data = await request.form()
    ids = [str(x) for x in form_data.getlist("content_ids")]
    for cid in ids:
        svc.approve(cid, reviewer="user", feedback="Bulk approved")
    return RedirectResponse(
        url=f"/campaigns/{campaign_id}/review?ok=Approved+{len(ids)}+item(s)",
        status_code=303,
    )


@router.get("/content/{content_id}", response_class=HTMLResponse)
def review_item(request: Request, content_id: str) -> HTMLResponse:
    """Main working review page showing all panels without tabs."""
    svc = _svc(request)
    item = svc.repo.get_content_item(content_id)
    if item is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {**_base_ctx(request, 4), "status_code": 404, "message": f"Content '{content_id}' not found."},
            status_code=404,
        )

    siblings = svc.repo.list_content_for_campaign(item.campaign_id)
    ids = [s.content_id for s in siblings]
    idx = ids.index(content_id) if content_id in ids else -1
    prev_id = ids[idx - 1] if idx > 0 else None
    next_id = ids[idx + 1] if 0 <= idx < len(ids) - 1 else None

    brand = svc.get_brand()
    val = svc.validator.validate(item, brand)
    ev = svc.repo.get_latest_evaluation(content_id)
    latest_approval = svc.repo.get_latest_approval(content_id)
    approval_voided = bool(
        latest_approval
        and latest_approval.status.value == "approved"
        and latest_approval.content_hash
        and item.content_hash
        and latest_approval.content_hash != item.content_hash
    )
    sb_sum = sum(s.duration_seconds for s in item.reel_storyboard.scenes) if item.reel_storyboard else 0
    ar_tags = [t for t in item.post.hashtags if _ARABIC_RE.search(t)]
    en_tags = [t for t in item.post.hashtags if not _ARABIC_RE.search(t)]

    ctx = _base_ctx(request, current_step=4)
    ctx.update(
        {
            "item": item,
            "brand": brand,
            "status_label": display_status_for_item(item),
            "prev_id": prev_id,
            "next_id": next_id,
            "validation": val,
            "evaluation": ev,
            "judge_model": svc.settings.effective_judge_model,
            "latest_approval": latest_approval,
            "approval_voided": approval_voided,
            "storyboard_sum_seconds": sb_sum,
            "arabic_hashtags": ar_tags,
            "english_hashtags": en_tags,
            "history_events": svc.list_audit_events(entity_type="content", entity_id=content_id, limit=50),
        }
    )
    return templates.TemplateResponse(request, "review_item.html", ctx)


@router.post("/content/{content_id}/approve")
def action_approve(
    request: Request,
    content_id: str,
    feedback: str = Form(""),
    next_id: str = Form(""),
) -> RedirectResponse:
    """Approve content item and optionally advance to next item."""
    _svc(request).approve(content_id, reviewer="user", feedback=feedback)
    target = f"/content/{next_id}?ok=Approved+previous+item" if next_id else f"/content/{content_id}?ok=Approved"
    return RedirectResponse(url=target, status_code=303)


@router.post("/content/{content_id}/reject")
def action_reject(request: Request, content_id: str, reason: str = Form(...)) -> RedirectResponse:
    """Reject content item with required reason."""
    try:
        _svc(request).reject(content_id, reason=reason, reviewer="user")
    except ValueError as exc:
        return RedirectResponse(url=f"/content/{content_id}?error={exc}", status_code=303)
    return RedirectResponse(url=f"/content/{content_id}?ok=Rejected", status_code=303)


@router.post("/content/{content_id}/request-revision")
def action_request_revision(request: Request, content_id: str, note: str = Form(...)) -> RedirectResponse:
    """Request revision and regenerate item with reviewer note."""
    try:
        _svc(request).request_revision(content_id, note=note, reviewer="user")
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/content/{content_id}?error={str(exc)[:200]}", status_code=303)
    return RedirectResponse(url=f"/content/{content_id}?ok=Revised+and+reset+for+review", status_code=303)


@router.post("/content/{content_id}/regenerate")
def action_regenerate(request: Request, content_id: str, instruction: str = Form("")) -> RedirectResponse:
    """Regenerate a single content item."""
    try:
        _svc(request).regenerate_item(content_id, instruction=instruction, actor="user")
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/content/{content_id}?error={str(exc)[:200]}", status_code=303)
    return RedirectResponse(url=f"/content/{content_id}?ok=Regenerated", status_code=303)


@router.post("/content/{content_id}/edit")
def action_edit(
    request: Request,
    content_id: str,
    arabic_caption: str = Form(...),
    english_caption: str = Form(...),
    hashtags: str = Form(...),
    cta: str = Form(...),
) -> RedirectResponse:
    """Save manual edit, void prior approval via new hash, and re-run validation."""
    tags = [t.strip() for t in hashtags.replace(",", " ").split() if t.strip()]
    try:
        _svc(request).edit_content(
            content_id=content_id,
            arabic_caption=arabic_caption,
            english_caption=english_caption,
            hashtags=tags,
            cta=cta,
            actor="user",
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/content/{content_id}?error={str(exc)[:200]}", status_code=303)
    return RedirectResponse(url=f"/content/{content_id}?ok=Saved.+Approval+reset+due+to+content+change", status_code=303)


@router.get("/campaigns/{campaign_id}/publish", response_class=HTMLResponse)
def publish_page(request: Request, campaign_id: str) -> HTMLResponse:
    """Publish page showing approved items, quota, and dry-run/live mode."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {**_base_ctx(request, 5), "status_code": 404, "message": "Campaign not found."},
            status_code=404,
        )
    rows = []
    ready_count = 0
    for item in svc.repo.list_content_for_campaign(campaign_id):
        is_apr = svc.approval_manager.is_approved(item.content_id)
        pub = svc.repo.get_latest_publishing_result(item.content_id)
        if is_apr and (pub is None or pub.status != PublishingStatus.PUBLISHED):
            ready_count += 1
        rows.append(
            {
                "item": item,
                "status_label": display_status_for_item(item),
                "is_approved": is_apr,
                "publishing": pub,
            }
        )
    ctx = _base_ctx(request, current_step=5)
    ctx.update(
        {
            "campaign": campaign,
            "rows": rows,
            "ready_to_publish_count": ready_count,
            "publishing_mode": svc.settings.publishing_mode,
            "published_last_24h": svc.count_published_last_24h(),
            "meta_enabled": svc.settings.is_live_meta_enabled,
        }
    )
    return templates.TemplateResponse(request, "publish.html", ctx)


@router.post("/content/{content_id}/publish")
def action_publish_item(
    request: Request,
    content_id: str,
    confirmed_live: str = Form(""),
) -> Any:
    """Publish a single item; live mode requires an explicit second confirmation page."""
    svc = _svc(request)
    item = svc.repo.get_content_item(content_id)
    if item is None:
        return RedirectResponse(url="/campaigns?error=Item+not+found", status_code=303)
    if svc.settings.publishing_mode == "live" and svc.settings.is_live_meta_enabled and confirmed_live != "1":
        ctx = _base_ctx(request, current_step=5)
        ctx["item"] = item
        return templates.TemplateResponse(request, "confirm_live_publish.html", ctx)
    res = svc.publish_item(content_id, actor="user")
    if res.status == PublishingStatus.PUBLISHED:
        return RedirectResponse(url=f"/campaigns/{item.campaign_id}/publish?ok=Published+{res.media_id}", status_code=303)
    return RedirectResponse(
        url=f"/campaigns/{item.campaign_id}/publish?error={res.error_message or 'Blocked'}",
        status_code=303,
    )


@router.post("/campaigns/{campaign_id}/publish-approved")
def action_publish_all(request: Request, campaign_id: str) -> RedirectResponse:
    """Publish all approved items in a campaign."""
    results = _svc(request).publish_all_approved(campaign_id, actor="user")
    ok_count = sum(1 for r in results if r.status == PublishingStatus.PUBLISHED)
    return RedirectResponse(
        url=f"/campaigns/{campaign_id}/publish?ok=Published+{ok_count}+item(s)",
        status_code=303,
    )


@router.get("/campaigns/{campaign_id}/results", response_class=HTMLResponse)
def results_page(request: Request, campaign_id: str) -> HTMLResponse:
    """Engagement metrics and breakdowns."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {**_base_ctx(request, 6), "status_code": 404, "message": "Campaign not found."},
            status_code=404,
        )
    metrics = svc.repo.list_metrics_for_campaign(campaign_id)
    summary = svc.analytics_engine.analyze(metrics)
    ctx = _base_ctx(request, current_step=6)
    ctx.update({"campaign": campaign, "metrics": metrics, "summary": summary})
    return templates.TemplateResponse(request, "results.html", ctx)


@router.post("/campaigns/{campaign_id}/results/ingest")
def action_ingest_metrics(request: Request, campaign_id: str) -> RedirectResponse:
    """Ingest reproducible synthetic engagement metrics."""
    _svc(request).ingest_metrics(campaign_id, actor="user")
    return RedirectResponse(url=f"/campaigns/{campaign_id}/results?ok=Synthetic+metrics+ingested", status_code=303)


@router.get("/campaigns/{campaign_id}/improve", response_class=HTMLResponse)
def improve_page(request: Request, campaign_id: str) -> HTMLResponse:
    """Optimization recommendations for next campaign."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {**_base_ctx(request, 7), "status_code": 404, "message": "Campaign not found."},
            status_code=404,
        )
    rec = svc.get_recommendations(campaign_id)
    ctx = _base_ctx(request, current_step=7)
    ctx.update({"campaign": campaign, "rec": rec})
    return templates.TemplateResponse(request, "improve.html", ctx)


@router.get("/benchmarks", response_class=HTMLResponse)
def benchmarks_page(request: Request) -> HTMLResponse:
    """Display latest benchmark run."""
    svc = _svc(request)
    res_json_path = PROJECT_ROOT / "benchmarks" / "results.json"
    res_md_path = PROJECT_ROOT / "benchmarks" / "results.md"
    results = json.loads(res_json_path.read_text(encoding="utf-8")) if res_json_path.exists() else {}
    results_md = res_md_path.read_text(encoding="utf-8") if res_md_path.exists() else ""
    ctx = _base_ctx(request, current_step=0)
    ctx.update(
        {
            "results": results,
            "results_md": results_md,
            "live_llm_available": svc.settings.is_live_llm_enabled,
        }
    )
    return templates.TemplateResponse(request, "benchmarks.html", ctx)


@router.post("/benchmarks/run")
def action_run_benchmark(request: Request, mode: str = Form("offline")) -> RedirectResponse:
    """Run benchmark in offline or live mode."""
    try:
        _svc(request).run_benchmark(mode=mode)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/benchmarks?error={str(exc)[:200]}", status_code=303)
    return RedirectResponse(url=f"/benchmarks?ok=Benchmark+({mode})+completed", status_code=303)


@router.get("/benchmarks/download")
def download_benchmark_json() -> FileResponse:
    """Download latest benchmarks/results.json."""
    path: Path = PROJECT_ROOT / "benchmarks" / "results.json"
    return FileResponse(path=str(path), filename="instabay_benchmark_results.json", media_type="application/json")


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    """Show non-secret configuration and connection status."""
    svc = _svc(request)
    ctx = _base_ctx(request, current_step=0)
    ctx["settings"] = svc.settings
    return templates.TemplateResponse(request, "settings.html", ctx)


@router.post("/settings/test-connection")
def test_connection(request: Request) -> RedirectResponse:
    """Test the configured LLM client without exposing secrets."""
    svc = _svc(request)
    try:
        client = create_llm_client(svc.settings.gemini_api_key, svc.settings.gemini_model)
        resp = client.generate_json('Return JSON: {"ok": true}', task_type="healthcheck")
        return RedirectResponse(
            url=f"/settings?ok=Connection+OK+(mode={resp.mode},+latency={resp.latency_ms}ms)",
            status_code=303,
        )
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/settings?error={str(exc)[:200]}", status_code=303)


@router.get("/activity", response_class=HTMLResponse)
def activity_page(request: Request) -> HTMLResponse:
    """Full immutable audit trail."""
    svc = _svc(request)
    ctx = _base_ctx(request, current_step=0)
    ctx["events"] = svc.list_audit_events(limit=200)
    return templates.TemplateResponse(request, "activity.html", ctx)
