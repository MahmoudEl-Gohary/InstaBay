"""Reproducible benchmark suite.

Part A — live content loop (uses the exact service code path the web app uses):
    baseline campaign -> automatic "reviewer" approves every item that passes blocking checks ->
    dry-run publish -> simulated audience measures -> optimizer -> optimized campaign -> measure.
    Reports judge-based brand consistency and Arabic quality, a self-judge bias check, efficiency
    (tokens, $ at configured prices, latency) and autonomy computed from actual action counts.

Part B — policy simulation (no LLM, seconds): compares planning policies over many hidden
    "worlds" (different ground truths) x seeds, so the uplift claim does not depend on one
    hand-picked truth table.

Usage:
    uv run python benchmarks/run_benchmark.py --mode live     # needs GEMINI_API_KEY
    uv run python benchmarks/run_benchmark.py --mode offline  # zero cost, no quality scores
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.analytics.engine import AnalyticsEngine  # noqa: E402
from app.analytics.simulator import ArmKey, EngagementSimulator  # noqa: E402
from app.brand.loader import load_brand_identity  # noqa: E402
from app.core.config import PROJECT_ROOT, Settings, load_settings  # noqa: E402
from app.core.llm_client import OfflineDemoLLMClient, create_llm_client  # noqa: E402
from app.core.orchestrator import CampaignRunResult, MarketingOrchestrator  # noqa: E402
from app.evaluator.llm_evaluator import LLMContentEvaluator  # noqa: E402
from app.media.stand_in import attach_stand_in_media  # noqa: E402
from app.optimizer.engine import OptimizationEngine  # noqa: E402
from app.planner.slot_plan import build_slot_plan  # noqa: E402
from app.schemas.brand import BrandIdentity  # noqa: E402
from app.schemas.campaign import ContentFormat  # noqa: E402
from app.schemas.operations import ApprovalStatus, DataSourceType, EngagementMetrics  # noqa: E402

# --------------------------------------------------------------------------- Part B: policy simulation


def _observe(sim: EngagementSimulator, rng: np.random.Generator, arm: ArmKey) -> float:
    """Noisy observed save rate (fraction) for one post on an arm."""
    return float(sim.expected_save_rate(arm) * rng.lognormal(0.0, 0.18))


def _as_metric(arm: ArmKey, save_rate: float, idx: int) -> EngagementMetrics:
    reach = 3000
    return EngagementMetrics(
        content_id=f"sim_{idx}",
        campaign_id="sim",
        pillar=arm.pillar,
        content_format=ContentFormat(arm.content_format),
        target_audience=arm.audience,
        reach=reach,
        likes=int(reach * 0.04),
        comments=int(reach * 0.004),
        saves=int(round(reach * save_rate)),
        shares=int(reach * 0.006),
        posting_hour=arm.posting_hour,
        data_source=DataSourceType.SYNTHETIC,
    )


def simulate_policies(
    brand: BrandIdentity,
    worlds: int = 10,
    seeds: int = 10,
    rounds: int = 4,
    posts_per_round: int = 7,
) -> dict[str, dict[str, float]]:
    """Compare planning policies; uplift = mean save rate of last round vs first round."""
    pillars = brand.pillar_names
    formats = [f for f, w in brand.format_mix.items() if w > 0]
    hours = sorted({t.split(":")[0].zfill(2) for t in brand.posting_times})
    audiences = [s.name for s in brand.audience_segments]
    base_pillar = {p.name: float(p.target_share_pct) for p in brand.content_pillars}
    base_format = {k: float(v) for k, v in brand.format_mix.items()}
    engine, optimizer = AnalyticsEngine(), OptimizationEngine()
    time_for_hour = {t.split(":")[0].zfill(2): t for t in brand.posting_times}

    def arms_from_plan(pmix: dict[str, float], fmix: dict[str, float], times: dict[str, str] | None) -> list[ArmKey]:
        plan = build_slot_plan(posts_per_round, pmix, fmix, audiences, brand.posting_times, times)
        return [ArmKey(s.pillar, s.content_format, s.posting_time.split(":")[0].zfill(2), s.target_audience) for s in plan]

    results: dict[str, list[float]] = {k: [] for k in ("fixed_brand_mix", "rule_based_optimizer", "thompson_bandit", "oracle")}
    diversity: dict[str, list[int]] = {k: [] for k in results}
    for w in range(worlds):
        sim = EngagementSimulator(world_seed=f"benchmark-world-{w}")
        oracle_arm = max(
            (ArmKey(p, f, h, a) for p in pillars for f in formats for h in hours for a in audiences),
            key=sim.expected_save_rate,
        )
        for seed in range(seeds):
            for policy in results:
                rng = np.random.default_rng(10_000 * w + seed)
                pmix, fmix, times = dict(base_pillar), dict(base_format), None
                post = {d: {k: [1.0, 30.0] for k in keys} for d, keys in (("p", pillars), ("f", formats), ("h", hours))}
                round_means: list[float] = []
                for rnd in range(rounds):
                    if policy == "thompson_bandit" and rnd > 0:
                        arms = []
                        for i in range(posts_per_round):
                            pick = {d: max(post[d], key=lambda k, d=d: rng.beta(*post[d][k])) for d in post}
                            arms.append(ArmKey(pick["p"], pick["f"], pick["h"], audiences[i % len(audiences)]))
                    elif policy == "oracle" and rnd > 0:
                        arms = [oracle_arm] * posts_per_round
                    else:
                        arms = arms_from_plan(pmix, fmix, times)
                    obs = [_observe(sim, rng, a) for a in arms]
                    round_means.append(float(np.mean(obs)) * 100.0)
                    if policy == "rule_based_optimizer":
                        metrics = [_as_metric(a, o, i) for i, (a, o) in enumerate(zip(arms, obs))]
                        rec = optimizer.recommend("sim", engine.analyze(metrics), pmix, fmix, brand.posting_times)
                        pmix = rec.recommended_pillar_mix or pmix
                        fmix = rec.recommended_format_mix or fmix
                        times = {k: v for k, v in rec.recommended_posting_times.items() if v in time_for_hour.values()} or times
                    elif policy == "thompson_bandit":
                        for a, o in zip(arms, obs):
                            succ = o * 100.0  # pseudo-successes per 100 reach
                            for d, key in (("p", a.pillar), ("f", a.content_format), ("h", a.posting_hour)):
                                post[d][key][0] += succ
                                post[d][key][1] += max(0.0, 100.0 - succ)
                results[policy].append((round_means[-1] - round_means[0]) / max(round_means[0], 1e-6) * 100.0)
                diversity[policy].append(len({a.pillar for a in arms}))

    summary: dict[str, dict[str, float]] = {}
    for policy, vals in results.items():
        arr = np.array(vals)
        std = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
        summary[policy] = {
            "mean_uplift_pct": round(float(np.mean(arr)), 2),
            "ci95_half_width_pct": round(1.96 * std / np.sqrt(len(arr)), 2),
            "runs": len(arr),
            "final_week_distinct_pillars": round(float(np.mean(diversity[policy])), 2),
            "pillars_available": len(pillars),
        }
    return summary


def _save_uplift_plot(comparison: dict[str, dict[str, float]], out_path: Path) -> None:
    keys = ["fixed_brand_mix", "rule_based_optimizer", "thompson_bandit", "oracle"]
    labels = ["Fixed brand mix", "Our optimizer", "Thompson bandit", "Oracle (upper bound)"]
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        values = [comparison[k]["mean_uplift_pct"] for k in keys]
        errors = [comparison[k]["ci95_half_width_pct"] for k in keys]
        fig, ax = plt.subplots(figsize=(8, 4.4))
        bars = ax.bar(
            labels,
            values,
            yerr=errors,
            capsize=5,
            color=["#9aa5b1", "#0052cc", "#52606d", "#d0d5db"],
            edgecolor="#111111",
        )
        for bar, key, value, err in zip(bars, keys, values, errors):
            kept = comparison[key].get("final_week_distinct_pillars")
            total = comparison[key].get("pillars_available")
            note = f"{value:+.1f}%"
            if kept is not None and total:
                note += f"\nkeeps {kept:.1f}/{total} topics"
            ax.annotate(
                note,
                (bar.get_x() + bar.get_width() / 2, max(value, 0) + err),
                xytext=(0, 4),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=9,
            )
        ax.axhline(0, color="#111111", linewidth=0.8)
        ax.set_ylim(top=max(v + e for v, e in zip(values, errors)) * 1.3)
        ax.set_ylabel("Save-rate uplift, week 4 vs week 1 (%)")
        runs = comparison["fixed_brand_mix"]["runs"]
        ax.set_title(f"Optimizer vs alternatives: {runs} simulated runs (error bars = 95% CI)")
        ax.spines[["top", "right"]].set_visible(False)
        fig.tight_layout()
        fig.savefig(out_path, dpi=140)
        plt.close(fig)
    except Exception as exc:  # noqa: BLE001
        print(f"warning: could not draw {out_path.name}: {exc}", file=sys.stderr)


# --------------------------------------------------------------------------- Part A: live content loop


def _approve_and_publish(orch: MarketingOrchestrator, run: CampaignRunResult) -> dict[str, int]:
    """Stand-in reviewer: approves every item that passes blocking checks and attaches stand-in media
    (a human would read them and pick the best images / video from the media pool)."""
    approved = blocked = 0
    for outcome in run.outcomes:
        try:
            orch.approve_content(outcome.item.content_id, ApprovalStatus.APPROVED, reviewer="benchmark_reviewer")
            approved += 1
        except ValueError:
            blocked += 1
            continue
        attach_stand_in_media(orch.service.repo, outcome.item)
        orch.publish_content(outcome.item.content_id)
    return {"approved": approved, "blocked_by_validation": blocked}


def _stats(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {
        "mean": round(float(np.mean(values)), 2),
        "std": round(float(np.std(values, ddof=1)) if len(values) > 1 else 0.0, 2),
        "n": len(values),
    }


def _write_rating_sheet(path: Path, runs: list[CampaignRunResult]) -> None:
    """Blind sheet for a native Arabic speaker; filled sheets enable judge-vs-human agreement."""
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["content_id", "audience", "arabic_caption", "fluency_1_5", "naturalness_1_5", "brand_voice_1_5", "rater"])
        for run in runs:
            for o in run.outcomes:
                writer.writerow([o.item.content_id, o.item.post.target_audience, o.item.post.arabic_caption, "", "", "", ""])


def _human_agreement(sheet: Path, judge_by_id: dict[str, float]) -> dict[str, Any] | None:
    """Spearman-free simple agreement: mean absolute error and Pearson r between judge and human."""
    if not sheet.exists():
        return None
    pairs: list[tuple[float, float]] = []
    with sheet.open(encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            try:
                human = np.mean([float(row["fluency_1_5"]), float(row["naturalness_1_5"])])
            except (TypeError, ValueError, KeyError):
                continue
            if row.get("content_id") in judge_by_id:
                pairs.append((judge_by_id[row["content_id"]], float(human)))
    if len(pairs) < 3:
        return None
    j, h = np.array(pairs).T
    return {"n": len(pairs), "mae": round(float(np.mean(np.abs(j - h))), 2), "pearson_r": round(float(np.corrcoef(j, h)[0, 1]), 2)}


def run_benchmark(output_dir: Path | None = None, force_offline: bool = False, days: int = 7) -> dict[str, Any]:
    """Execute benchmark and write timestamped JSON + results.md + uplift.png."""
    target_dir = output_dir or (PROJECT_ROOT / "benchmarks")
    (target_dir / "runs").mkdir(parents=True, exist_ok=True)
    settings = load_settings()
    use_offline = force_offline or not settings.is_live_llm_enabled
    brand = load_brand_identity(settings.brand_path)
    wall_start = time.perf_counter()

    with tempfile.TemporaryDirectory() as tmp_dir:
        isolated = Settings(**{**settings.__dict__, "database_path": Path(tmp_dir) / "benchmark.db",
                               "gemini_api_key": "" if use_offline else settings.gemini_api_key,
                               "publishing_mode": "dry_run"})
        orch = MarketingOrchestrator(settings=isolated, llm_client=OfflineDemoLLMClient() if use_offline else None)
        start = (date.today() + timedelta(days=1)).isoformat()

        t0 = time.perf_counter()
        base = orch.run_campaign_pipeline("Benchmark baseline", brand.marketing_objectives[0], duration_days=days, start_date=start)
        base_wall = time.perf_counter() - t0
        base_review = _approve_and_publish(orch, base)
        base_summary, base_rec = orch.simulate_and_analyze_campaign(base.campaign.campaign_id)

        t1 = time.perf_counter()
        opt = orch.run_campaign_pipeline(
            "Benchmark optimized",
            brand.marketing_objectives[0],
            duration_days=days,
            optimization_insights=base_rec.action_items,
            pillar_mix=base_rec.recommended_pillar_mix or None,
            format_mix=base_rec.recommended_format_mix or None,
            posting_time_by_format=base_rec.recommended_posting_times or None,
            source_campaign_id=base.campaign.campaign_id,
            start_date=(date.today() + timedelta(days=1 + days)).isoformat(),
        )
        opt_wall = time.perf_counter() - t1
        opt_review = _approve_and_publish(orch, opt)
        opt_summary, _ = orch.simulate_and_analyze_campaign(opt.campaign.campaign_id)

        runs = [base, opt]
        outcomes = base.outcomes + opt.outcomes
        evals = [o.evaluation for o in outcomes if o.evaluation is not None]
        n_assets = len(outcomes)

        # Self-preference check: re-score the same final items with the generator model as judge
        self_judge: dict[str, Any] | None = None
        if not use_offline and settings.uses_separate_judge and evals:
            gen_judge = LLMContentEvaluator(
                create_llm_client(settings.gemini_api_key, settings.gemini_model, requests_per_minute=settings.gemini_rpm, temperature=0.0),
                settings.prompts_dir,
                pass_threshold=settings.eval_pass_threshold,
            )
            deltas_avg, deltas_brand = [], []
            for o in outcomes:
                if o.evaluation is None:
                    continue
                try:
                    self_ev = gen_judge.evaluate(o.item, brand)
                except Exception:  # noqa: BLE001
                    continue
                if self_ev is not None:
                    deltas_avg.append(self_ev.scores.average_score - o.evaluation.scores.average_score)
                    deltas_brand.append(self_ev.scores.brand_consistency - o.evaluation.scores.brand_consistency)
            if deltas_avg:
                self_judge = {
                    "self_judge_model": settings.gemini_model,
                    "mean_delta_avg_score": round(float(np.mean(deltas_avg)), 2),
                    "mean_delta_brand_consistency": round(float(np.mean(deltas_brand)), 2),
                    "n": len(deltas_avg),
                }

        gen_tokens_in = sum(o.item.input_tokens for o in outcomes)
        gen_tokens_out = sum(o.item.output_tokens for o in outcomes)
        judge_tokens = sum(o.judge_tokens for o in outcomes)
        planner_tokens = base.planner_tokens + opt.planner_tokens
        total_tokens = gen_tokens_in + gen_tokens_out + judge_tokens + planner_tokens
        cost = isolated.estimate_cost_usd(gen_tokens_in + int((judge_tokens + planner_tokens) * 0.8),
                                          gen_tokens_out + int((judge_tokens + planner_tokens) * 0.2))
        latencies = [o.item.generation_latency_ms for o in outcomes]
        first_pass_valid = sum(1 for o in outcomes if o.item.revision_count == 0 and o.validation.is_valid)
        revised = sum(1 for o in outcomes if o.item.revision_count > 0)
        escalated = sum(1 for o in outcomes if o.escalated_to_human)
        judge_models = sorted({e.judge_model for e in evals if e.judge_model})

        # Autonomy from actual action counts
        judge_calls = sum(o.judge_calls for o in outcomes)
        automated_actions = (
            2  # planner calls
            + n_assets  # generation
            + n_assets  # deterministic validation
            + judge_calls
            + revised
            + base_review["approved"] + opt_review["approved"]  # publish calls
            + 4  # metric ingestion + optimization, per campaign
        )
        human_decisions = n_assets  # one approve/reject decision per asset (bulk-approve makes it 1 click)
        autonomy_pct = round(automated_actions / (automated_actions + human_decisions) * 100.0, 1)

        save_uplift = round(
            (opt_summary.average_save_rate - base_summary.average_save_rate) / max(base_summary.average_save_rate, 0.01) * 100.0, 2
        )
        eng_uplift = round(
            (opt_summary.average_engagement_rate - base_summary.average_engagement_rate)
            / max(base_summary.average_engagement_rate, 0.01) * 100.0, 2
        )
        sheet = target_dir / "arabic_rating_sheet.csv"
        if not use_offline:
            _write_rating_sheet(sheet, runs)
        human = _human_agreement(target_dir / "arabic_ratings_filled.csv", {e.content_id: e.scores.arabic_quality for e in evals})

        sim = simulate_policies(brand)
        _save_uplift_plot(sim, target_dir / "uplift.png")

        results: dict[str, Any] = {
            "run_timestamp_utc": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            "llm_mode": "offline_demo" if use_offline else "gemini_live",
            "generator_model": settings.gemini_model,
            "judge_models_used": judge_models,
            "assets": n_assets,
            "brand_consistency": _stats([e.scores.brand_consistency for e in evals]),
            "arabic_quality": _stats([e.scores.arabic_quality for e in evals]),
            "arabic_fluency": _stats([e.scores.arabic_fluency for e in evals]),
            "arabic_naturalness": _stats([e.scores.arabic_naturalness for e in evals if e.scores.arabic_naturalness is not None]),
            "overall_judge_score": _stats([e.scores.average_score for e in evals]),
            "self_judge_bias": self_judge,
            "human_arabic_agreement": human,
            "first_pass_valid_pct": round(first_pass_valid / n_assets * 100.0, 1) if n_assets else 0.0,
            "revision_rate_pct": round(revised / n_assets * 100.0, 1) if n_assets else 0.0,
            "escalated_to_human_pct": round(escalated / n_assets * 100.0, 1) if n_assets else 0.0,
            "blocked_at_approval": base_review["blocked_by_validation"] + opt_review["blocked_by_validation"],
            "failed_slots": base.failed_slots + opt.failed_slots,
            "content_loop": {
                "baseline_save_rate_pct": base_summary.average_save_rate,
                "optimized_save_rate_pct": opt_summary.average_save_rate,
                "save_rate_uplift_pct": save_uplift,
                "baseline_engagement_rate_pct": base_summary.average_engagement_rate,
                "optimized_engagement_rate_pct": opt_summary.average_engagement_rate,
                "engagement_rate_uplift_pct": eng_uplift,
                "measured_items": [base_summary.total_items, opt_summary.total_items],
                "baseline_format_mix": base.campaign.format_mix,
                "optimized_format_mix": opt.campaign.format_mix,
                "optimized_pillar_mix": opt.campaign.pillar_mix,
                "optimized_posting_times": opt.campaign.posting_time_by_format,
            },
            "policy_simulation": sim,
            "tokens_total": total_tokens,
            "tokens_per_asset": round(total_tokens / n_assets, 1) if n_assets else 0.0,
            "cost_usd_payg_total": round(cost, 5),
            "cost_usd_payg_per_asset": round(cost / n_assets, 6) if n_assets else 0.0,
            "price_basis_usd_per_m": [settings.price_input_per_m_usd, settings.price_output_per_m_usd],
            "generation_latency_ms_p50": round(float(np.percentile(latencies, 50)), 1) if latencies else 0.0,
            "generation_latency_ms_p95": round(float(np.percentile(latencies, 95)), 1) if latencies else 0.0,
            "wall_clock_s_per_asset_incl_judge_and_pacing": round((base_wall + opt_wall) / n_assets, 1) if n_assets else 0.0,
            "autonomy_unattended_pct": autonomy_pct,
            "automated_actions": automated_actions,
            "human_decisions": human_decisions,
            "benchmark_wall_clock_s": round(time.perf_counter() - wall_start, 1),
        }

    ts = results["run_timestamp_utc"]
    (target_dir / "runs" / f"{ts}.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (target_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (target_dir / "results.md").write_text(render_markdown(results), encoding="utf-8")
    return results


def _fmt(stat: dict[str, float] | None) -> str:
    return f"{stat['mean']} ± {stat['std']} (n={stat['n']})" if stat else "not evaluated (offline)"


def render_markdown(r: dict[str, Any]) -> str:
    """Render the results table used verbatim in the README."""
    loop = r["content_loop"]
    sim = r["policy_simulation"]
    sj = r.get("self_judge_bias")
    human = r.get("human_arabic_agreement")
    lines = [
        "# Insta Bay Benchmark Results",
        "",
        f"- Run (UTC): `{r['run_timestamp_utc']}` · mode `{r['llm_mode']}` · generator `{r['generator_model']}` · judge {', '.join(f'`{m}`' for m in r['judge_models_used']) or 'n/a'}",
        f"- Assets: {r['assets']} (baseline + optimized campaign) · benchmark wall clock {r['benchmark_wall_clock_s']} s",
        "",
        "| Metric | Result | How it is measured |",
        "|---|---|---|",
        f"| Brand consistency (1–5) | {_fmt(r['brand_consistency'])} | Independent LLM judge, anchored rubric; generator never grades itself |",
        f"| Arabic quality (1–5) | {_fmt(r['arabic_quality'])} | Mean of judge `arabic_fluency` {(_fmt(r['arabic_fluency']))} and `arabic_naturalness` (anti-translationese) {(_fmt(r['arabic_naturalness']))} |",
        f"| Overall judge score (1–5) | {_fmt(r['overall_judge_score'])} | Mean of 7 rubric dimensions |",
        "| Self-judge bias | "
        + (f"{sj['mean_delta_avg_score']:+} avg / {sj['mean_delta_brand_consistency']:+} brand (n={sj['n']}) when `{sj['self_judge_model']}` grades its own output" if sj else "n/a")
        + " | Same items re-scored by the generator model |",
        f"| Save rate before → after loop | {loop['baseline_save_rate_pct']}% → {loop['optimized_save_rate_pct']}% ({loop['save_rate_uplift_pct']:+}%) | Live-generated campaigns, simulated audience, n={loop['measured_items']} |",
        f"| Engagement rate before → after | {loop['baseline_engagement_rate_pct']}% → {loop['optimized_engagement_rate_pct']}% ({loop['engagement_rate_uplift_pct']:+}%) | Same |",
        f"| Policy sim: fixed brand mix | {sim['fixed_brand_mix']['mean_uplift_pct']:+}% ± {sim['fixed_brand_mix']['ci95_half_width_pct']} | Round 4 vs 1 save rate, {sim['fixed_brand_mix']['runs']} runs (10 hidden worlds × 10 seeds), 95% CI |",
        f"| Policy sim: **our optimizer** | {sim['rule_based_optimizer']['mean_uplift_pct']:+}% ± {sim['rule_based_optimizer']['ci95_half_width_pct']} · {sim['rule_based_optimizer']['final_week_distinct_pillars']}/{sim['rule_based_optimizer']['pillars_available']} pillars in final week | Bounded reweighting with on-brand floors |",
        f"| Policy sim: Thompson bandit | {sim['thompson_bandit']['mean_uplift_pct']:+}% ± {sim['thompson_bandit']['ci95_half_width_pct']} · {sim['thompson_bandit']['final_week_distinct_pillars']}/{sim['thompson_bandit']['pillars_available']} pillars | Factorised Beta posteriors per pillar / format / hour, no brand constraints |",
        f"| Policy sim: oracle | {sim['oracle']['mean_uplift_pct']:+}% ± {sim['oracle']['ci95_half_width_pct']} · {sim['oracle']['final_week_distinct_pillars']}/{sim['oracle']['pillars_available']} pillars | Upper bound: always the single best arm (ignores brand diversity) |",
        f"| Tokens per asset | {r['tokens_per_asset']} | Generator + judge + planner share, from API usage metadata |",
        f"| Cost per asset (PAYG equiv.) | ${r['cost_usd_payg_per_asset']} | At ${r['price_basis_usd_per_m'][0]}/${r['price_basis_usd_per_m'][1]} per 1M in/out tokens; free tier = $0 |",
        f"| Latency per generation call | p50 {r['generation_latency_ms_p50']} ms / p95 {r['generation_latency_ms_p95']} ms | Model time only |",
        f"| Wall clock per asset | {r['wall_clock_s_per_asset_incl_judge_and_pacing']} s | Incl. judge, revisions and free-tier pacing |",
        f"| Quality gate | {r['first_pass_valid_pct']}% first-pass valid · {r['revision_rate_pct']}% auto-revised · {r['escalated_to_human_pct']}% flagged | Deterministic validator + judge threshold |",
        f"| Autonomy | {r['autonomy_unattended_pct']}% of actions unattended ({r['automated_actions']} automated vs {r['human_decisions']} human decisions) | Human gate = approve/reject per asset before publish |",
    ]
    if human:
        lines.append(f"| Judge vs native-speaker Arabic | MAE {human['mae']}, r={human['pearson_r']} (n={human['n']}) | `benchmarks/arabic_ratings_filled.csv` |")
    lines += [
        "",
        "Uplift numbers come from a simulated audience (see docs/RESEARCH.md §Simulator), not live Instagram traffic.",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Insta Bay benchmarks.")
    parser.add_argument("--mode", choices=["live", "offline"], default="offline")
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252 and choke on "→"
    out = run_benchmark(force_offline=(args.mode == "offline"), days=args.days)
    print(render_markdown(out))
