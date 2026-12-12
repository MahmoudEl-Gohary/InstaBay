"""Transparent, data-driven optimizer that turns campaign analytics into the next campaign's plan.

Output is *structured* (pillar mix, format mix, best posting time per format) and is applied
deterministically by the slot planner; the human-readable action items are additionally passed to
the LLM planner so the creative angles follow the same lessons.

Guardrails that keep the loop on-brand and exploratory:
* every pillar and format keeps a floor share (no pillar is ever dropped);
* shifts are proportional to (score / mean score) ** sharpness (default 3, tuned on the policy
  simulator in benchmarks/run_benchmark.py; 1 was too timid) and clipped to [0.4, 2.5] per round;
* groups with fewer than ``min_group_samples`` observations are left at the baseline share.
"""

from __future__ import annotations

from app.schemas.operations import (
    AnalyticsSummary,
    DataSourceType,
    OptimizationRecommendation,
)

_MIN_MULT, _MAX_MULT = 0.4, 2.5


def performance_score(stats: dict[str, float]) -> float:
    """Composite objective: save rate weighted 2x (high-intent signal) plus engagement rate."""
    return stats["avg_save_rate"] * 2.0 + stats["avg_engagement_rate"]


def _round_to_100(weights: dict[str, float]) -> dict[str, float]:
    """Normalise to integer percentages that sum to exactly 100 (largest remainder)."""
    total = sum(weights.values()) or 1.0
    raw = {k: v * 100.0 / total for k, v in weights.items()}
    floored = {k: int(v) for k, v in raw.items()}
    rest = 100 - sum(floored.values())
    for k in sorted(raw, key=lambda k: raw[k] - floored[k], reverse=True)[:rest]:
        floored[k] += 1
    return {k: float(v) for k, v in floored.items()}


def reweight(
    baseline: dict[str, float],
    observed: dict[str, dict[str, float]],
    floor_pct: float,
    min_group_samples: int,
    sharpness: float = 3.0,
) -> dict[str, float]:
    """Shift a baseline mix toward better-performing groups, bounded and floored."""
    scored = {
        k: performance_score(v)
        for k, v in observed.items()
        if k in baseline and v.get("n", 1.0) >= min_group_samples
    }
    mean_score = (sum(scored.values()) / len(scored)) if scored else 0.0
    shifted: dict[str, float] = {}
    for key, share in baseline.items():
        if key in scored and mean_score > 0:
            mult = min(_MAX_MULT, max(_MIN_MULT, (scored[key] / mean_score) ** sharpness))
        else:
            mult = 1.0
        shifted[key] = share * mult
    mix = _round_to_100(shifted)
    # Enforce floors, taking the deficit proportionally from groups above the floor
    deficit = sum(max(0.0, floor_pct - v) for v in mix.values())
    if deficit > 0:
        donors = {k: v - floor_pct for k, v in mix.items() if v > floor_pct}
        donor_total = sum(donors.values()) or 1.0
        mix = {k: (floor_pct if v <= floor_pct else v - deficit * donors[k] / donor_total) for k, v in mix.items()}
        mix = _round_to_100(mix)
    return mix


