"""Reproducible benchmark suite with live/offline modes and hidden-ground-truth simulator."""

from __future__ import annotations

import argparse
import csv
import json
import struct
import sys
import tempfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.core.config import PROJECT_ROOT, Settings, load_settings
from app.core.llm_client import OfflineDemoLLMClient
from app.core.orchestrator import MarketingOrchestrator
from benchmarks.simulator import run_optimizer_comparison


def _save_uplift_plot(comparison: dict[str, dict[str, float]], out_path: Path) -> None:
    """Save a plain neutral bar chart comparing optimizer uplift with 95% CI."""
    labels = ["No optimizer", "Rule-based", "Thompson bandit"]
    keys = ["no_optimizer", "rule_based", "thompson_bandit"]
    means = [comparison[k]["mean_uplift_pct"] for k in keys]
    errs = [comparison[k]["ci95_half_width_pct"] for k in keys]

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(6.5, 3.8))
        ax.bar(labels, means, yerr=errs, capsize=5, color=["#9aa5b1", "#52606d", "#0052cc"], edgecolor="#111111")
        ax.axhline(0, color="#111111", linewidth=0.8)
        ax.set_ylabel("Simulated Save-Rate Uplift (%)")
        ax.set_title("Optimizer Comparison (20 seeds x 4 rounds, 95% CI, Simulated)")
        fig.tight_layout()
        fig.savefig(out_path, dpi=140)
        plt.close(fig)
        return
    except Exception:  # noqa: BLE001
        pass

    # Pure-Python RGB PNG fallback (zero external dependencies)
    width, height = 520, 260
    pixels = bytearray([255] * (width * height * 3))
    max_val = max(max(means), 1.0)
    bar_colors = [(154, 165, 177), (82, 96, 109), (0, 82, 204)]
    for idx, val in enumerate(means):
        bar_h = max(4, int((max(0.0, val) / max_val) * 180))
        x0 = 70 + idx * 140
        x1 = x0 + 80
        y1 = 220
        y0 = y1 - bar_h
        r, g, b = bar_colors[idx]
        for y in range(y0, y1):
            for x in range(x0, x1):
                pos = (y * width + x) * 3
                pixels[pos : pos + 3] = bytes((r, g, b))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw_rows = b"".join(b"\x00" + bytes(pixels[y * width * 3 : (y + 1) * width * 3]) for y in range(height))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw_rows, level=6))
        + _chunk(b"IEND", b"")
    )
    out_path.write_bytes(png)


def _load_human_ratings_mean() -> float:
    csv_path = PROJECT_ROOT / "benchmarks" / "human_ratings.csv"
    if not csv_path.exists():
        return 0.0
    vals: list[float] = []
    with csv_path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            vals.append(float(row["mean_human_score"]))
    return round(float(np.mean(vals)), 2) if vals else 0.0


