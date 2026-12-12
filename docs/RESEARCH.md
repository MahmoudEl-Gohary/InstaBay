# Research & SOTA Grounding (`docs/RESEARCH.md`)

This document summarizes the research and engineering patterns that informed the Insta Bay Marketing Engine, what was adopted, and what was rejected.

## 1. LLM-as-a-Judge & Bias Mitigation
- **Source:** Zheng et al. (2023), *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena* ([arXiv:2306.05685](https://arxiv.org/abs/2306.05685)).
- **Known Biases:** Self-preference bias (models scoring their own outputs higher), verbosity bias, and score inflation.
- **Adopted:**
  - Separate configurable `JUDGE_MODEL` (`Settings.effective_judge_model`) so evaluation can use a different model than generation.
  - Explicit 6-dimension 1–5 rubric with per-dimension text explanations (`ContentEvaluation.score_explanations`).
  - Deterministic pre-checks (`ContentValidator`) run *before* LLM evaluation so structural or factual violations cannot be masked by high subjective scores.
  - Strict separation between offline demo mode (returns `"not evaluated (offline)"` with `None` scores) and live evaluation.
- **Rejected:** Treating LLM scores as ground truth without human calibration (`benchmarks/human_ratings.csv` provides a 10-asset human Arabic baseline).

## 2. Bounded Self-Refinement
- **Source:** Madaan et al. (2023), *Self-Refine: Iterative Refinement with Self-Feedback* ([arXiv:2303.17651](https://arxiv.org/abs/2303.17651)).
- **Adopted:** Structured feedback from both deterministic validator and LLM evaluator is fed back to the generator in `RevisionWorkflow`, strictly bounded to `max_revisions = 1` before human escalation.
- **Rejected:** Unbounded multi-turn agent loops, which increase token cost and latency without guaranteed convergence.

## 3. Bandit Optimization vs. Rule-Based Exploitation
- **Source:** Agrawal & Goyal (2012), *Analysis of Thompson Sampling for the Multi-armed Bandit Problem* (COLT 2012, [arXiv:1111.1797](https://arxiv.org/abs/1111.1797)).
- **Adopted & Compared:** In `benchmarks/simulator.py` (isolated from `app/optimizer/`), we benchmarked **No Optimizer**, **Rule-Based Exploitation + 25% Exploration Reserve** (`OptimizationEngine`), and **Thompson Sampling** over `4 pillars x 3 formats x 2 time slots = 24 arms` across 20 seeds x 4 rounds.
- **Finding:** Over short 4-round horizons (28 total posts across 24 arms), Thompson Sampling spends most budget exploring (`+1.19% +/- 8.49%`), whereas rule-based pillar/format aggregation with a 25% exploration reserve achieves faster short-horizon uplift (`+42.76% +/- 6.59%`) while preventing collapse into a single format.

## 4. Bilingual Arabic & English Generation
- **Adopted:** Audience-aware `arabic_register` per `AudienceSegment` (Egyptian-leaning blend for domestic travelers, Gulf-friendly MSA for GCC visitors, clear MSA for European tourists) paired with editorial English as parallel transcreation rather than literal translation.

## 5. Structured Output & Plain-Python Orchestration
- **Adopted:** Native JSON mode + Pydantic v2 schema validation + SQLite-backed background job runner (`MarketingService`).
- **Rejected:** LangGraph / CrewAI / AutoGen and vector RAG (brand identity is a compact ~3 KB JSON document, so full-context injection avoids retrieval noise).
