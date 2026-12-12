"""Chart view-models for server-rendered, JS-free charts (see templates/_charts.html).

Charts are plain HTML/CSS bars so they work without JavaScript, print cleanly and stay accessible:
every bar carries a hover tooltip (`title`), a visible value label, and every chart has a table view.
Colour rules (validated with the dataviz palette checker): one series -> the app accent; categorical
series -> fixed slots in a fixed order (an entity keeps its colour across pages).
"""

from __future__ import annotations

from typing import Any

from app.optimizer.engine import performance_score

# Categorical slots, fixed order. Validated: adjacent CVD dE >= 11.8, normal-vision dE >= 23.8 on white.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
FORMAT_ORDER = ["reel", "carousel", "feed_post"]

METRIC_LABELS = {
    "avg_save_rate": "Save rate",
    "avg_engagement_rate": "Engagement rate",
    "avg_share_rate": "Share rate",
    "avg_reach": "Avg reach",
}


def nice(key: str) -> str:
    """Human label for a group key (feed_post@19 -> Feed post @ 19:00)."""
    if "@" in key:
        fmt, hour = key.split("@", 1)
        return f"{nice(fmt)} @ {hour}:00" if hour.isdigit() else f"{nice(fmt)} (time not recorded)"
    return key.replace("_", " ").replace("+", " + ").strip().capitalize() if key.islower() else key.replace("_", " ")


def color_map(keys: list[str]) -> dict[str, str]:
    """Stable colour per entity: formats use a fixed order, other keys their sorted order."""
    ordered = [k for k in FORMAT_ORDER if k in keys] + sorted(k for k in keys if k not in FORMAT_ORDER)
    return {k: SERIES[i % len(SERIES)] for i, k in enumerate(ordered)}


def bar_chart(
    groups: dict[str, dict[str, float]],
    metric: str = "avg_save_rate",
    unit: str = "%",
    reference: float | None = None,
    reference_label: str = "Average",
    limit: int = 12,
) -> dict[str, Any]:
    """Horizontal bar chart of one metric across groups, sorted best-first, best marked by the optimizer's score."""
    if not groups:
        return {"rows": [], "unit": unit}
    best = max(sorted(groups), key=lambda k: performance_score(groups[k])) if all(
        "avg_save_rate" in g and "avg_engagement_rate" in g for g in groups.values()
    ) else ""
    items = sorted(groups.items(), key=lambda kv: kv[1].get(metric, 0.0), reverse=True)[:limit]
    vmax = max([v.get(metric, 0.0) for _, v in items] + [reference or 0.0]) or 1.0
    rows = []
    for key, st in items:
        val = float(st.get(metric, 0.0))
        tip = [f"{nice(key)}", f"{METRIC_LABELS.get(metric, metric)}: {val:g}{unit}"]
        for other in ("avg_save_rate", "avg_engagement_rate", "avg_share_rate"):
            if other != metric and other in st:
                tip.append(f"{METRIC_LABELS[other]}: {st[other]:g}%")
        if "avg_reach" in st and metric != "avg_reach":
            tip.append(f"Avg reach: {int(st['avg_reach'])}")
        if "n" in st:
            tip.append(f"n = {int(st['n'])}")
        rows.append(
            {
                "label": nice(key),
                "value": round(val, 2),
                "pct": round(val / vmax * 100, 1),
                "n": int(st.get("n", 0)),
                "best": key == best,
                "tip": " · ".join(tip),
            }
        )
    return {
        "rows": rows,
        "unit": unit,
        "metric_label": METRIC_LABELS.get(metric, metric),
        "ref_pct": round(reference / vmax * 100, 1) if reference else None,
        "ref_value": reference,
        "ref_label": reference_label,
    }


def compare_chart(
    before: dict[str, float],
    after: dict[str, float],
    before_label: str = "Before",
    after_label: str = "After",
    unit: str = "%",
) -> dict[str, Any]:
    """Grouped bars (two series) for before/after comparisons on one shared axis."""
    keys = [k for k in FORMAT_ORDER if k in before or k in after] + sorted(
        k for k in set(before) | set(after) if k not in FORMAT_ORDER
    )
    vmax = max(list(before.values()) + list(after.values()) + [0.0]) or 1.0
    rows = []
    for k in keys:
        b, a = float(before.get(k, 0.0)), float(after.get(k, 0.0))
        rows.append(
            {
                "label": nice(k),
                "before": round(b, 2),
                "after": round(a, 2),
                "before_pct": round(b / vmax * 100, 1),
                "after_pct": round(a / vmax * 100, 1),
                "delta": round(a - b, 2),
            }
        )
    return {
        "rows": rows,
        "unit": unit,
        "before_label": before_label,
        "after_label": after_label,
        "before_color": SERIES[0],
        "after_color": SERIES[1],
    }


def mix_bar(mix: dict[str, float]) -> list[dict[str, Any]]:
    """Segments of a 100% stacked bar (pillar or format mix) with stable entity colours."""
    total = sum(mix.values()) or 1.0
    colors = color_map(list(mix))
    keys = [k for k in FORMAT_ORDER if k in mix] + sorted(k for k in mix if k not in FORMAT_ORDER)
    return [
        {"label": nice(k), "pct": round(mix[k] / total * 100, 1), "color": colors[k]}
        for k in keys
        if mix[k] > 0
    ]
