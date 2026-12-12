# Insta Bay Benchmark Results

- **Run Timestamp (UTC):** `20261212T050837Z`
- **LLM Mode:** `offline_demo` | **Model:** `gemini-3.5-flash-lite`
- **Samples:** `14` generated assets + 20-seed x 4-round optimizer simulation
- **Simulation Notice:** Uplift metrics are computed from isolated synthetic/hidden-ground-truth simulations, not real Instagram traffic.

| Metric | Value | Measurement Method |
|---|---|---|
| Brand Consistency (1-5) | Offline demo, not evaluated (std: N/A) | Rubric evaluation (Offline demo is not evaluated) |
| Arabic Quality (1-5) | Offline demo, not evaluated (std: N/A) | Rubric evaluation vs human baseline (4.47/5) |
| Campaign Save Rate (Simulated) | 2.76% -> 2.9% (5.07%) | Seeded synthetic metrics before vs. after optimizer loop |
| Simulator: No Optimizer (20x4) | 5.07% (+/- 6.69%) | Hidden ground-truth simulator, 95% CI |
| Simulator: Rule-Based (20x4) | 42.76% (+/- 6.59%) | Hidden ground-truth simulator, 95% CI |
| Simulator: Thompson Bandit (20x4) | 1.19% (+/- 8.49%) | Hidden ground-truth simulator, 95% CI |
| Latency p50 / p95 | 0.06 ms / 0.12 ms | Per generated asset |
| Tokens / Asset & PAYG Cost | 0.0 tokens / $0.0 | Free tier = $0; PAYG estimate at Flash rates |
| Revision Rate | 0.0% | Share of assets requiring automatic revision |
| Autonomy | 85.7% unattended (7 human touches/campaign) | 100.0% passed without human escalation |
