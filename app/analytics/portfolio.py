"""Cross-campaign portfolio analytics for the dashboard.

Everything here is computed from persisted rows (campaigns, content, evaluations, approvals,
publishing events, metrics) — no constants. "Best" always means the optimizer's objective
(`performance_score` = 2 x save rate + engagement rate) so the dashboard and the optimizer agree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.analytics.engine import AnalyticsEngine, compute_engagement_rate, compute_save_rate
from app.optimizer.engine import performance_score
from app.schemas.campaign import Campaign
from app.schemas.operations import AnalyticsSummary, EngagementMetrics, PublishingStatus

if TYPE_CHECKING:
    from app.services.marketing_service import MarketingService


@dataclass
class CampaignCard:
    """One campaign's loop progress, quality and performance."""

    campaign: Campaign
    items: int = 0
    approved: int = 0
    published: int = 0
    measured: int = 0
    avg_judge: float | None = None
    arabic_quality: float | None = None
    summary: AnalyticsSummary | None = None
    best_pillar: str = ""
    best_format: str = ""
    source_name: str = ""
    running_job: bool = False

    @property
    def save_rate(self) -> float | None:
        return self.summary.average_save_rate if self.summary and self.summary.total_items else None

    @property
    def engagement_rate(self) -> float | None:
        return self.summary.average_engagement_rate if self.summary and self.summary.total_items else None

    @property
    def score(self) -> float | None:
        if self.save_rate is None or self.engagement_rate is None:
            return None
        return round(performance_score({"avg_save_rate": self.save_rate, "avg_engagement_rate": self.engagement_rate}), 2)

    @property
    def stage(self) -> str:
        if self.items == 0:
            return "Generating" if self.running_job else "Empty"
        if self.measured:
            return "Measured"
        if self.published:
            return "Published"
        if self.approved:
            return "Approved"
        return "In review"


@dataclass
class Portfolio:
    """Dashboard model."""

    cards: list[CampaignCard] = field(default_factory=list)
    overall: AnalyticsSummary | None = None
    best_campaign: CampaignCard | None = None
    best_item: dict[str, Any] | None = None
    lineage: list[dict[str, Any]] = field(default_factory=list)
    totals: dict[str, Any] = field(default_factory=dict)


def best_key(groups: dict[str, dict[str, float]], min_n: int = 1) -> str:
    """Group key with the highest performance score (ties -> alphabetical for stability)."""
    eligible = {k: v for k, v in groups.items() if v.get("n", 0) >= min_n}
    if not eligible:
        return ""
    return max(sorted(eligible), key=lambda k: performance_score(eligible[k]))


def build_portfolio(svc: MarketingService) -> Portfolio:
    """Aggregate every campaign into dashboard cards plus cross-campaign winners."""
    engine = AnalyticsEngine()
    campaigns = svc.repo.list_campaigns()
    names = {c.campaign_id: c.name for c in campaigns}
    cards: list[CampaignCard] = []
    all_metrics: list[EngagementMetrics] = []
    all_items = []
    best_item: dict[str, Any] | None = None

    for c in campaigns:
        items = svc.repo.list_content_for_campaign(c.campaign_id)
        metrics = svc.repo.list_metrics_for_campaign(c.campaign_id)
        card = CampaignCard(campaign=c, items=len(items), source_name=names.get(c.source_campaign_id or "", ""))
        judge, arabic = [], []
        for it in items:
            pub = svc.repo.get_latest_publishing_result(it.content_id)
            if pub is not None and pub.status == PublishingStatus.PUBLISHED:
                card.published += 1
            elif svc.approval_manager.is_approved(it.content_id):
                card.approved += 1
            ev = svc.repo.get_latest_evaluation(it.content_id)
            if ev is not None:
                judge.append(ev.scores.average_score)
                arabic.append(ev.scores.arabic_quality)
        card.approved += card.published
        card.avg_judge = round(sum(judge) / len(judge), 2) if judge else None
        card.arabic_quality = round(sum(arabic) / len(arabic), 2) if arabic else None
        card.measured = len({m.content_id for m in metrics})
        card.running_job = any(j.status.value in ("Queued", "Running") for j in svc.repo.list_jobs(c.campaign_id, limit=3))
        if metrics:
            card.summary = engine.analyze(metrics, items=items)
            card.best_pillar = best_key(card.summary.by_pillar)
            card.best_format = best_key(card.summary.by_format)
            all_metrics += metrics
            all_items += items
            by_id = {it.content_id: it for it in items}
            for m in metrics:
                sr = compute_save_rate(m.saves, m.reach)
                er = compute_engagement_rate(m.likes, m.comments, m.saves, m.shares, m.reach)
                score = performance_score({"avg_save_rate": sr, "avg_engagement_rate": er})
                if best_item is None or score > best_item["score"]:
                    it = by_id.get(m.content_id)
                    best_item = {
                        "content_id": m.content_id,
                        "campaign": c.name,
                        "pillar": m.pillar,
                        "format": m.content_format.value,
                        "save_rate": round(sr, 2),
                        "engagement_rate": round(er, 2),
                        "score": round(score, 2),
                        "caption": (it.post.english_caption[:120] if it else ""),
                    }
        cards.append(card)

    measured_cards = [c for c in cards if c.score is not None]
    by_id = {c.campaign.campaign_id: c for c in cards}
    lineage = []
    for c in cards:
        parent = by_id.get(c.campaign.source_campaign_id or "")
        if parent and parent.save_rate is not None and c.save_rate is not None:
            lineage.append(
                {
                    "parent": parent,
                    "child": c,
                    "save_uplift_pct": round((c.save_rate - parent.save_rate) / max(parent.save_rate, 0.01) * 100, 1),
                    "eng_uplift_pct": round(
                        (c.engagement_rate - parent.engagement_rate) / max(parent.engagement_rate, 0.01) * 100, 1
                    ),
                }
            )

    return Portfolio(
        cards=cards,
        overall=engine.analyze(all_metrics, items=all_items) if all_metrics else None,
        best_campaign=max(measured_cards, key=lambda c: c.score or 0) if measured_cards else None,
        best_item=best_item,
        lineage=lineage,
        totals={
            "campaigns": len(cards),
            "assets": sum(c.items for c in cards),
            "approved": sum(c.approved for c in cards),
            "published": sum(c.published for c in cards),
            "measured": sum(c.measured for c in cards),
            "pending_review": sum(c.items - c.approved for c in cards),
        },
    )
