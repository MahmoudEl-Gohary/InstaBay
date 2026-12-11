# Insta Bay Benchmark Results

- **LLM Mode:** `offline_demo`
- **Samples Evaluated:** `14` assets (7 baseline + 7 optimized)
- **Simulation Notice:** Engagement uplift is computed from seeded synthetic metrics (`random_state=42`).

| Metric | Value | Measurement Method |
|---|---|---|
| Brand Consistency (1-5) | 4.5 | 6-dimension rubric evaluation across 14 generated assets |
| Arabic Quality (1-5) | 4.5 | Rubric score for Arabic fluency, register, and non-literal adaptation |
| Optimization Uplift (Save Rate, Simulated) | 2.76% -> 2.9% (5.07%) | Seeded synthetic metrics before vs. after optimizer loop |
| Optimization Uplift (Engagement Rate, Simulated) | 9.03% -> 9.33% (3.32%) | Seeded synthetic metrics before vs. after optimizer loop |
| Efficiency (Latency / Tokens) | 0.05 ms / 0.0 tokens | Measured per generated asset |
| Autonomy | 85.7% unattended | 6/7 stages automated; mandatory human approval gate before publish |
