"""Deterministic slot allocation: turns pillar / format / timing mixes into a concrete calendar skeleton.

The LLM planner fills each slot with a creative idea, but *which* pillar, format, audience and
posting time each day gets is decided here, so that the mixes chosen by the user or recommended
by the optimizer are actually honoured (LLMs are unreliable at hitting quotas).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlannedSlot:
    """Skeleton for one calendar day before the LLM adds the creative idea."""

    day_number: int
    pillar: str
    content_format: str
    target_audience: str
    posting_time: str


def allocate_counts(total: int, weights: dict[str, float]) -> dict[str, int]:
    """Split ``total`` slots across keys proportionally to ``weights`` (largest-remainder method).

    Keys with zero or negative weight receive no slots. If every weight is zero the split is even.
    """
    positive = {k: float(v) for k, v in weights.items() if float(v) > 0}
    if not positive:
        positive = {k: 1.0 for k in weights}
    if not positive or total <= 0:
        return {k: 0 for k in weights}
    weight_sum = sum(positive.values())
    raw = {k: total * v / weight_sum for k, v in positive.items()}
    counts = {k: int(raw[k]) for k in positive}
    remaining = total - sum(counts.values())
    # Ties broken by original order so the result is deterministic
    order = sorted(positive, key=lambda k: (-(raw[k] - counts[k]), list(positive).index(k)))
    for key in order[:remaining]:
        counts[key] += 1
    return {k: counts.get(k, 0) for k in weights}


def spread_sequence(counts: dict[str, int]) -> list[str]:
    """Order keys so repeats are spaced out (greedy: most-remaining first, never the same twice in a row)."""
    remaining = {k: v for k, v in counts.items() if v > 0}
    sequence: list[str] = []
    while remaining:
        candidates = sorted(remaining, key=lambda k: (-remaining[k], list(counts).index(k)))
        pick = candidates[0]
        if sequence and pick == sequence[-1] and len(candidates) > 1:
            pick = candidates[1]
        sequence.append(pick)
        remaining[pick] -= 1
        if remaining[pick] == 0:
            del remaining[pick]
    return sequence


def build_slot_plan(
    duration_days: int,
    pillar_mix: dict[str, float],
    format_mix: dict[str, float],
    audiences: list[str],
    posting_times: list[str],
    posting_time_by_format: dict[str, str] | None = None,
) -> list[PlannedSlot]:
    """Build a deterministic calendar skeleton honouring the requested mixes.

    Args:
        duration_days: Number of daily slots.
        pillar_mix: Pillar name -> relative weight (e.g. percentages).
        format_mix: Format value -> relative weight.
        audiences: Audience segments to rotate through.
        posting_times: Brand posting windows to alternate between.
        posting_time_by_format: Optional optimizer-learned best time per format.
    """
    pillars = spread_sequence(allocate_counts(duration_days, pillar_mix))
    formats = spread_sequence(allocate_counts(duration_days, format_mix))
    audiences = audiences or ["All Segments"]
    times = posting_times or ["19:30 EET"]
    learned = posting_time_by_format or {}

    slots: list[PlannedSlot] = []
    for idx in range(duration_days):
        fmt = formats[idx % len(formats)] if formats else "feed_post"
        slots.append(
            PlannedSlot(
                day_number=idx + 1,
                pillar=pillars[idx % len(pillars)],
                content_format=fmt,
                target_audience=audiences[idx % len(audiences)],
                posting_time=learned.get(fmt) or times[idx % len(times)],
            )
        )
    return slots


def render_slot_plan(slots: list[PlannedSlot]) -> str:
    """Render the skeleton as a compact markdown table for the planner prompt."""
    lines = ["| day_number | pillar | content_format | target_audience | suggested_posting_time |", "|---|---|---|---|---|"]
    for s in slots:
        lines.append(f"| {s.day_number} | {s.pillar} | {s.content_format} | {s.target_audience} | {s.posting_time} |")
    return "\n".join(lines)
