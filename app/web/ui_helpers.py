"""Small view helpers registered as Jinja2 filters for status badges, timestamps, and audit events."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi.templating import Jinja2Templates


_BADGE_MAP: dict[str, str] = {
    "Ready for review": "badge-warn",
    "Validation failed": "badge-bad",
    "Needs revision": "badge-warn",
    "Revision requested": "badge-warn",
    "Draft": "badge-muted",
    "Approved": "badge-ok",
    "Rejected": "badge-bad",
    "Scheduled": "badge-info",
    "Publishing": "badge-info",
    "Published (dry run)": "badge-info",
    "Published (live)": "badge-info",
    "Published": "badge-info",
    "published": "badge-info",
    "Publish failed": "badge-bad",
    "blocked": "badge-bad",
    "failed": "badge-bad",
    "Queued": "badge-muted",
    "Running": "badge-info",
    "Generating": "badge-info",
    "Validating": "badge-info",
    "Evaluating": "badge-info",
    "Revising": "badge-warn",
    "Done": "badge-ok",
    "Done with errors": "badge-warn",
    "Failed": "badge-bad",
    "Cancelled": "badge-muted",
}

_EVENT_LABELS: dict[str, str] = {
    "campaign_job_created": "Started campaign generation",
    "job_cancelled": "Cancelled generation job",
    "job_cancel_requested": "Requested job cancellation",
    "job_retry_failed": "Retried failed generation slots",
    "job_slot_failed": "Generation slot failed",
    "job_finished": "Finished generation job",
    "content_approved": "Approved content",
    "content_rejected": "Rejected content",
    "revision_requested": "Requested content revision",
    "content_edited": "Edited content manually",
    "content_regenerated": "Regenerated content",
    "publish_attempt": "Attempted publish",
    "metrics_ingested": "Loaded engagement metrics",
    "optimization_generated": "Generated optimization recommendations",
    "brand_updated": "Updated brand identity",
    "brand_generated": "Generated brand identity draft",
    "brand_generate_requested": "Requested brand draft",
    "unhandled_error": "Recorded unexpected error",
}


def status_badge_class(label: str) -> str:
    """Map a status label to a semantic CSS badge class."""
    return _BADGE_MAP.get(str(label).strip(), "badge-muted")


def humanize_event(ev: Any) -> str:
    """Turn an AuditEvent (or dict) into a plain human-readable sentence."""
    if isinstance(ev, dict):
        event_name = str(ev.get("event", "event"))
        entity_type = str(ev.get("entity_type", ""))
        entity_id = str(ev.get("entity_id", ""))
        detail_raw = ev.get("detail_json", "{}")
    else:
        event_name = str(getattr(ev, "event", "event"))
        entity_type = str(getattr(ev, "entity_type", ""))
        entity_id = str(getattr(ev, "entity_id", ""))
        detail_raw = getattr(ev, "detail_json", "{}")

    detail: dict[str, Any] = {}
    if isinstance(detail_raw, str) and detail_raw.strip():
        try:
            parsed = json.loads(detail_raw)
            if isinstance(parsed, dict):
                detail = parsed
        except (json.JSONDecodeError, TypeError, ValueError):
            detail = {}

    base = _EVENT_LABELS.get(event_name, event_name.replace("_", " ").capitalize())
    if event_name == "publish_attempt":
        status = detail.get("status", "")
        if status == "published":
            return f"Published {entity_id}"
        if status:
            return f"Publish {status} for {entity_id}"
    if event_name == "job_finished":
        done = detail.get("done")
        if done is not None:
            return f"Finished generation job ({done} done)"
    if entity_type and entity_id:
        return f"{base} ({entity_type} {entity_id})"
    return base


def time_ago(ts_iso: str) -> str:
    """Format an ISO-8601 timestamp as relative time or YYYY-MM-DD for older entries."""
    if not ts_iso:
        return "-"
    try:
        dt = datetime.fromisoformat(str(ts_iso).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta_sec = int((datetime.now(timezone.utc) - dt).total_seconds())
        if delta_sec < 60:
            return "just now"
        if delta_sec < 3600:
            return f"{delta_sec // 60} min ago"
        if delta_sec < 86400:
            return f"{delta_sec // 3600} h ago"
        return dt.strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return str(ts_iso)[:10]


def register_ui_helpers(templates: Jinja2Templates) -> None:
    """Register UI helper filters on a Jinja2Templates environment."""
    templates.env.filters["status_badge_class"] = status_badge_class
    templates.env.filters["humanize_event"] = humanize_event
    templates.env.filters["time_ago"] = time_ago