class OptimizationEngine:
    """Produces next-campaign adjustments from analytics while preserving experimentation."""

    def __init__(
        self,
        min_samples: int = 3,
        experimentation_reserve_pct: int = 25,
        min_group_samples: int = 1,
        pillar_floor_pct: float = 10.0,
        format_floor_pct: float = 15.0,
        sharpness: float = 3.0,
    ) -> None:
        self._min_samples = min_samples
        self._experimentation_reserve_pct = experimentation_reserve_pct
        self._min_group_samples = min_group_samples
        self._pillar_floor = pillar_floor_pct
        self._format_floor = format_floor_pct
        self._sharpness = sharpness

    def recommend(
        self,
        campaign_id: str,
        summary: AnalyticsSummary,
        baseline_pillar_mix: dict[str, float] | None = None,
        baseline_format_mix: dict[str, float] | None = None,
        posting_times: list[str] | None = None,
    ) -> OptimizationRecommendation:
        """Generate structured recommendations for the next campaign.

        Args:
            campaign_id: Analyzed campaign identifier.
            summary: Computed AnalyticsSummary.
            baseline_pillar_mix: Mix used by the analyzed campaign (defaults to equal shares of observed pillars).
            baseline_format_mix: Format mix used by the analyzed campaign.
            posting_times: Brand posting windows the optimizer may choose between.
        """
        is_synthetic = DataSourceType.SYNTHETIC in summary.data_sources_present
        pillar_base = dict(baseline_pillar_mix or {k: 1.0 for k in summary.by_pillar})
        format_base = dict(baseline_format_mix or {"reel": 40.0, "carousel": 30.0, "feed_post": 30.0})

        if summary.total_items < self._min_samples or not summary.by_pillar:
            return OptimizationRecommendation(
                campaign_id=campaign_id,
                recommended_format_mix=_round_to_100(format_base) if format_base else {},
                recommended_pillar_mix=_round_to_100(pillar_base) if pillar_base else {},
                experimentation_reserve_pct=self._experimentation_reserve_pct,
                action_items=[
                    "Not enough published results yet: keep the current pillar and format mix and keep exploring."
                ],
                rationale=(
                    f"Only {summary.total_items} measured item(s) (minimum {self._min_samples}); "
                    "avoiding premature optimization."
                ),
                is_synthetic_basis=is_synthetic,
                sample_size=summary.total_items,
            )

        ranked_pillars = sorted(summary.by_pillar.items(), key=lambda kv: performance_score(kv[1]), reverse=True)
        top_pillar, top_stats = ranked_pillars[0]
        weak_pillar, weak_stats = ranked_pillars[-1]
        ranked_formats = sorted(summary.by_format.items(), key=lambda kv: performance_score(kv[1]), reverse=True)
        top_format, top_fmt_stats = ranked_formats[0]

        pillar_mix = reweight(pillar_base, summary.by_pillar, self._pillar_floor, self._min_group_samples, self._sharpness)
        format_mix = reweight(format_base, summary.by_format, self._format_floor, self._min_group_samples, self._sharpness)

        # Best observed posting window per format, restricted to the brand's allowed windows
        allowed = {t.split(":")[0].zfill(2): t for t in (posting_times or [])}
        best_times: dict[str, str] = {}
        for fmt in format_base:
            candidates = {
                key.split("@", 1)[1]: performance_score(stats)
                for key, stats in summary.by_format_hour.items()
                if key.startswith(f"{fmt}@") and key.split("@", 1)[1] in allowed
            }
            if len(candidates) >= 2:
                best_times[fmt] = allowed[max(candidates, key=candidates.get)]

        action_items = [
            f"Lean into '{top_pillar}' (save rate {top_stats['avg_save_rate']}%, engagement "
            f"{top_stats['avg_engagement_rate']}%): next mix {int(pillar_mix.get(top_pillar, 0))}% "
            f"(was {int(_round_to_100(pillar_base).get(top_pillar, 0))}%).",
            f"'{top_format}' was the most efficient format (save rate {top_fmt_stats['avg_save_rate']}%): "
            f"next format mix " + ", ".join(f"{k} {int(v)}%" for k, v in format_mix.items()) + ".",
            f"Keep '{weak_pillar}' (save rate {weak_stats['avg_save_rate']}%) but test a fresher, more practical hook "
            "instead of dropping it.",
        ]
        for fmt, time in best_times.items():
            action_items.append(f"Schedule {fmt.replace('_', ' ')}s at {time} (best observed window).")
        if summary.by_cta_intent:
            best_cta = max(summary.by_cta_intent.items(), key=lambda kv: kv[1]["avg_save_rate"])
            if best_cta[0] not in ("none", "unknown"):
                action_items.append(
                    f"CTAs asking to '{best_cta[0]}' earned the highest save rate ({best_cta[1]['avg_save_rate']}%); "
                    "use them for practical guides."
                )
        if summary.average_watch_through is not None:
            action_items.append(
                f"Reels averaged {round(summary.average_watch_through * 100)}% watch-through: keep hooks under "
                "10 words and Reels at 20s or less."
            )
        action_items.append(
            f"Reserve {self._experimentation_reserve_pct}% of creative angles for new ideas (exploration)."
        )

        rationale = (
            f"Ranked {len(ranked_pillars)} pillars and {len(ranked_formats)} formats over {summary.total_items} measured "
            "items using score = 2 x save rate + engagement rate. Shares move by (score / mean)^"
            f"{self._sharpness:g}, clipped to x0.4–x2.5 per round, with floors of {int(self._pillar_floor)}% per pillar and {int(self._format_floor)}% per format."
        )

        return OptimizationRecommendation(
            campaign_id=campaign_id,
            top_performing_pillar=top_pillar,
            weakest_performing_pillar=weak_pillar,
            recommended_format_mix=format_mix,
            recommended_pillar_mix=pillar_mix,
            recommended_posting_times=best_times,
            experimentation_reserve_pct=self._experimentation_reserve_pct,
            action_items=action_items,
            rationale=rationale,
            is_synthetic_basis=is_synthetic,
            sample_size=summary.total_items,
        )
