"""Server-rendered Jinja2 + HTMX HTML routes for the Insta Bay internal tool."""

from __future__ import annotations

import json
import re
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.analytics.portfolio import build_portfolio
from app.core.config import PROJECT_ROOT
from app.core.llm_client import create_llm_client
from app.media.pool import format_rule, format_rule_text, preview_url, public_url, selection_problems
from app.schemas.media import MediaKind
from app.schemas.operations import JobStatus, PublishingStatus
from app.services.marketing_service import (
    METRIC_SOURCES,
    ApprovalBlockedError,
    MarketingService,
    MediaError,
    display_status_for_item,
)
from app.web import charts
from app.web.ui_helpers import register_ui_helpers


_TEMPLATES_DIR = PROJECT_ROOT / "app" / "web" / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
register_ui_helpers(templates)
templates.env.filters["media_preview"] = preview_url
router = APIRouter(tags=["html"])

_ARABIC_RE = re.compile(r"[؀-ۿ]")
_BRIEF_PATH = PROJECT_ROOT / "data" / "brand" / "brief.md"
_TERMINAL = (JobStatus.DONE, JobStatus.DONE_WITH_ERRORS, JobStatus.FAILED, JobStatus.CANCELLED)
_benchmark_lock = threading.Lock()


def _svc(request: Request) -> MarketingService:
    return request.app.state.service


def _redirect(url: str, ok: str = "", error: str = "") -> RedirectResponse:
    """303 redirect with a URL-encoded flash message."""
    params = {k: v[:300] for k, v in (("ok", ok), ("error", error)) if v}
    sep = "&" if "?" in url else "?"
    return RedirectResponse(url=f"{url}{sep}{urlencode(params)}" if params else url, status_code=303)


def _campaign_progress(svc: MarketingService, campaign_id: str) -> dict[str, Any]:
    """Where a campaign is in the 7-step loop, used for the step bar and next-action hints."""
    items = svc.repo.list_content_for_campaign(campaign_id)
    labels = [display_status_for_item(i) for i in items]
    jobs = svc.repo.list_jobs(campaign_id=campaign_id, limit=1)
    job = jobs[0] if jobs else None
    published = sum(1 for lbl in labels if lbl.startswith("Published"))
    approved = sum(1 for lbl in labels if lbl == "Approved")
    pending = sum(1 for lbl in labels if lbl in ("Ready for review", "Validation failed", "Revision requested"))
    measured = len(svc.repo.list_metrics_for_campaign(campaign_id))
    has_rec = svc.repo.get_latest_optimization(campaign_id) is not None
    return {
        "items": len(items),
        "job": job,
        "job_running": bool(job and job.status not in _TERMINAL),
        "pending": pending,
        "approved": approved,
        "published": published,
        "measured": measured,
        "has_rec": has_rec,
        "done_steps": {
            1: True,
            2: True,
            3: bool(job and job.status in _TERMINAL and len(items) > 0),
            4: len(items) > 0 and pending == 0,
            5: published > 0,
            6: measured > 0,
            7: has_rec,
        },
    }


def _base_ctx(
    request: Request,
    current_step: int,
    campaign_id: str | None = None,
    status_line: str = "",
    scoped: bool | None = None,
) -> dict[str, Any]:
    """Common template context. Step-bar links point at the campaign being viewed (or the latest).

    ``scoped`` (default: a campaign_id was given) renders the campaign header with stepper tabs;
    otherwise the step bar is shown compactly in the sidebar as "where the latest campaign is".
    """
    svc = _svc(request)
    campaigns = svc.repo.list_campaigns()
    ctx_campaign = None
    if campaign_id:
        ctx_campaign = next((c for c in campaigns if c.campaign_id == campaign_id), None)
    if ctx_campaign is None and campaigns:
        ctx_campaign = campaigns[0]

    steps: list[dict[str, Any]] = []
    progress: dict[str, Any] | None = None
    if ctx_campaign is not None:
        cid = ctx_campaign.campaign_id
        progress = _campaign_progress(svc, cid)
        job_url = f"/jobs/{progress['job'].job_id}" if progress["job"] else f"/campaigns/{cid}"
        urls = {
            1: "/brand",
            2: f"/campaigns/{cid}",
            3: job_url,
            4: f"/campaigns/{cid}/review",
            5: f"/campaigns/{cid}/publish",
            6: f"/campaigns/{cid}/results",
            7: f"/campaigns/{cid}/improve",
        }
        done = progress["done_steps"]
    else:
        urls = {1: "/brand", 2: "/campaigns/new"}
        done = {1: True}
    counts: dict[int, tuple[str, str]] = {}
    if progress is not None:
        if progress["job_running"]:
            counts[3] = ("running", "info")
        if progress["pending"]:
            counts[4] = (str(progress["pending"]), "warn")
        if progress["approved"]:
            counts[5] = (str(progress["approved"]), "warn")
    next_num = next((n for n in range(2, 8) if not done.get(n)), 0)
    for num, label in enumerate(["Brand", "Overview", "Generate", "Review", "Publish", "Results", "Improve"], start=1):
        count, tone = counts.get(num, ("", ""))
        steps.append({
            "num": num, "label": label, "url": urls.get(num), "done": bool(done.get(num)),
            "current": num == current_step, "next": num == next_num, "count": count, "count_tone": tone,
        })
    in_scope = (campaign_id is not None) if scoped is None else scoped
    in_scope = bool(in_scope and ctx_campaign is not None and ctx_campaign.campaign_id == campaign_id)

    brand = svc.get_brand()
    return {
        "request": request,
        "current_step": current_step,
        "steps": steps,
        "ctx_campaign": ctx_campaign,
        "ctx_progress": progress,
        "campaign_scope": in_scope,
        "all_campaigns": campaigns[:15],
        "campaigns_count": len(campaigns),
        "brand_name": brand.brand_name,
        "llm_label": (
            f"Live · {svc.settings.gemini_model}" if svc.settings.is_live_llm_enabled else "Offline demo"
        ),
        "is_offline_mode": not svc.settings.is_live_llm_enabled,
        "publishing_mode": "live" if svc.is_live_publishing else "dry_run",
        "show_offline_banner": (not svc.settings.is_live_llm_enabled) and current_step in (3, 4, 5),
        "status_line": status_line,
        "flash_ok": request.query_params.get("ok", ""),
        "flash_error": request.query_params.get("error", ""),
    }


def _not_found(request: Request, step: int, message: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "error.html",
        {**_base_ctx(request, step), "status_code": 404, "message": message},
        status_code=404,
    )


# --------------------------------------------------------------------------- home


