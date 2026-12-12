"""Export submission deliverables from live data (no hand-written content).

* docs/BRAND.md                                    — one-page brand identity, rendered from data/brand/instabay.json
* data/sample_outputs/sample_campaign_output.md    — one-week bilingual calendar + full Reel concept(s), from the DB

Usage:
    uv run python scripts/export_deliverables.py                       # latest campaign in the app DB
    uv run python scripts/export_deliverables.py --campaign cmp_xxxx   # a specific campaign
    uv run python scripts/export_deliverables.py --generate            # first generate a fresh live 7-day campaign
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.brand.loader import load_brand_identity  # noqa: E402
from app.core.config import PROJECT_ROOT, load_settings  # noqa: E402
from app.schemas.brand import BrandIdentity  # noqa: E402
from app.services.marketing_service import MarketingService  # noqa: E402


def render_brand(brand: BrandIdentity) -> str:
    hs = brand.hashtag_strategy
    lines = [
        f"# {brand.brand_name} — One-Page Brand Identity",
        "",
        f"*{brand.location}* · generated from `data/brand/instabay.json` (edit it in the app under **Brand**)",
        "",
        f"**Positioning.** {brand.positioning}",
        "",
        f"**Mission.** {brand.mission}",
        "",
        "**Personality.** " + " · ".join(brand.personality_traits),
        "",
        "## Voice",
        *[f"- {t}" for t in brand.tone_of_voice],
        f"- **Use:** {', '.join(brand.preferred_vocabulary)}",
        f"- **Never:** {', '.join(brand.words_and_claims_to_avoid)}",
        "",
        "## Bilingual rules",
        f"- **Arabic:** {brand.language_guidelines.arabic_register}",
        *[f"  - {r}" for r in brand.language_guidelines.arabic_style_rules],
        f"- **English:** {brand.language_guidelines.english_register}",
        *[f"  - {r}" for r in brand.language_guidelines.english_style_rules],
        f"- **Policy:** {brand.language_guidelines.translation_policy}",
        "",
        "## Audiences",
        "| Segment | Arabic register | Motivators |",
        "|---|---|---|",
        *[f"| {s.name} | {s.arabic_register} | {', '.join(s.key_motivators)} |" for s in brand.audience_segments],
        "",
        "## Content pillars",
        "| Pillar | Share | Goal |",
        "|---|---|---|",
        *[f"| {p.name} | {p.target_share_pct}% | {p.objective} |" for p in brand.content_pillars],
        "",
        "## Visual direction",
        *[f"- **{k.capitalize()}:** {v}" for k, v in brand.visual_direction.items()],
        "",
        "## Hashtag system",
        f"- Branded (always ≥1): {' '.join(hs.branded_tags)}",
        f"- Destination: {' '.join(hs.destination_tags)}",
        f"- Niche: {' '.join(hs.niche_tags)}",
        f"- Arabic: {' '.join(hs.arabic_tags)}",
        f"- Max {hs.max_hashtags_per_post} per post (Instagram hard limit is 30).",
        "",
        "## Cadence",
        f"- {brand.posting_cadence}",
        f"- Posting windows: {', '.join(brand.posting_times)} · default format mix: "
        + ", ".join(f"{k.replace('_', ' ')} {v}%" for k, v in brand.format_mix.items()),
        "",
        "## Guardrails",
        *[f"- {c}" for c in brand.factual_constraints],
        "",
    ]
    return "\n".join(lines)


def render_campaign(svc: MarketingService, campaign_id: str) -> str:
    campaign = svc.repo.get_campaign(campaign_id)
    if campaign is None:
        raise SystemExit(f"Campaign {campaign_id} not found")
    items = sorted(svc.repo.list_content_for_campaign(campaign_id), key=lambda i: i.day_number)
    evals = {i.content_id: svc.repo.get_latest_evaluation(i.content_id) for i in items}
    models = sorted({i.generation_model for i in items if i.generation_model})
    judges = sorted({e.judge_model for e in evals.values() if e is not None and e.judge_model})

    out = [
        f"# Sample output — {campaign.name}",
        "",
        f"Generated live by `{', '.join(models) or 'offline demo'}`, judged by `{', '.join(judges) or 'n/a'}`. "
        f"Campaign `{campaign.campaign_id}` · objective: {campaign.objective}",
        "",
        "Brand identity one-pager: [docs/BRAND.md](../../docs/BRAND.md)",
        "",
        "## One-week bilingual content calendar",
        "",
        "| Day | Date & time | Pillar | Format | Audience | Idea | Judge (avg / AR) |",
        "|---|---|---|---|---|---|---|",
    ]
    slots = {s.item_id: s for s in campaign.calendar_items}
    for it in items:
        slot = slots.get(it.calendar_item_id)
        ev = evals.get(it.content_id)
        score = f"{ev.scores.average_score} / {ev.scores.arabic_quality}" if ev else "n/a"
        out.append(
            f"| {it.day_number} | {it.scheduled_at or '-'} | {it.pillar} | {it.content_format.value.replace('_', ' ')} | "
            f"{it.post.target_audience} | {(slot.content_idea if slot else '').replace('|', '/')} | {score} |"
        )
    out.append("")
    out.append("## Posts (Arabic + English)")
    for it in items:
        out += [
            "",
            f"### Day {it.day_number} · {it.content_format.value.replace('_', ' ').title()} · {it.pillar}",
            "",
            '<div dir="rtl" lang="ar">',
            "",
            it.post.arabic_caption,
            "",
            "</div>",
            "",
            it.post.english_caption,
            "",
            f"**CTA:** {it.post.cta}  ",
            f"**Hashtags:** {' '.join(it.post.hashtags)}  ",
            f"**Visual brief:** {it.post.visual_brief}",
        ]
        if it.reel_storyboard is not None:
            sb = it.reel_storyboard
            out += [
                "",
                f"**Reel concept** — hook: *{sb.hook}* · {sb.suggested_duration_seconds}s · audio: {sb.audio_mood} · CTA: {sb.cta}",
                "",
                "| # | Sec | Visual | Arabic VO | English VO | On-screen text | Edit |",
                "|---|---|---|---|---|---|---|",
                *[
                    f"| {s.scene_number} | {s.duration_seconds} | {s.visual_description} | {s.arabic_voiceover} | "
                    f"{s.english_voiceover} | {s.text_overlay} | {s.editing_notes} |"
                    for s in sb.scenes
                ],
            ]
    out.append("")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", default="")
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()

    settings = load_settings()
    brand = load_brand_identity(settings.brand_path)
    (PROJECT_ROOT / "docs" / "BRAND.md").write_text(render_brand(brand), encoding="utf-8")
    print("wrote docs/BRAND.md")

    svc = MarketingService(settings)
    campaign_id = args.campaign
    if args.generate:
        campaign, job = svc.create_campaign_job(
            name="Sample week — Red Sea saves",
            objective=brand.marketing_objectives[1] if len(brand.marketing_objectives) > 1 else brand.marketing_objectives[0],
            duration_days=args.days,
            run_async=False,
            actor="export_script",
        )
        campaign_id = campaign.campaign_id
        print(f"generated {campaign_id} (job {job.job_id})")
    if not campaign_id:
        campaigns = [c for c in svc.repo.list_campaigns() if svc.repo.list_content_for_campaign(c.campaign_id)]
        if not campaigns:
            raise SystemExit("No campaign with content found; run with --generate.")
        campaign_id = campaigns[0].campaign_id
    out_path = PROJECT_ROOT / "data" / "sample_outputs" / "sample_campaign_output.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_campaign(svc, campaign_id), encoding="utf-8")
    print(f"wrote {out_path.relative_to(PROJECT_ROOT)} from {campaign_id}")


if __name__ == "__main__":
    main()
