# Architecture

## Design in one sentence
A **deterministic workflow with LLM workers at the creative steps**: code decides *structure* (which pillar, format and time each slot gets; what is valid; what may be published), and LLMs do the parts that need judgment and language (ideas, bilingual copy, Reel storyboards, critique). Every hand-off is a typed Pydantic object persisted in SQLite, and a human approves every asset before anything is sent.

```
                       ┌──────────────────────── feedback loop ─────────────────────────┐
                       │                                                                 │
  brief.md ──► Brand Strategist ──► BrandIdentity (JSON, human-editable)                 │
                 (LLM)                    │                                              │
                                          ▼                                              │
                 Slot planner (code) ── pillar / format / time / audience per day ◄── Optimizer (code)
                                          │                                               ▲
                                          ▼                                               │
                 Campaign planner (LLM) ── creative idea + CTA per slot                   │
                                          │                                               │
                     ┌────────────────────┴─── per slot, background job ──┐              │
                     ▼                                                     │              │
          Copywriter / Reel director (LLM: gemini-3.5-flash-lite)          │              │
                     ▼                                                     │              │
          Deterministic validator (code: limits, banned claims, Reel math) │              │
                     ▼                                                     │              │
          Independent judge (LLM: gemini-3.5-flash, 7-dim rubric)          │              │
                     ▼  below threshold?                                   │              │
          Bounded revision (LLM, max 1, fed validator + judge feedback) ───┘              │
                     ▼                                                                    │
          HUMAN review & approval (bound to SHA-256 content hash)                         │
                     ▼                                                                    │
          Publisher adapter ── dry run (records exact Graph API calls) | MetaGraphPublisher
                     ▼                                                                    │
          Metrics source ── simulated audience (dry run) | Instagram Insights (live) ──► Analytics
```

## Components and roles

| Role | Module | Kind | Input → output |
|---|---|---|---|
| Brand strategist | `app/brand/strategist.py` | LLM | thin brief (`data/brand/brief.md`) → `BrandIdentity` |
| Slot planner | `app/planner/slot_plan.py` | code | pillar mix, format mix, audiences, posting times → day skeleton |
| Campaign planner | `app/planner/planner.py` + `prompts/planner.md` | LLM | skeleton + brand + optimizer lessons → calendar ideas |
| Copywriter / Reel director | `app/generator/generator.py` + `prompts/*_generator.md` | LLM | slot → bilingual caption, hashtags, CTA, visual brief, storyboard |
| Validator | `app/evaluator/validator.py` | code | blocking errors / warnings (caption limits, banned claims EN+AR, hashtag rules, Reel scene math) |
| Judge | `app/evaluator/llm_evaluator.py` + `prompts/evaluator.md` | LLM (different model) | 7-dimension 1–5 scores + problems + suggestions |
| Reviser | `app/generator/revision.py` + `prompts/revision.md` | LLM | ≤1 rewrite using explicit validator + judge feedback, then re-check |
| Human gate | `app/approval/manager.py`, `/content/{id}` | human | approve / reject / revise / edit; approval bound to content hash |
| Publisher | `app/publishing/{graph_plan,mock_instagram,meta_graph}.py` | code | approval + limits + quota gates → Graph API calls (dry run records them) |
| Measurement | `app/analytics/{simulator,synthetic,meta_insights,engine}.py` | code | published items → metrics → breakdowns by pillar / format / hour / CTA |
| Optimizer | `app/optimizer/engine.py` | code | analytics → next pillar mix, format mix, posting times, planner instructions |
| Orchestration | `app/services/marketing_service.py` | code | background jobs, retries, cancellation, audit log, pacing |

## State
SQLite (`data/instabay.db`): campaigns (with the mixes used and `source_campaign_id`, so every optimized campaign links to the one it learned from), content items, evaluations (with the judge model used), approval events (with content hash), publishing events (with the Graph API request plan), engagement metrics (one row per item and source, idempotent), optimization recommendations, jobs / job items, and an append-only audit log.

## Why this shape
- **Mixes are enforced in code, not prompted.** LLMs are unreliable at hitting quotas ("3 Reels, 2 carousels"). Allocating slots deterministically means the optimizer's recommendation demonstrably changes the next batch, and the LLM's job is reduced to what it is good at.
- **The generator never grades itself.** The judge is a different model (`JUDGE_MODEL`), and the benchmark measures how much self-grading would inflate scores.
- **The human gate is enforced in three places**: the service refuses to approve content that fails blocking checks; approvals bind to a SHA-256 of the content, so any edit voids them; and both publishers re-verify approval independently before any call.
- **Dry run and live share one code path.** `graph_plan.py` builds the exact Graph API calls and runs the gates for both adapters, so a dry run shows precisely what going live would send.
- **The simulator stands in for Instagram, and only the simulator.** It reacts to the content and plan, it is hidden from the optimizer, and it is swapped out for Insights when publishing goes live.

## Runtime
FastAPI + Jinja2 + HTMX (polling only on the job page; everything works without JavaScript). Generation runs in a background thread per job with per-slot error isolation, retry of failed slots, cancellation, and recovery of stale jobs after a restart. The LLM client paces requests per model across threads (free-tier RPM) and honours the server's `retryDelay` on HTTP 429.