@router.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    """Home page: next action for the latest campaign, status counts, recent activity."""
    svc = _svc(request)
    campaigns = svc.repo.list_campaigns()
    counts: dict[str, int] = {}
    for c in campaigns:
        for item in svc.repo.list_content_for_campaign(c.campaign_id):
            label = display_status_for_item(item)
            counts[label] = counts.get(label, 0) + 1

    if not campaigns:
        next_label, next_url, step = "Create your first campaign", "/campaigns/new", 2
        next_reason = "No campaigns yet. Review the brand, then plan a bilingual campaign."
    else:
        latest = campaigns[0]
        p = _campaign_progress(svc, latest.campaign_id)
        cid = latest.campaign_id
        if p["job_running"]:
            next_label, next_url, step = "Watch generation progress", f"/jobs/{p['job'].job_id}", 3
            next_reason = f"'{latest.name}' is still generating."
        elif p["pending"] > 0:
            next_label, next_url, step = f"Review {p['pending']} item(s)", f"/campaigns/{cid}/review", 4
            next_reason = f"'{latest.name}' has items waiting for human review."
        elif p["approved"] > 0:
            next_label, next_url, step = f"Publish {p['approved']} approved item(s)", f"/campaigns/{cid}/publish", 5
            next_reason = f"'{latest.name}' has approved items ready to send."
        elif p["published"] > 0 and p["measured"] == 0:
            next_label, next_url, step = "Load results", f"/campaigns/{cid}/results", 6
            next_reason = f"'{latest.name}' is published. Ingest engagement to close the loop."
        elif p["measured"] > 0:
            next_label, next_url, step = "Plan the next, optimized campaign", f"/campaigns/{cid}/improve", 7
            next_reason = f"'{latest.name}' has results. Turn them into the next campaign."
        else:
            next_label, next_url, step = "Open campaign", f"/campaigns/{cid}", 2
            next_reason = f"Continue working on '{latest.name}'."

    pf = build_portfolio(svc)
    ctx = _base_ctx(request, current_step=0)
    ctx.update(
        {
            "next_action_label": next_label,
            "next_action_url": next_url,
            "next_action_reason": next_reason,
            "next_action_step": step,
            "status_counts": counts,
            "recent_events": svc.list_audit_events(limit=8),
            "pf": pf,
            "recent_cards": pf.cards[:6],
            "latest_progress": _campaign_progress(svc, campaigns[0].campaign_id) if campaigns else None,
        }
    )
    return templates.TemplateResponse(request, "home.html", ctx)


# --------------------------------------------------------------------------- brand


def _read_brief(svc: MarketingService) -> str:
    if _BRIEF_PATH.exists():
        return _BRIEF_PATH.read_text(encoding="utf-8").strip()
    brand = svc.get_brand()
    return f"{brand.brand_name} — {brand.location}. {brand.positioning}"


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
            "brief_text": _read_brief(svc),
            "live_llm_available": svc.settings.is_live_llm_enabled,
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
    posting_times: str = Form(""),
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
    times = [t.strip() for t in posting_times.split(",") if re.search(r"\d{1,2}:\d{2}", t)]
    if times:
        brand.posting_times = times
    svc.settings.brand_path.write_text(brand.model_dump_json(indent=2), encoding="utf-8")
    ver = int(svc.repo.get_setting("brand_version", "1")) + 1
    svc.repo.set_setting("brand_version", str(ver))
    svc.repo.log_audit("user", "brand_updated", "brand", brand.brand_name, {"version": ver})
    return _redirect("/brand", ok="Brand identity saved")


@router.post("/brand/generate")
def brand_generate_draft(request: Request, brief: str = Form("")) -> RedirectResponse:
    """Generate a BrandIdentity from the (editable) business brief using the BrandStrategist agent."""
    from app.brand.strategist import BrandStrategist

    svc = _svc(request)
    brief_text = brief.strip() or _read_brief(svc)
    _BRIEF_PATH.parent.mkdir(parents=True, exist_ok=True)
    _BRIEF_PATH.write_text(brief_text + "\n", encoding="utf-8")
    try:
        llm = create_llm_client(
            svc.settings.gemini_api_key,
            svc.settings.gemini_model,
            requests_per_minute=svc.settings.gemini_rpm,
        )
        brand_draft, used_live = BrandStrategist(llm).generate_from_brief(brief_text)
        backup = svc.settings.brand_path.with_suffix(".previous.json")
        if svc.settings.brand_path.exists():
            backup.write_text(svc.settings.brand_path.read_text(encoding="utf-8"), encoding="utf-8")
        svc.settings.brand_path.write_text(brand_draft.model_dump_json(indent=2), encoding="utf-8")
        ver = int(svc.repo.get_setting("brand_version", "1")) + 1
        svc.repo.set_setting("brand_version", str(ver))
        svc.repo.log_audit("user", "brand_generated", "brand", brand_draft.brand_name, {"live": used_live, "version": ver})
        msg = (
            "Brand identity generated by the live LLM (previous version saved as instabay.previous.json). Review and edit below."
            if used_live
            else "Offline demo: seed brand loaded (set GEMINI_API_KEY to generate)."
        )
        return _redirect("/brand", ok=msg)
    except Exception as exc:  # noqa: BLE001
        return _redirect("/brand", error=f"Brand generation failed: {str(exc)[:200]}")


# --------------------------------------------------------------------------- campaigns


@router.get("/campaigns", response_class=HTMLResponse)
def campaigns_page(request: Request) -> HTMLResponse:
    """Dashboard: portfolio KPIs, cross-campaign winners, charts, and campaign management."""
    svc = _svc(request)
    pf = build_portfolio(svc)
    measured = [c for c in pf.cards if c.score is not None]
    names = [c.campaign.name for c in measured]
    by_campaign = {
        (c.campaign.name if names.count(c.campaign.name) == 1 else f"{c.campaign.name} · {c.campaign.campaign_id[-4:]}"): {
            "avg_save_rate": c.save_rate,
            "avg_engagement_rate": c.engagement_rate,
            "avg_reach": c.summary.average_reach if c.summary else 0,
            "n": c.measured,
        }
        for c in measured
    }
    ov = pf.overall
    ctx = _base_ctx(request, current_step=0)
    ctx.update(
        {
            "pf": pf,
            "cards": pf.cards,
            "campaign_chart": charts.bar_chart(by_campaign, reference=ov.average_save_rate if ov else None,
                                               reference_label="All campaigns"),
            "pillar_chart": charts.bar_chart(ov.by_pillar, reference=ov.average_save_rate) if ov else None,
            "format_chart": charts.bar_chart(ov.by_format, reference=ov.average_save_rate) if ov else None,
            "hour_chart": charts.bar_chart(ov.by_format_hour, reference=ov.average_save_rate) if ov else None,
            "audience_chart": charts.bar_chart(ov.by_audience, metric="avg_engagement_rate",
                                               reference=ov.average_engagement_rate) if ov else None,
            "funnel_steps": [
                ("Generated", pf.totals.get("assets", 0)),
                ("Approved", pf.totals.get("approved", 0)),
                ("Published", pf.totals.get("published", 0)),
                ("Measured", pf.totals.get("measured", 0)),
            ],
            "best": _best_cards(ov) if ov else [],
        }
    )
    return templates.TemplateResponse(request, "campaigns.html", ctx)


def _best(groups: dict[str, dict[str, float]]) -> str:
    from app.analytics.portfolio import best_key

    return best_key(groups)