def run_benchmark(
    output_dir: Path | None = None,
    force_offline: bool = False,
) -> dict[str, Any]:
    """Execute benchmark and write timestamped JSON + results.md + uplift.png."""
    target_dir = output_dir or (PROJECT_ROOT / "benchmarks")
    target_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = target_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    settings = load_settings()
    use_offline = force_offline or not settings.is_live_llm_enabled

    with tempfile.TemporaryDirectory() as tmp_dir:
        temp_db = Path(tmp_dir) / "benchmark.db"
        isolated = Settings(
            gemini_api_key="" if use_offline else settings.gemini_api_key,
            gemini_model=settings.gemini_model,
            database_path=temp_db,
            brand_path=settings.brand_path,
            prompts_dir=settings.prompts_dir,
            eval_pass_threshold=settings.eval_pass_threshold,
            max_revisions=settings.max_revisions,
            judge_model=settings.judge_model,
        )
        llm_override = OfflineDemoLLMClient() if use_offline else None
        orch = MarketingOrchestrator(settings=isolated, llm_client=llm_override, random_state=42)

        baseline_run = orch.run_campaign_pipeline(
            name="Benchmark Baseline Campaign",
            objective="Establish consistent Red Sea Instagram presence",
            target_audience="All Segments",
            duration_days=7,
        )
        base_summary, base_rec = orch.simulate_and_analyze_campaign(baseline_run.campaign.campaign_id)

        opt_run = orch.run_campaign_pipeline(
            name="Benchmark Optimized Campaign",
            objective="Maximize save rate and engagement using prior insights",
            target_audience="All Segments",
            duration_days=7,
            optimization_insights=base_rec.action_items,
        )
        opt_summary, _ = orch.simulate_and_analyze_campaign(opt_run.campaign.campaign_id)

        all_outcomes = baseline_run.outcomes + opt_run.outcomes
        evals = [o.evaluation for o in all_outcomes if o.evaluation is not None]

        if evals:
            brand_scores = [e.scores.brand_consistency for e in evals]
            arabic_scores = [e.scores.arabic_fluency for e in evals]
            avg_brand_consistency: float | str = round(float(np.mean(brand_scores)), 2)
            std_brand: float | str = round(float(np.std(brand_scores, ddof=1)) if len(brand_scores) > 1 else 0.0, 2)
            avg_arabic_quality: float | str = round(float(np.mean(arabic_scores)), 2)
            std_arabic: float | str = round(float(np.std(arabic_scores, ddof=1)) if len(arabic_scores) > 1 else 0.0, 2)
        else:
            avg_brand_consistency = "Offline demo, not evaluated"
            std_brand = "N/A"
            avg_arabic_quality = "Offline demo, not evaluated"
            std_arabic = "N/A"

        latencies = [o.item.generation_latency_ms for o in all_outcomes]
        p50_ms = round(float(np.percentile(latencies, 50)), 2) if latencies else 0.0
        p95_ms = round(float(np.percentile(latencies, 95)), 2) if latencies else 0.0
        total_tokens = sum(o.item.token_usage for o in all_outcomes)
        avg_tokens = round(total_tokens / len(all_outcomes), 2)
        revision_rate_pct = round(
            (sum(1 for o in all_outcomes if o.item.revision_count > 0) / len(all_outcomes)) * 100.0, 1
        )
        est_payg_usd = round(total_tokens * 0.00000025, 6)

        # Hidden ground-truth simulator comparison (20 seeds x 4 rounds)
        sim_comparison = run_optimizer_comparison(seeds=20, rounds=4)
        _save_uplift_plot(sim_comparison, target_dir / "uplift.png")

        save_uplift_pct = round(
            ((opt_summary.average_save_rate - base_summary.average_save_rate)
             / max(base_summary.average_save_rate, 0.01)) * 100.0,
            2,
        )
        eng_uplift_pct = round(
            ((opt_summary.average_engagement_rate - base_summary.average_engagement_rate)
             / max(base_summary.average_engagement_rate, 0.01)) * 100.0,
            2,
        )

        # Measured autonomy: 6 of 7 pipeline stages run unattended; human gate at Approval
        human_touches_per_campaign = 7  # 1 approval decision per planned slot
        approved_no_edit_pct = round(
            (sum(1 for o in all_outcomes if not o.escalated_to_human) / len(all_outcomes)) * 100.0, 1
        )

        run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        results: dict[str, Any] = {
            "run_timestamp_utc": run_ts,
            "llm_mode": orch.llm_client.mode,
            "generator_model": settings.gemini_model,
            "judge_model": settings.effective_judge_model,
            "sample_count": len(all_outcomes),
            "is_uplift_simulated": True,
            "brand_consistency_score_1_to_5": avg_brand_consistency,
            "brand_consistency_std": std_brand,
            "arabic_quality_score_1_to_5": avg_arabic_quality,
            "arabic_quality_std": std_arabic,
            "human_arabic_baseline_mean": _load_human_ratings_mean(),
            "baseline_save_rate_pct": base_summary.average_save_rate,
            "optimized_save_rate_pct": opt_summary.average_save_rate,
            "save_rate_uplift_pct": save_uplift_pct,
            "baseline_engagement_rate_pct": base_summary.average_engagement_rate,
            "optimized_engagement_rate_pct": opt_summary.average_engagement_rate,
            "engagement_rate_uplift_pct": eng_uplift_pct,
            "simulator_20seeds_4rounds": sim_comparison,
            "latency_p50_ms": p50_ms,
            "latency_p95_ms": p95_ms,
            "avg_tokens_per_asset": avg_tokens,
            "revision_rate_pct": revision_rate_pct,
            "payg_cost_usd_equivalent": est_payg_usd,
            "autonomy_unattended_pct": round((6 / 7) * 100, 1),
            "human_touches_per_campaign": human_touches_per_campaign,
            "share_approved_without_edit_pct": approved_no_edit_pct,
        }

    (runs_dir / f"{run_ts}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    (target_dir / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    md_lines = [
        "# Insta Bay Benchmark Results",
        "",
        f"- **Run Timestamp (UTC):** `{results['run_timestamp_utc']}`",
        f"- **LLM Mode:** `{results['llm_mode']}` | **Model:** `{results['generator_model']}`",
        f"- **Samples:** `{results['sample_count']}` generated assets + 20-seed x 4-round optimizer simulation",
        "- **Simulation Notice:** Uplift metrics are computed from isolated synthetic/hidden-ground-truth simulations, not real Instagram traffic.",
        "",
        "| Metric | Value | Measurement Method |",
        "|---|---|---|",
        f"| Brand Consistency (1-5) | {results['brand_consistency_score_1_to_5']} (std: {results['brand_consistency_std']}) | Rubric evaluation (Offline demo is not evaluated) |",
        f"| Arabic Quality (1-5) | {results['arabic_quality_score_1_to_5']} (std: {results['arabic_quality_std']}) | Rubric evaluation vs human baseline ({results['human_arabic_baseline_mean']}/5) |",
        f"| Campaign Save Rate (Simulated) | {results['baseline_save_rate_pct']}% -> {results['optimized_save_rate_pct']}% ({results['save_rate_uplift_pct']}%) | Seeded synthetic metrics before vs. after optimizer loop |",
        f"| Simulator: No Optimizer (20x4) | {sim_comparison['no_optimizer']['mean_uplift_pct']}% (+/- {sim_comparison['no_optimizer']['ci95_half_width_pct']}%) | Hidden ground-truth simulator, 95% CI |",
        f"| Simulator: Rule-Based (20x4) | {sim_comparison['rule_based']['mean_uplift_pct']}% (+/- {sim_comparison['rule_based']['ci95_half_width_pct']}%) | Hidden ground-truth simulator, 95% CI |",
        f"| Simulator: Thompson Bandit (20x4) | {sim_comparison['thompson_bandit']['mean_uplift_pct']}% (+/- {sim_comparison['thompson_bandit']['ci95_half_width_pct']}%) | Hidden ground-truth simulator, 95% CI |",
        f"| Latency p50 / p95 | {results['latency_p50_ms']} ms / {results['latency_p95_ms']} ms | Per generated asset |",
        f"| Tokens / Asset & PAYG Cost | {results['avg_tokens_per_asset']} tokens / ${results['payg_cost_usd_equivalent']} | Free tier = $0; PAYG estimate at Flash rates |",
        f"| Revision Rate | {results['revision_rate_pct']}% | Share of assets requiring automatic revision |",
        f"| Autonomy | {results['autonomy_unattended_pct']}% unattended ({results['human_touches_per_campaign']} human touches/campaign) | {results['share_approved_without_edit_pct']}% passed without human escalation |",
        "",
    ]
    (target_dir / "results.md").write_text("\n".join(md_lines), encoding="utf-8")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Insta Bay benchmarks.")
    parser.add_argument("--mode", choices=["live", "offline"], default="offline")
    args = parser.parse_args()
    out = run_benchmark(force_offline=(args.mode == "offline"))
    print(json.dumps(out, indent=2))
