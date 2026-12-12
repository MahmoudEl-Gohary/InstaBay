# Approach & Research Note

What I drew on, what I adopted, what I rejected, and why.

## 1. Workflow over autonomous agents
- **Source.** Anthropic, *Building Effective Agents* (Dec 2024) — prefer simple, composable workflows (prompt chaining, evaluator-optimizer) and add autonomy only where it pays.
- **Adopted.** A typed pipeline with LLM workers at the creative steps and an **evaluator-optimizer** loop (generate → judge → revise). Control flow, quotas and safety live in code.
- **Rejected.** LangGraph, CrewAI and AutoGen. The process is a known DAG with a mandatory human gate, and a framework would add hidden retries, cost variance and debugging surface without adding capability. The boundaries (`BaseLLMClient`, `PublisherAdapter`, the metrics source) are where a framework or MCP tools could plug in later.

## 2. LLM-as-judge, and its biases
- **Sources.** Zheng et al. 2023, *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena* ([arXiv:2306.05685](https://arxiv.org/abs/2306.05685)). Panickssery et al. 2024, *LLM Evaluators Recognize and Favor Their Own Generations* ([arXiv:2404.13076](https://arxiv.org/abs/2404.13076)). Verga et al. 2024, *Replacing Judges with Juries* ([arXiv:2404.18796](https://arxiv.org/abs/2404.18796)). Liu et al. 2023, *G-Eval* ([arXiv:2303.16634](https://arxiv.org/abs/2303.16634)).
- **Adopted.**
  - **Cross-model judge.** `gemini-3.5-flash` judges `gemini-3.5-flash-lite` output.
  - **A measured self-preference check.** The benchmark re-scores the same items with the generator model and reports the delta.
  - **An anchored rubric.** Seven dimensions with explicit 1/3/5 anchors, a calibration instruction ("competent AI copy ≈ 3.5"), and required per-dimension justifications (G-Eval style).
  - **Hard rules stay out of the judge's hands.** Deterministic checks run before the judge, so a high subjective score can never mask a banned claim.
- **Rejected for now.** A full jury (PoLL) of 3 judges. On the free tier the judge model is limited to about 5 RPM, so a jury would triple wall-clock time. The judge client is pluggable, so adding a jury is configuration plus a few lines of code.

## 3. Bounded self-refinement with external feedback
- **Sources.** Madaan et al. 2023, *Self-Refine* ([arXiv:2303.17651](https://arxiv.org/abs/2303.17651)). Huang et al. 2023, *Large Language Models Cannot Self-Correct Reasoning Yet* ([arXiv:2310.01798](https://arxiv.org/abs/2310.01798)).
- **Adopted.** At most one automatic rewrite, driven by **external** signals (validator errors + independent judge feedback), never by "reflect on yourself". Whatever still fails is escalated to the human.
- **Rejected.** Unbounded refine loops. Self-correction without external feedback is unreliable, and every loop costs quota.

## 4. Arabic that is not machine translation
- **Sources.** Kocmi & Federmann 2023, *LLMs are State-of-the-Art Evaluators of Translation Quality* (GEMBA, [arXiv:2302.14520](https://arxiv.org/abs/2302.14520)), which supports LLM-based language-quality scoring. The broader translationese literature motivates scoring naturalness separately from fluency.
- **Adopted.**
  - Arabic is generated **in the same call** as English, as a parallel adaptation.
  - The Arabic register is set per audience: Egyptian-leaning for domestic guests, Gulf-friendly MSA for GCC, simple MSA for Europeans.
  - The judge scores `arabic_fluency` and `arabic_naturalness` (calques, English word order) separately, plus AR/EN message parity.
  - The benchmark writes a blind rating sheet (`benchmarks/arabic_rating_sheet.csv`). Once a native speaker fills it in, judge-vs-human MAE and correlation are reported automatically.
- **Rejected.** EN→AR post-translation, and reporting a "human baseline" that nobody actually rated.

## 5. Optimization: bandits vs bounded reweighting
- **Sources.** Agrawal & Goyal 2012, *Thompson Sampling* ([arXiv:1111.1797](https://arxiv.org/abs/1111.1797)). Russo et al. 2018, *A Tutorial on Thompson Sampling* ([arXiv:1707.02038](https://arxiv.org/abs/1707.02038)).
- **Adopted.** A transparent optimizer that moves the pillar mix, format mix and posting times toward winners by `(score / mean)^3`, clipped per round, with **floors so no pillar or format is ever dropped**. Its output is structured, so the slot planner applies it exactly.
- **Measured against alternatives.** The policy simulator compares four policies across 10 hidden worlds × 10 seeds: the fixed brand mix, our optimizer, a factorised Thompson bandit, and an oracle. The bandit learns somewhat faster but collapses brand diversity (see the README table: distinct pillars in the final week). For a brand account, consistency is part of the objective, so I chose the constrained optimizer and report the trade-off rather than hide it. The sharpness exponent was tuned on this simulator (1 was too timid).
- **Next step.** A constrained Thompson sampler (posterior sampling inside the floors) would likely capture most of both.

## 6. Simulated audience instead of fake numbers
- **Why.** There is no verified Business account (allowed by the brief), but the loop still needs a world that *reacts to what we publish*.
- **Adopted.** `app/analytics/simulator.py` is the stand-in for Instagram:
  - **Hidden structural effects.** Pillar, audience × pillar, and format × hour effects are derived from a hash of their names. It therefore works for any generated brand, with no pillar names hard-coded.
  - **Format priors.** Reels reach the most and carousels earn the most saves, in line with widely reported 2024–25 Instagram benchmarks. The magnitudes are assumptions.
  - **Content features.** CTA intent (save / share / comment, detected in EN and AR), caption length, and Reel hook length and duration all move the metrics.
  - **Reproducible and idempotent.** Noise is seeded on the content itself, and only *published* items are measured.
  - **Hidden.** The optimizer never imports the simulator.
- **Rejected.** LLM-persona audience simulation (Park et al. 2023, *Generative Agents*, [arXiv:2304.03442](https://arxiv.org/abs/2304.03442)). It is appealing, but its validity for predicting Instagram engagement is unproven, it would spend the free-tier quota, and it is not reproducible.

## 7. Retrieval
- **Rejected for now.** Vector RAG. The whole brand spec is about 4 KB and is injected in full. Retrieval would add noise and a dependency.
- **Where it would pay.** Retrieving past top-performing posts as few-shot examples once real Insights accumulate.

## 8. Instagram Graph API realism
- **Sources.** Meta, [Content Publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing) and [IG User Content Publishing Limit](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/content_publishing_limit).
- **Adopted.**
  - The 3-step container flow (create → poll `status_code` → `media_publish`), with carousel children and `REELS`.
  - A runtime quota read, plus a configurable 50-posts / rolling-24 h cap enforced in dry run too (Meta's current docs give 50; older pages say 25 or 100, so live mode reads the real value).
  - The 2,200-character caption and 30-hashtag limits.
  - Public media URLs only, no local files.
  - Token redaction.
  - Insights via `views` (not the deprecated `impressions` / `plays`).

## 9. Cost and free-tier engineering
- **Measured** (`flash-lite` stayed under its per-minute limit in an 18-call burst; `flash` hit HTTP 429 after 5 calls/min). That is why the generator runs at 15 RPM and the judge at 5 RPM.
- **Adopted.**
  - Per-model pacing, shared across threads.
  - 429 handling that honours the server's `retryDelay`.
  - Judge fallback to the generator model, recorded on the evaluation so benchmark numbers stay attributable.
  - Token accounting from API usage metadata.
  - Cost computed from configurable per-million prices (`LLM_PRICE_*`).