def _best_cards(summary: Any) -> list[dict[str, Any]]:
    """Winner per dimension with the numbers behind it (so 'best' is never a bare claim)."""
    out = []
    for title, groups in (
        ("Best pillar", summary.by_pillar),
        ("Best format", summary.by_format),
        ("Best format × time", {k: v for k, v in summary.by_format_hour.items() if k.split("@")[-1].isdigit()}),
        ("Best CTA ask", {k: v for k, v in summary.by_cta_intent.items() if k not in ("unknown",)}),
    ):
        key = _best(groups)
        if key:
            st = groups[key]
            out.append({
                "title": title,
                "label": charts.nice(key),
                "detail": f"{st['avg_save_rate']}% save · {st['avg_engagement_rate']}% eng · n={int(st['n'])}",
            })
    return out


@router.get("/dashboard")
def dashboard_alias() -> RedirectResponse:
    """The campaigns page is the dashboard."""
    return RedirectResponse(url="/campaigns", status_code=307)


def _delete_preview(svc: MarketingService, ids: list[str]) -> list[dict[str, Any]]:
    cards = {c.campaign.campaign_id: c for c in build_portfolio(svc).cards}
    return [
        {
            "card": cards[i],
            "live_published": sum(1 for _, p in svc.published_items(i) if not p.is_mock),
            "children": [c.name for c in svc.repo.list_campaigns() if c.source_campaign_id == i],
        }
        for i in ids
        if i in cards
    ]


@router.get("/campaigns/{campaign_id}/delete", response_class=HTMLResponse)
def campaign_delete_confirm(request: Request, campaign_id: str) -> HTMLResponse:
    """Confirmation page listing exactly what will be removed."""
    svc = _svc(request)
    preview = _delete_preview(svc, [campaign_id])
    if not preview:
        return _not_found(request, 0, "Campaign not found.")
    ctx = _base_ctx(request, current_step=0)
    ctx["preview"] = preview
    return templates.TemplateResponse(request, "confirm_delete.html", ctx)


@router.post("/campaigns/bulk-delete", response_model=None)
async def campaigns_bulk_delete(request: Request) -> Any:
    """Two-step bulk delete: first POST shows the confirmation page, second (confirmed=yes) deletes."""
    svc = _svc(request)
    form = await request.form()
    ids = [str(v) for v in form.getlist("campaign_ids")]
    if not ids:
        return _redirect("/campaigns", error="Select at least one campaign to delete.")
    if form.get("confirmed") != "yes":
        ctx = _base_ctx(request, current_step=0)
        ctx["preview"] = _delete_preview(svc, ids)
        return templates.TemplateResponse(request, "confirm_delete.html", ctx)
    deleted, errors = [], []
    for cid in ids:
        try:
            deleted.append(svc.delete_campaign(cid, actor="user")["name"])
        except ValueError as exc:
            errors.append(str(exc))
    return _redirect(
        "/campaigns",
        ok=f"Deleted {len(deleted)} campaign(s): {', '.join(deleted)}" if deleted else "",
        error=" ".join(errors),
    )


@router.post("/campaigns/{campaign_id}/delete")
def campaign_delete(request: Request, campaign_id: str, confirmed: str = Form("")) -> RedirectResponse:
    """Delete one campaign after confirmation."""
    svc = _svc(request)
    if confirmed != "yes":
        return RedirectResponse(url=f"/campaigns/{campaign_id}/delete", status_code=303)
    try:
        info = svc.delete_campaign(campaign_id, actor="user")
    except ValueError as exc:
        return _redirect(f"/campaigns/{campaign_id}", error=str(exc))
    return _redirect("/campaigns", ok=f"Deleted campaign “{info['name']}” and {info['content_items']} content item(s).")


def _new_campaign_ctx(
    request: Request,
    svc: MarketingService,
    form: dict[str, Any],
    pillar_values: list[int],
    format_values: dict[str, int],
    errors: list[str],
    rec: Any = None,
) -> dict[str, Any]:
    brand = svc.get_brand()
    ctx = _base_ctx(request, current_step=2, campaign_id=form.get("previous_campaign_id") or None, scoped=False)
    ctx.update(
        {
            "brand": brand,
            "campaigns": svc.repo.list_campaigns(),
            "live_llm_available": svc.settings.is_live_llm_enabled,
            "model_name": svc.settings.gemini_model,
            "judge_model": svc.settings.effective_judge_model,
            "form_errors": errors,
            "pillar_values": pillar_values,
            "format_values": format_values,
            "objective_options": brand.marketing_objectives + [p.objective for p in brand.content_pillars],
            "estimate": svc.estimate_generation(int(form.get("duration_days", 7) or 7)),
            "rec": rec,
            "form": form,
        }
    )
    return ctx


@router.get("/campaigns/new", response_class=HTMLResponse)
def campaign_new_form(request: Request, previous_campaign_id: str = "") -> HTMLResponse:
    """New campaign form; prefilled with the optimizer's mixes when continuing from a campaign."""
    svc = _svc(request)
    brand = svc.get_brand()
    today = date.today().isoformat()
    pillar_values = [p.target_share_pct for p in brand.content_pillars]
    format_values = dict(brand.format_mix)
    rec = None
    name = f"Week of {today}"
    objective = brand.marketing_objectives[0] if brand.marketing_objectives else ""
    prev = svc.repo.get_campaign(previous_campaign_id) if previous_campaign_id else None
    if prev is not None:
        rec = svc.compute_recommendations(prev.campaign_id)
        if rec.recommended_pillar_mix:
            pillar_values = [int(rec.recommended_pillar_mix.get(p.name, 0)) for p in brand.content_pillars]
            if sum(pillar_values) != 100:
                pillar_values = [p.target_share_pct for p in brand.content_pillars]
        if rec.recommended_format_mix:
            format_values = {k: int(v) for k, v in rec.recommended_format_mix.items()}
        name = f"{prev.name} — optimized"
        objective = prev.objective
    form = {
        "name": name,
        "objective_preset": objective,
        "objective_note": "",
        "duration_days": 7,
        "start_date": today,
        "previous_campaign_id": prev.campaign_id if prev else "",
    }
    return templates.TemplateResponse(
        request, "campaign_new.html", _new_campaign_ctx(request, svc, form, pillar_values, format_values, [], rec)
    )


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip() or default)
    except ValueError:
        return default


