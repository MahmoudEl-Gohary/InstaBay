# Insta Bay Benchmark Results

- Run (UTC): `20261212T074446Z` · mode `gemini_live` · generator `gemini-3.5-flash-lite` · judge `gemini-3.5-flash`
- Assets: 14 (baseline + optimized campaign) · benchmark wall clock 253.5 s

| Metric | Result | How it is measured |
|---|---|---|
| Brand consistency (1–5) | 4.45 ± 0.18 (n=14) | Independent LLM judge, anchored rubric; generator never grades itself |
| Arabic quality (1–5) | 4.1 ± 0.47 (n=14) | Mean of judge `arabic_fluency` 4.11 ± 0.61 (n=14) and `arabic_naturalness` (anti-translationese) 4.09 ± 0.38 (n=14) |
| Overall judge score (1–5) | 4.24 ± 0.19 (n=14) | Mean of 7 rubric dimensions |
| Self-judge bias | +0.41 avg / +0.29 brand (n=14) when `gemini-3.5-flash-lite` grades its own output | Same items re-scored by the generator model |
| Save rate before → after loop | 2.12% → 2.85% (+34.43%) | Live-generated campaigns, simulated audience, n=[7, 7] |
| Engagement rate before → after | 7.27% → 8.22% (+13.07%) | Same |
| Policy sim: fixed brand mix | +0.88% ± 1.79 | Round 4 vs 1 save rate, 100 runs (10 hidden worlds × 10 seeds), 95% CI |
| Policy sim: **our optimizer** | +21.62% ± 3.77 · 3.76/4 pillars in final week | Bounded reweighting with on-brand floors |
| Policy sim: Thompson bandit | +27.69% ± 4.03 · 2.91/4 pillars | Factorised Beta posteriors per pillar / format / hour, no brand constraints |
| Policy sim: oracle | +71.88% ± 5.05 · 1.0/4 pillars | Upper bound: always the single best arm (ignores brand diversity) |
| Tokens per asset | 9149.6 | Generator + judge + planner share, from API usage metadata |
| Cost per asset (PAYG equiv.) | $0.001535 | At $0.1/$0.4 per 1M in/out tokens; free tier = $0 |
| Latency per generation call | p50 1552.2 ms / p95 2741.2 ms | Model time only |
| Wall clock per asset | 14.0 s | Incl. judge, revisions and free-tier pacing |
| Quality gate | 100.0% first-pass valid · 0.0% auto-revised · 0.0% flagged | Deterministic validator + judge threshold |
| Autonomy | 81.6% of actions unattended (62 automated vs 14 human decisions) | Human gate = approve/reject per asset before publish |

Uplift numbers come from a simulated audience (see docs/RESEARCH.md §Simulator), not live Instagram traffic.
