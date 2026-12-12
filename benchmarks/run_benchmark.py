"""Reproducible benchmark script measuring quality, uplift, efficiency, and autonomy."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.core.config import PROJECT_ROOT, load_settings
from app.core.llm_client import OfflineDemoLLMClient
from app.core.orchestrator import MarketingOrchestrator


def run_benchmark(
    output_dir: Path | None = None,
    force_offline: bool = False,
) -> dict[str, object]:
    """Execute the baseline vs. optimized campaign benchmark and save reports.

    Args:
        output_dir: Directory where `results.json` and `results.md` are written.

    Returns:
        Dictionary of computed benchmark metrics.
    """
    target_dir = output_dir or (PROJECT_ROOT / "benchmarks")
    target_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp_dir:
        settings = load_settings()
        temp_db = Path(tmp_dir) / "benchmark.db"
        # Override database_path on an isolated copy of Settings
        isolated_settings = type(settings)(
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
            database_path=temp_db,
            brand_path=settings.brand_path,
            prompts_dir=settings.prompts_dir,
            eval_pass_threshold=settings.eval_pass_threshold,
            max_revisions=settings.max_revisions,
        )
        orch = MarketingOrchestrator(
            settings=isolated_settings,
            llm_client=OfflineDemoLLMClient() if force_offline else None,
            random_state=42,
        )

        # 1. Baseline 7-day campaign
        baseline_run = orch.run_campaign_pipeline(
            name="Benchmark Baseline Campaign",
            objective="Establish consistent Red Sea Instagram presence",
            target_audience="All Segments",
            duration_days=7,
        )
        base_summary, base_rec = orch.simulate_and_analyze_campaign(baseline_run.campaign.campaign_id)

        # 2. Optimized 7-day campaign informed by baseline recommendations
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
            avg_brand_consistency: float | str = round(
                sum(e.scores.brand_consistency for e in evals) / len(evals), 2
            )
            avg_arabic_quality: float | str = round(
                sum(e.scores.arabic_fluency for e in evals) / len(evals), 2
            )
        else:
            avg_brand_consistency = "not evaluated (offline)"
            avg_arabic_quality = "not evaluated (offline)"
        avg_latency_ms = round(
            sum(o.item.generation_latency_ms for o in all_outcomes) / len(all_outcomes), 2
        )
        avg_tokens = round(
            sum(o.item.token_usage for o in all_outcomes) / len(all_outcomes), 2
        )

        # Pipeline has 7 core stages: Plan, Generate, Validate, Evaluate, Approve (Human), Publish, Analyze+Optimize
        # 6 of 7 stages (85.7%) run unattended; Human Approval is mandatory before Publish.
        unattended_pct = round((6 / 7) * 100, 1)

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

        results: dict[str, object] = {
            "llm_mode": orch.llm_client.mode,
            "sample_count": len(all_outcomes),
            "is_uplift_simulated": True,
            "brand_consistency_score_1_to_5": avg_brand_consistency,
            "arabic_quality_score_1_to_5": avg_arabic_quality,
            "baseline_save_rate_pct": base_summary.average_save_rate,
            "optimized_save_rate_pct": opt_summary.average_save_rate,
            "save_rate_uplift_pct": save_uplift_pct,
            "baseline_engagement_rate_pct": base_summary.average_engagement_rate,
            "optimized_engagement_rate_pct": opt_summary.average_engagement_rate,
            "engagement_rate_uplift_pct": eng_uplift_pct,
            "avg_latency_ms_per_asset": avg_latency_ms,
            "avg_tokens_per_asset": avg_tokens,
            "autonomy_unattended_pct": unattended_pct,
            "human_gate": "Mandatory Approval before Publishing",
        }

    (target_dir / "results.json").write_text(
        json.dumps(results, indent=2), encoding="utf-8"
    )

    md_lines = [
        "# Insta Bay Benchmark Results",
        "",
        f"- **LLM Mode:** `{results['llm_mode']}`",
        f"- **Samples Evaluated:** `{results['sample_count']}` assets (7 baseline + 7 optimized)",
        "- **Simulation Notice:** Engagement uplift is computed from seeded synthetic metrics (`random_state=42`).",
        "",
        "| Metric | Value | Measurement Method |",
        "|---|---|---|",
        f"| Brand Consistency (1-5) | {results['brand_consistency_score_1_to_5']} | 6-dimension rubric evaluation across 14 generated assets |",
        f"| Arabic Quality (1-5) | {results['arabic_quality_score_1_to_5']} | Rubric score for Arabic fluency, register, and non-literal adaptation |",
        f"| Optimization Uplift (Save Rate, Simulated) | {results['baseline_save_rate_pct']}% -> {results['optimized_save_rate_pct']}% ({results['save_rate_uplift_pct']}%) | Seeded synthetic metrics before vs. after optimizer loop |",
        f"| Optimization Uplift (Engagement Rate, Simulated) | {results['baseline_engagement_rate_pct']}% -> {results['optimized_engagement_rate_pct']}% ({results['engagement_rate_uplift_pct']}%) | Seeded synthetic metrics before vs. after optimizer loop |",
        f"| Efficiency (Latency / Tokens) | {results['avg_latency_ms_per_asset']} ms / {results['avg_tokens_per_asset']} tokens | Measured per generated asset |",
        f"| Autonomy | {results['autonomy_unattended_pct']}% unattended | 6/7 stages automated; mandatory human approval gate before publish |",
        "",
    ]
    (target_dir / "results.md").write_text("\n".join(md_lines), encoding="utf-8")
    return results


if __name__ == "__main__":
    output = run_benchmark()
    print(json.dumps(output, indent=2))