@router.post("/campaigns/new")
async def campaign_new_submit(request: Request) -> Any:
    """Validate form, plan the campaign, start the generation job, and redirect to its progress page."""
    svc = _svc(request)
    brand = svc.get_brand()
    form_data = await request.form()

    name = str(form_data.get("name", "")).strip()
    objective_preset = str(form_data.get("objective_preset", "")).strip()
    objective_note = str(form_data.get("objective_note", "")).strip()
    objective = f"{objective_preset} — {objective_note}" if objective_note and objective_preset else (objective_preset or objective_note)
    duration_days = _to_int(form_data.get("duration_days", "7"), 7)
    start_date = str(form_data.get("start_date", date.today().isoformat())).strip() or date.today().isoformat()
    audiences = [str(a) for a in form_data.getlist("audiences")]
    previous_campaign_id = str(form_data.get("previous_campaign_id", "")).strip()
    mode = str(form_data.get("mode", "live" if svc.settings.is_live_llm_enabled else "offline_demo")).strip()

    pillar_values = [_to_int(form_data.get(f"pillar_{idx}", "0")) for idx in range(len(brand.content_pillars))]
    if any(f"mix_{k}" in form_data for k in ("reel", "carousel", "feed_post")):
        format_values = {k: _to_int(form_data.get(f"mix_{k}", "0")) for k in ("reel", "carousel", "feed_post")}
    else:
        format_values = dict(brand.format_mix)

    errors: list[str] = []
    if len(name) < 3:
        errors.append("Campaign name must be at least 3 characters.")
    if len(objective) < 5:
        errors.append("Describe the campaign objective (at least 5 characters).")
    if not 1 <= duration_days <= 30:
        errors.append("Duration must be between 1 and 30 days.")
    if sum(pillar_values) != 100:
        errors.append(f"Pillar mix must sum to 100% (currently {sum(pillar_values)}%).")
    if sum(format_values.values()) <= 0:
        errors.append("Format mix needs at least one format with a weight above 0.")
    if not audiences:
        errors.append("Select at least one target audience.")
    if mode == "live" and not svc.settings.is_live_llm_enabled:
        errors.append("Live LLM mode requires GEMINI_API_KEY in .env.")

    form = {
        "name": name,
        "objective_preset": objective_preset,
        "objective_note": objective_note,
        "duration_days": duration_days,
        "start_date": start_date,
        "previous_campaign_id": previous_campaign_id,
    }
    if errors:
        rec = svc.compute_recommendations(previous_campaign_id) if previous_campaign_id else None
        return templates.TemplateResponse(
            request,
            "campaign_new.html",
            _new_campaign_ctx(request, svc, form, pillar_values, format_values, errors, rec),
            status_code=400,
        )

    insights: list[str] = []
    posting_times: dict[str, str] | None = None
    if previous_campaign_id:
        rec = svc.get_recommendations(previous_campaign_id)
        insights = rec.action_items
        posting_times = rec.recommended_posting_times or None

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
            pillar_mix={p.name: float(v) for p, v in zip(brand.content_pillars, pillar_values)},
            format_mix={k: float(v) for k, v in format_values.items()},
            posting_time_by_format=posting_times,
            source_campaign_id=previous_campaign_id or None,
        )
    except Exception as exc:  # noqa: BLE001
        return templates.TemplateResponse(
            request,
            "campaign_new.html",
            _new_campaign_ctx(
                request, svc, form, pillar_values, format_values, [f"Planning failed: {str(exc)[:300]}"]
            ),
            status_code=502,
        )
    return RedirectResponse(url=f"/jobs/{job.job_id}", status_code=303)


@router.get("/campaigns/{campaign_id}", response_class=HTMLResponse)
def campaign_overview(request: Request, campaign_id: str) -> HTMLResponse:
    """Campaign hub: calendar, progress through the loop, and the next action."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return _not_found(request, 2, f"Campaign '{campaign_id}' not found.")

    items = svc.repo.list_content_for_campaign(campaign_id)
    by_slot = {i.calendar_item_id: i for i in items}
    calendar_rows = []
    for slot in campaign.calendar_items:
        item = by_slot.get(slot.item_id)
        avg_score = None
        label = "Queued"
        if item is not None:
            label = display_status_for_item(item)
            ev = svc.repo.get_latest_evaluation(item.content_id)
            avg_score = ev.scores.average_score if ev else None
        calendar_rows.append({"slot": slot, "item": item, "status_label": label, "avg_score": avg_score})

    p = _campaign_progress(svc, campaign_id)
    if p["job_running"]:
        next_label, next_url = "Watch generation", f"/jobs/{p['job'].job_id}"
    elif p["pending"] > 0:
        next_label, next_url = f"Review {p['pending']} item(s)", f"/campaigns/{campaign_id}/review"
    elif p["approved"] > 0:
        next_label, next_url = f"Publish {p['approved']} approved", f"/campaigns/{campaign_id}/publish"
    elif p["published"] > 0 and p["measured"] == 0:
        next_label, next_url = "Load results", f"/campaigns/{campaign_id}/results"
    elif p["measured"] > 0:
        next_label, next_url = "Improve: plan next campaign", f"/campaigns/{campaign_id}/improve"
    else:
        next_label, next_url = "Open review queue", f"/campaigns/{campaign_id}/review"

    source = svc.repo.get_campaign(campaign.source_campaign_id) if campaign.source_campaign_id else None
    ctx = _base_ctx(request, current_step=2, campaign_id=campaign_id)
    ctx.update(
        {
            "campaign": campaign,
            "source_campaign": source,
            "items": items,
            "calendar_rows": calendar_rows,
            "approved_count": p["approved"] + p["published"],
            "published_count": p["published"],
            "progress": p,
            "next_action_label": next_label,
            "next_action_url": next_url,
            "latest_job": p["job"],
        }
    )
    return templates.TemplateResponse(request, "campaign_overview.html", ctx)


# --------------------------------------------------------------------------- jobs


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str) -> HTMLResponse:
    """Live job progress page."""
    svc = _svc(request)
    job, job_items = svc.get_job(job_id)
    if job is None:
        return _not_found(request, 3, f"Job '{job_id}' not found.")
    ctx = _base_ctx(request, current_step=3, campaign_id=job.campaign_id)
    ctx.update(
        {
            "job": job,
            "job_items": job_items,
            "is_terminal": job.status in _TERMINAL,
            "judge_model": svc.settings.effective_judge_model,
            "is_live": svc.settings.is_live_llm_enabled,
        }
    )
    return templates.TemplateResponse(request, "job_progress.html", ctx)


@router.get("/jobs/{job_id}/partial", response_class=HTMLResponse)
def job_partial(request: Request, job_id: str) -> HTMLResponse:
    """HTMX polling partial for job progress."""
    svc = _svc(request)
    job, job_items = svc.get_job(job_id)
    if job is None:
        return HTMLResponse("<p class='error-text'>Job not found.</p>", status_code=404)
    return templates.TemplateResponse(
        request,
        "_job_status.html",
        {"request": request, "job": job, "job_items": job_items, "is_terminal": job.status in _TERMINAL},
    )


@router.post("/jobs/{job_id}/cancel")
def job_cancel(request: Request, job_id: str) -> RedirectResponse:
    """Cancel a running job."""
    _svc(request).cancel_job(job_id, actor="user")
    return _redirect(f"/jobs/{job_id}", ok="Cancellation requested")


@router.post("/jobs/{job_id}/retry")
def job_retry(request: Request, job_id: str) -> RedirectResponse:
    """Retry failed slots inside a job."""
    _svc(request).retry_failed_items(job_id, actor="user")
    return _redirect(f"/jobs/{job_id}", ok="Retrying failed items")


# --------------------------------------------------------------------------- review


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
        return _not_found(request, 4, "Campaign not found.")
    rows = svc.list_review_items(
        campaign_id=campaign_id,
        status=status or None,
        content_format=content_format or None,
        pillar=pillar or None,
        validation_failed=bool(validation_failed),
        score_below_threshold=bool(score_below_threshold),
    )
    ctx = _base_ctx(request, current_step=4, campaign_id=campaign_id)
    ctx.update(
        {
            "campaign": campaign,
            "brand": svc.get_brand(),
            "rows": rows,
            "pass_threshold": svc.settings.eval_pass_threshold,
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
    """Approve selected items; items failing blocking checks are skipped and reported."""
    svc = _svc(request)
    form_data = await request.form()
    ids = [str(x) for x in form_data.getlist("content_ids")]
    if not ids:
        return _redirect(f"/campaigns/{campaign_id}/review", error="Select at least one item to approve.")
    approved, skipped = 0, 0
    for cid in ids:
        try:
            svc.approve(cid, reviewer="user", feedback="Bulk approved")
            approved += 1
        except ApprovalBlockedError:
            skipped += 1
    msg = f"Approved {approved} item(s)."
    if skipped:
        msg += f" Skipped {skipped} that fail blocking checks."
    return _redirect(f"/campaigns/{campaign_id}/review", ok=msg)


@router.get("/content/{content_id}", response_class=HTMLResponse)
def review_item(request: Request, content_id: str) -> HTMLResponse:
    """Main working review page."""
    svc = _svc(request)
    item = svc.repo.get_content_item(content_id)
    if item is None:
        return _not_found(request, 4, f"Content '{content_id}' not found.")

    siblings = sorted(svc.repo.list_content_for_campaign(item.campaign_id), key=lambda s: s.day_number)
    ids = [s.content_id for s in siblings]
    idx = ids.index(content_id) if content_id in ids else -1
    prev_id = ids[idx - 1] if idx > 0 else None
    next_id = ids[idx + 1] if 0 <= idx < len(ids) - 1 else None
    # "Approve and next" jumps to the next item that still needs a decision
    next_pending_id = next(
        (
            s.content_id
            for s in siblings[idx + 1 :] + siblings[:idx]
            if display_status_for_item(s) in ("Ready for review", "Validation failed", "Revision requested")
        ),
        None,
    )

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
    pub = svc.repo.get_latest_publishing_result(content_id)
    media = svc.repo.get_content_media(content_id)

    ctx = _base_ctx(request, current_step=4, campaign_id=item.campaign_id)
    ctx.update(
        {
            "item": item,
            "brand": brand,
            "status_label": display_status_for_item(item),
            "prev_id": prev_id,
            "next_id": next_id,
            "next_pending_id": next_pending_id,
            "position": idx + 1,
            "total_items": len(ids),
            "validation": val,
            "evaluation": ev,
            "judge_model": (ev.judge_model if ev and ev.judge_model else svc.settings.effective_judge_model),
            "latest_approval": latest_approval,
            "approval_voided": approval_voided,
            "publishing": pub,
            "media": media,
            "media_rule": format_rule_text(item.content_format),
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
    """Approve content item and optionally advance to the next item needing review."""
    svc = _svc(request)
    try:
        svc.approve(content_id, reviewer="user", feedback=feedback)
    except ApprovalBlockedError as exc:
        return _redirect(f"/content/{content_id}", error=str(exc))
    if next_id:
        return _redirect(f"/content/{next_id}", ok="Approved previous item")
    item = svc.repo.get_content_item(content_id)
    remaining = (
        sum(
            1
            for i in svc.repo.list_content_for_campaign(item.campaign_id)
            if display_status_for_item(i) in ("Ready for review", "Validation failed", "Revision requested")
        )
        if item
        else 0
    )
    if item and remaining == 0:
        return _redirect(f"/campaigns/{item.campaign_id}/publish", ok="Approved. All items reviewed — ready to publish.")
    return _redirect(f"/content/{content_id}", ok="Approved")


@router.post("/content/{content_id}/reject")
def action_reject(request: Request, content_id: str, reason: str = Form(...)) -> RedirectResponse:
    """Reject content item with required reason."""
    try:
        _svc(request).reject(content_id, reason=reason, reviewer="user")
    except ValueError as exc:
        return _redirect(f"/content/{content_id}", error=str(exc))
    return _redirect(f"/content/{content_id}", ok="Rejected")


@router.post("/content/{content_id}/request-revision")
def action_request_revision(request: Request, content_id: str, note: str = Form(...)) -> RedirectResponse:
    """Request revision and regenerate item with reviewer note."""
    try:
        _svc(request).request_revision(content_id, note=note, reviewer="user")
    except Exception as exc:  # noqa: BLE001
        return _redirect(f"/content/{content_id}", error=str(exc)[:200])
    return _redirect(f"/content/{content_id}", ok="Revised with your note, re-checked, and reset for review")


@router.post("/content/{content_id}/regenerate")
def action_regenerate(request: Request, content_id: str, instruction: str = Form("")) -> RedirectResponse:
    """Regenerate a single content item."""
    try:
        _svc(request).regenerate_item(content_id, instruction=instruction, actor="user")
    except Exception as exc:  # noqa: BLE001
        return _redirect(f"/content/{content_id}", error=str(exc)[:200])
    return _redirect(f"/content/{content_id}", ok="Regenerated and re-scored")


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
        return _redirect(f"/content/{content_id}", error=str(exc)[:200])
    return _redirect(f"/content/{content_id}", ok="Saved. Approval reset because the content changed")


# --------------------------------------------------------------------------- publish


@router.get("/campaigns/{campaign_id}/publish", response_class=HTMLResponse)
def publish_page(request: Request, campaign_id: str) -> HTMLResponse:
    """Publish page showing approval state, quota, and the Graph API request plan."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return _not_found(request, 5, "Campaign not found.")
    rows = []
    ready_count = 0
    needs_media = 0
    for item in sorted(svc.repo.list_content_for_campaign(campaign_id), key=lambda i: i.day_number):
        is_apr = svc.approval_manager.is_approved(item.content_id)
        pub = svc.repo.get_latest_publishing_result(item.content_id)
        media = svc.repo.get_content_media(item.content_id)
        media_problems = selection_problems(item.content_format, media)
        unpublished = pub is None or pub.status != PublishingStatus.PUBLISHED
        if unpublished and media_problems:
            needs_media += 1
        if is_apr and unpublished and not media_problems:
            ready_count += 1
        rows.append(
            {
                "item": item,
                "status_label": display_status_for_item(item),
                "is_approved": is_apr,
                "publishing": pub,
                "media": media,
                "media_problems": media_problems,
                "media_rule": format_rule_text(item.content_format),
                "unpublished": unpublished,
            }
        )
    ctx = _base_ctx(request, current_step=5, campaign_id=campaign_id)
    ctx.update(
        {
            "campaign": campaign,
            "rows": rows,
            "ready_to_publish_count": ready_count,
            "needs_media_count": needs_media,
            "pool_size": len(svc.list_media()),
            "published_last_24h": svc.count_published_last_24h(),
            "daily_limit": svc.settings.ig_daily_publish_limit,
            "meta_enabled": svc.settings.is_live_meta_enabled,
            "graph_version": svc.settings.meta_graph_version,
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
        return _redirect("/campaigns", error="Item not found")
    if svc.is_live_publishing and confirmed_live != "1":
        ctx = _base_ctx(request, current_step=5, campaign_id=item.campaign_id)
        ctx["item"] = item
        ctx["media"] = svc.repo.get_content_media(content_id)
        ctx["media_public_urls"] = [public_url(a, svc.settings.public_base_url) for a in ctx["media"]]
        return templates.TemplateResponse(request, "confirm_live_publish.html", ctx)
    res = svc.publish_item(content_id, actor="user")
    target = f"/campaigns/{item.campaign_id}/publish"
    if res.status == PublishingStatus.PUBLISHED:
        return _redirect(target, ok=f"Day {item.day_number} published ({res.media_id})")
    return _redirect(target, error=res.error_message or "Blocked")


@router.post("/campaigns/{campaign_id}/publish-approved")
def action_publish_all(request: Request, campaign_id: str, confirmed_live: str = Form("")) -> Any:
    """Publish all approved items in a campaign (live mode asks for confirmation first)."""
    svc = _svc(request)
    if svc.is_live_publishing and confirmed_live != "1":
        ctx = _base_ctx(request, current_step=5, campaign_id=campaign_id)
        ctx["item"] = None
        ctx["campaign_id"] = campaign_id
        return templates.TemplateResponse(request, "confirm_live_publish.html", ctx)
    results = svc.publish_all_approved(campaign_id, actor="user")
    ok_count = sum(1 for r in results if r.status == PublishingStatus.PUBLISHED)
    blocked = [r for r in results if r.status != PublishingStatus.PUBLISHED]
    if blocked:
        return _redirect(
            f"/campaigns/{campaign_id}/publish",
            ok=f"Published {ok_count} item(s)" if ok_count else "",
            error=f"{len(blocked)} item(s) not published: {blocked[0].error_message}",
        )
    return _redirect(f"/campaigns/{campaign_id}/results", ok=f"Published {ok_count} item(s). Next: load results.")


# --------------------------------------------------------------------------- media pool


def _safe_next(url: str, default: str) -> str:
    """Only allow same-site relative redirect targets."""
    return url if url.startswith("/") and not url.startswith("//") else default


@router.get("/media", response_class=HTMLResponse)
def media_pool_page(request: Request, kind: str = "") -> HTMLResponse:
    """Image / video pool: add by public URL or upload, preview, delete."""
    svc = _svc(request)
    kind_filter = MediaKind(kind) if kind in ("image", "video") else None
    assets = svc.list_media(kind_filter)
    all_assets = svc.list_media() if kind_filter else assets
    ctx = _base_ctx(request, current_step=0)
    ctx.update(
        {
            "assets": assets,
            "kind_filter": kind,
            "usage": svc.repo.media_usage_counts(),
            "image_count": sum(1 for a in all_assets if a.kind == MediaKind.IMAGE),
            "video_count": sum(1 for a in all_assets if a.kind == MediaKind.VIDEO),
            "public_base_url": svc.settings.public_base_url,
            "publishing_live": svc.is_live_publishing,
            "media_dir": svc.settings.media_dir,
            "next_url": _safe_next(request.query_params.get("next", ""), ""),
        }
    )
    return templates.TemplateResponse(request, "media.html", ctx)


@router.post("/media/add-url")
def media_add_url(
    request: Request,
    kind: str = Form(...),
    url: str = Form(...),
    label: str = Form(""),
    tags: str = Form(""),
    next: str = Form(""),
) -> RedirectResponse:
    """Add a publicly hosted image or video to the pool."""
    back = _safe_next(next, "/media")
    try:
        if kind not in ("image", "video"):
            raise MediaError("Choose image or video.")
        asset = _svc(request).add_media_url(MediaKind(kind), url, label=label, tags=tags)
    except MediaError as exc:
        return _redirect(back, error=str(exc))
    return _redirect(back, ok=f"Added {asset.kind.value} to the media pool.")


@router.post("/media/upload")
def media_upload(
    request: Request,
    files: list[UploadFile] = File(...),
    label: str = Form(""),
    tags: str = Form(""),
    next: str = Form(""),
) -> RedirectResponse:
    """Upload one or more JPEG / MP4 / MOV files into the pool."""
    back = _safe_next(next, "/media")
    svc = _svc(request)
    added, errors = 0, []
    for f in files:
        if not f.filename:
            continue
        try:
            svc.add_media_upload(f.filename, f.file, label=label if len(files) == 1 else "", tags=tags)
            added += 1
        except MediaError as exc:
            errors.append(f"{f.filename}: {exc}")
    if not added and not errors:
        return _redirect(back, error="Choose at least one file to upload.")
    return _redirect(back, ok=f"Uploaded {added} file(s)." if added else "", error="; ".join(errors))


@router.post("/media/scan")
def media_scan(request: Request, include_removed: str = Form(""), next: str = Form("")) -> RedirectResponse:
    """Register every JPEG / MP4 / MOV in MEDIA_DIR that is not in the pool yet (files are used in place)."""
    back = _safe_next(next, "/media")
    report = _svc(request).scan_media_dir(actor="user", include_removed=bool(include_removed))
    parts = [f"Scanned {report.folder}: added {len(report.added)} file(s)"]
    if report.already_in_pool:
        parts.append(f"{report.already_in_pool} already in the library")
    if report.ignored:
        parts.append(f"{report.ignored} previously removed (skipped)")
    problems = [f"{name}: {why}" for name, why in report.rejected[:5]]
    if len(report.rejected) > 5:
        problems.append(f"and {len(report.rejected) - 5} more")
    if report.missing_files:
        problems.append(f"{len(report.missing_files)} library file(s) no longer exist on disk: {', '.join(report.missing_files[:3])}")
    return _redirect(back, ok=", ".join(parts) + ".", error=("Skipped " + "; ".join(problems)) if problems else "")


@router.post("/media/{asset_id}/delete")
def media_delete(request: Request, asset_id: str, next: str = Form("")) -> RedirectResponse:
    """Delete an asset from the pool (unpublished posts using it lose that selection)."""
    back = _safe_next(next, "/media")
    try:
        _svc(request).delete_media(asset_id)
    except MediaError as exc:
        return _redirect(back, error=str(exc))
    return _redirect(back, ok="Media removed from the pool.")


@router.get("/content/{content_id}/media", response_class=HTMLResponse)
def choose_media_page(request: Request, content_id: str) -> HTMLResponse:
    """Pick, for one post, which pool images / video it publishes with."""
    svc = _svc(request)
    item = svc.repo.get_content_item(content_id)
    if item is None:
        return _not_found(request, 5, f"Content '{content_id}' not found.")
    kind, lo, hi = format_rule(item.content_format)
    selected = svc.repo.get_content_media(content_id)
    order = {a.asset_id: i + 1 for i, a in enumerate(selected)}
    pub = svc.repo.get_latest_publishing_result(content_id)
    ctx = _base_ctx(request, current_step=5, campaign_id=item.campaign_id)
    ctx.update(
        {
            "item": item,
            "assets": svc.list_media(kind),
            "other_kind_count": len(svc.list_media(MediaKind.VIDEO if kind == MediaKind.IMAGE else MediaKind.IMAGE)),
            "kind": kind.value,
            "min_count": lo,
            "max_count": hi,
            "multi": hi > 1,
            "rule_text": format_rule_text(item.content_format),
            "selected": selected,
            "order": order,
            "problems": selection_problems(item.content_format, selected),
            "locked": bool(pub and pub.status == PublishingStatus.PUBLISHED),
            "next_url": _safe_next(request.query_params.get("next", ""), f"/campaigns/{item.campaign_id}/publish"),
        }
    )
    return templates.TemplateResponse(request, "choose_media.html", ctx)


@router.post("/content/{content_id}/media")
async def choose_media_submit(request: Request, content_id: str) -> RedirectResponse:
    """Save a post's ordered media selection (carousel order comes from the position fields)."""
    svc = _svc(request)
    form = await request.form()
    item = svc.repo.get_content_item(content_id)
    back_default = f"/campaigns/{item.campaign_id}/publish" if item else "/campaigns"
    back = _safe_next(str(form.get("next", "")), back_default)
    picked = [str(v) for v in form.getlist("asset_id")]

    def _pos(aid: str, idx: int) -> tuple[int, int]:
        raw = str(form.get(f"pos_{aid}", "")).strip()
        return (int(raw) if raw.isdigit() else 10_000, idx)

    ordered = [aid for aid, _ in sorted(((a, _pos(a, i)) for i, a in enumerate(picked)), key=lambda t: t[1])]
    try:
        chosen = svc.set_content_media(content_id, ordered)
    except MediaError as exc:
        return _redirect(f"/content/{content_id}/media?{urlencode({'next': back})}", error=str(exc))
    day = item.day_number if item else "?"
    return _redirect(back, ok=f"Day {day}: {len(chosen)} media item(s) selected.")


# --------------------------------------------------------------------------- results & improve


@router.get("/campaigns/{campaign_id}/results", response_class=HTMLResponse)
def results_page(request: Request, campaign_id: str) -> HTMLResponse:
    """Engagement metrics and breakdowns for published items."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return _not_found(request, 6, "Campaign not found.")
    metrics = svc.repo.list_metrics_for_campaign(campaign_id)
    summary = svc.run_analysis(campaign_id)
    by_day = {i.content_id: i.day_number for i in svc.repo.list_content_for_campaign(campaign_id)}
    published = svc.published_items(campaign_id)
    parent = svc.repo.get_campaign(campaign.source_campaign_id) if campaign.source_campaign_id else None
    parent_summary = svc.run_analysis(parent.campaign_id) if parent else None
    if parent_summary is not None and parent_summary.total_items == 0:
        parent_summary = None
    chart_ctx: dict[str, Any] = {}
    if summary.total_items:
        ref = summary.average_save_rate
        chart_ctx = {
            "pillar_chart": charts.bar_chart(summary.by_pillar, reference=ref, reference_label="Campaign average"),
            "format_chart": charts.bar_chart(summary.by_format, reference=ref, reference_label="Campaign average"),
            "hour_chart": charts.bar_chart(summary.by_format_hour, reference=ref, reference_label="Campaign average"),
            "cta_chart": charts.bar_chart(summary.by_cta_intent, reference=ref, reference_label="Campaign average")
            if summary.by_cta_intent else None,
            "eng_pillar_chart": charts.bar_chart(summary.by_pillar, metric="avg_engagement_rate",
                                                 reference=summary.average_engagement_rate,
                                                 reference_label="Campaign average"),
            "item_chart": charts.bar_chart(
                {f"Day {by_day.get(m.content_id, '?')} · {m.content_format.value}": {
                    "avg_save_rate": round(m.saves / m.reach * 100, 2) if m.reach else 0.0,
                    "avg_engagement_rate": round((m.likes + m.comments + m.saves + m.shares) / m.reach * 100, 2) if m.reach else 0.0,
                    "avg_reach": m.reach,
                } for m in metrics},
                reference=ref, reference_label="Campaign average", limit=30,
            ),
            "best": _best_cards(summary),
            "pillar_mix": charts.mix_bar(campaign.pillar_mix) if campaign.pillar_mix else [],
            "format_mix": charts.mix_bar(campaign.format_mix) if campaign.format_mix else [],
        }
        if parent_summary is not None:
            chart_ctx["vs_parent"] = charts.compare_chart(
                {"Save rate": parent_summary.average_save_rate, "Engagement rate": parent_summary.average_engagement_rate},
                {"Save rate": summary.average_save_rate, "Engagement rate": summary.average_engagement_rate},
                before_label=parent.name, after_label=campaign.name,
            )
            chart_ctx["vs_parent_format"] = charts.compare_chart(
                {k: v["avg_save_rate"] for k, v in parent_summary.by_format.items()},
                {k: v["avg_save_rate"] for k, v in summary.by_format.items()},
                before_label=parent.name, after_label=campaign.name,
            )
    ctx = _base_ctx(request, current_step=6, campaign_id=campaign_id)
    ctx.update(chart_ctx)
    ctx.update(
        {
            "parent": parent,
            "parent_summary": parent_summary,
            "campaign": campaign,
            "metrics": sorted(metrics, key=lambda m: m.content_id),
            "summary": summary,
            "published_count": len(published),
            "live_published_count": sum(1 for _, p in published if not p.is_mock and p.media_id),
            "meta_enabled": svc.settings.is_live_meta_enabled,
            "live_insights": svc.settings.is_live_meta_enabled and any(not p.is_mock for _, p in published),
        }
    )
    return templates.TemplateResponse(request, "results.html", ctx)


@router.post("/campaigns/{campaign_id}/results/ingest")
def action_ingest_metrics(request: Request, campaign_id: str, source: str = Form("auto")) -> RedirectResponse:
    """Load engagement metrics for published items from live Instagram Insights or the simulator."""
    target = f"/campaigns/{campaign_id}/results"
    svc = _svc(request)
    if not svc.published_items(campaign_id):
        return _redirect(target, error="Nothing to measure yet: publish approved items first.")
    report = svc.ingest_metrics_report(campaign_id, actor="user", source=source if source in METRIC_SOURCES else "auto")
    notes = []
    if report.skipped_not_live:
        notes.append(f"{report.skipped_not_live} dry-run post(s) have no live Instagram data")
    if report.failed:
        notes.append(f"Insights failed for {len(report.failed)} post(s): {report.failed[0][1]}")
    errors = "; ".join(([report.error] if report.error else []) + notes)
    if not report.metrics:
        return _redirect(target, error=errors or "No metrics could be loaded.")
    parts = []
    if report.real_count:
        parts.append(f"{report.real_count} from live Instagram Insights")
    if report.synthetic_count:
        parts.append(f"{report.synthetic_count} synthetic (simulated audience)")
    return _redirect(target, ok=f"Loaded metrics: {', '.join(parts)}.", error=errors)


@router.get("/campaigns/{campaign_id}/improve", response_class=HTMLResponse)
def improve_page(request: Request, campaign_id: str) -> HTMLResponse:
    """Optimization recommendations for the next campaign (read-only view)."""
    svc = _svc(request)
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        return _not_found(request, 7, "Campaign not found.")
    rec = svc.compute_recommendations(campaign_id)
    brand = svc.get_brand()
    current_pillar = campaign.pillar_mix or {p.name: float(p.target_share_pct) for p in brand.content_pillars}
    current_format = campaign.format_mix or {k: float(v) for k, v in brand.format_mix.items()}
    total_p = sum(current_pillar.values()) or 1.0
    total_f = sum(current_format.values()) or 1.0
    children = [c for c in svc.repo.list_campaigns() if c.source_campaign_id == campaign_id]
    ctx = _base_ctx(request, current_step=7, campaign_id=campaign_id)
    ctx.update(
        {
            "campaign": campaign,
            "rec": rec,
            "current_pillar_mix": {k: round(v * 100 / total_p) for k, v in current_pillar.items()},
            "current_format_mix": {k: round(v * 100 / total_f) for k, v in current_format.items()},
            "measured_count": len(svc.repo.list_metrics_for_campaign(campaign_id)),
            "follow_ups": children,
            "pillar_compare": charts.compare_chart(
                {k: round(v * 100 / total_p) for k, v in current_pillar.items()},
                rec.recommended_pillar_mix or {}, before_label="Current", after_label="Recommended"),
            "format_compare": charts.compare_chart(
                {k: round(v * 100 / total_f) for k, v in current_format.items()},
                rec.recommended_format_mix or {}, before_label="Current", after_label="Recommended"),
        }
    )
    return templates.TemplateResponse(request, "improve.html", ctx)


@router.post("/campaigns/{campaign_id}/next")
def action_next_campaign(request: Request, campaign_id: str, duration_days: int = Form(7)) -> RedirectResponse:
    """One-click loop closure: plan and generate the follow-up campaign from the recommendation."""
    svc = _svc(request)
    if svc.repo.get_campaign(campaign_id) is None:
        return _redirect("/campaigns", error="Campaign not found")
    try:
        _, job = svc.create_next_campaign(campaign_id, duration_days=duration_days, actor="user")
    except Exception as exc:  # noqa: BLE001
        return _redirect(f"/campaigns/{campaign_id}/improve", error=f"Could not start next campaign: {str(exc)[:200]}")
    return RedirectResponse(url=f"/jobs/{job.job_id}", status_code=303)


# --------------------------------------------------------------------------- benchmarks / settings / activity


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
            "benchmark_status": svc.repo.get_setting("benchmark_status", ""),
        }
    )
    return templates.TemplateResponse(request, "benchmarks.html", ctx)


@router.post("/benchmarks/run")
def action_run_benchmark(request: Request, mode: str = Form("offline")) -> RedirectResponse:
    """Run the benchmark in a background thread (live runs take minutes on the free tier)."""
    svc = _svc(request)
    if not _benchmark_lock.acquire(blocking=False):
        return _redirect("/benchmarks", error="A benchmark is already running.")

    def _run() -> None:
        try:
            svc.repo.set_setting("benchmark_status", f"running ({mode}) since {datetime.now(timezone.utc).isoformat()[:19]}Z")
            svc.run_benchmark(mode=mode)
            svc.repo.set_setting("benchmark_status", f"last run ({mode}) finished {datetime.now(timezone.utc).isoformat()[:19]}Z")
        except Exception as exc:  # noqa: BLE001
            svc.repo.set_setting("benchmark_status", f"last run ({mode}) failed: {str(exc)[:200]}")
        finally:
            _benchmark_lock.release()

    threading.Thread(target=_run, daemon=True).start()
    return _redirect("/benchmarks", ok=f"Benchmark ({mode}) started in the background. Refresh to see results.")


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
    ctx["live_publishing"] = svc.is_live_publishing
    return templates.TemplateResponse(request, "settings.html", ctx)


@router.post("/settings/test-connection")
def test_connection(request: Request) -> RedirectResponse:
    """Test the generator and judge models without exposing secrets."""
    svc = _svc(request)
    results = []
    models = [svc.settings.gemini_model]
    if svc.settings.uses_separate_judge:
        models.append(svc.settings.effective_judge_model)
    try:
        for model in models:
            client = create_llm_client(svc.settings.gemini_api_key, model)
            resp = client.generate_json('Return JSON: {"ok": true}', task_type="healthcheck")
            results.append(f"{model or resp.mode}: OK in {resp.latency_ms} ms")
        return _redirect("/settings", ok="; ".join(results) if svc.settings.is_live_llm_enabled else "Offline demo mode (no API key)")
    except Exception as exc:  # noqa: BLE001
        return _redirect("/settings", error=("; ".join(results) + " | " if results else "") + str(exc)[:200])


@router.post("/settings/test-public-url")
def test_public_url(request: Request) -> RedirectResponse:
    """Check that PUBLIC_BASE_URL reaches *this* app from the internet and that a media file is fetchable."""
    import httpx

    from app.media.pool import public_url as media_public_url
    from app.schemas.media import MediaSource
    from app.web.main import SERVED_BY_HEADER, SERVED_BY_VALUE

    svc = _svc(request)
    base = svc.settings.public_base_url
    if not base:
        return _redirect("/settings", error="PUBLIC_BASE_URL is not set. Start the app with scripts/run_public.py to get one.")
    if not base.startswith("https://"):
        return _redirect("/settings", error=f"PUBLIC_BASE_URL must be HTTPS for Instagram: {base}")
    try:
        with httpx.Client(timeout=15, follow_redirects=True) as client:
            probe = client.get(f"{base}/media-files/__instabay_probe__")
            if probe.headers.get(SERVED_BY_HEADER) != SERVED_BY_VALUE:
                return _redirect("/settings", error=f"{base} answered (HTTP {probe.status_code}) but not from this app. Is the tunnel pointing at the right port?")
            msg = f"{base} reaches this app"
            local = next((a for a in svc.list_media() if a.source == MediaSource.UPLOAD), None)
            if local is None:
                return _redirect("/settings", ok=msg + ". Add a file to the media library to test a real download.")
            res = client.get(media_public_url(local, base))
            if res.status_code != 200:
                return _redirect("/settings", error=msg + f", but {local.filename} returned HTTP {res.status_code}.")
            return _redirect("/settings", ok=msg + f" and serves {local.filename} ({len(res.content) // 1024} KB) — Instagram can fetch your files.")
    except httpx.HTTPError as exc:
        return _redirect("/settings", error=f"Could not reach {base}: {str(exc)[:160]}")


@router.get("/activity", response_class=HTMLResponse)
def activity_page(request: Request) -> HTMLResponse:
    """Full immutable audit trail."""
    svc = _svc(request)
    ctx = _base_ctx(request, current_step=0)
    ctx["events"] = svc.list_audit_events(limit=200)
    return templates.TemplateResponse(request, "activity.html", ctx)


