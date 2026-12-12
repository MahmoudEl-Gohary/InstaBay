# Brief → Implementation Coverage

Traceability from every requirement in `InstaBay_AI_Challenge_Brief.docx` to where it is met. The "Gap found in audit" column records what was missing or only cosmetic before the 2026-12-12 audit, and how it was fixed.

## §3 Outcomes

| Brief requirement | Where it is met | Gap found in audit → fix |
|---|---|---|
| Strategy & brand: voice, visuals, pillars, hashtags, cadence from a thin brief | `app/brand/strategist.py` (LLM) → `data/brand/instabay.json`; `/brand`; [docs/BRAND.md](BRAND.md) | The brief was hard-coded in a route → now `data/brand/brief.md`, editable on `/brand`; the old brand is backed up on regenerate; posting windows and format mix are now structured brand fields |
| Feed posts + ≥1 Reel, captions, hashtags, script/storyboard, AR + EN | `app/generator/`, `prompts/post_generator.md`, `prompts/reel_generator.md` | AR/EN could contradict each other (seen in a live run) → parity rule in generator and judge prompts |
| Publish via real Graph API (dry run OK) with human approval first | `app/publishing/graph_plan.py`, `mock_instagram.py`, `meta_graph.py`; `/campaigns/{id}/publish` | `MetaGraphPublisher` existed but **was never wired** (`PUBLISHING_MODE=live` only showed a confirm page) → `build_publisher()` selects it; dry run now records the exact Graph API calls and enforces quota and caption limits |
| Measure: likes, reach, saves, comments, watch-through | `app/analytics/simulator.py`, `meta_insights.py`, `engine.py`; `/campaigns/{id}/results` | `MetaInsightsClient` was never called; synthetic metrics were generated for **unpublished and rejected** items, duplicated on every click, and ignored the content → only published items are measured, rows are idempotent, live media use Insights, and the simulator reacts to the content |
| Improve: adjust styles, formats, timing, topics on-brand | `app/optimizer/engine.py` → `app/planner/slot_plan.py` | Recommendations were only text, and the pillar / format mix form fields were **validated then discarded** → structured pillar mix, format mix and posting times, applied exactly by the slot planner; one-click "Generate next campaign" |

## §4 Innovation, research, benchmarking

| Requirement | Where | Gap → fix |
|---|---|---|
| Original architecture, justified | [ARCHITECTURE.md](ARCHITECTURE.md), [DECISIONS.md](DECISIONS.md) | Two divergent pipelines (orchestrator vs service) → orchestrator is now a facade over the service |
| Research: cite, adopt, reject | [RESEARCH.md](RESEARCH.md) | Expanded, with the measured bias check and a policy comparison |
| Brand consistency score + method | Benchmark → independent judge | Judge model setting existed but **was never used** (generator graded itself) → separate judge client plus a measured self-judge delta |
| Arabic quality score + method | Judge `arabic_fluency` + `arabic_naturalness`; blind native-speaker sheet | A "human baseline" CSV had no traceable raters or assets → no longer reported; the benchmark writes a real rating sheet |
| Optimization uplift before → after | Live content loop + policy simulator (10 worlds × 10 seeds) | The old simulator hard-coded pillar names and one truth table |
| Efficiency: tokens / $ / latency | Benchmark (usage metadata, configurable prices) | Cost used one flat per-token constant; input / output tokens were never recorded |
| Autonomy | Benchmark (counted actions vs human decisions) | Was a hard-coded `6/7` |

## §6 Constraints

| Constraint | Where |
|---|---|
| Free / low-cost | Gemini free tier; per-model pacing; 429 `retryDelay` handling; offline mode at $0 |
| Stub expensive parts honestly | Dry-run publisher and simulated audience, labelled everywhere; [GO_LIVE.md](GO_LIVE.md) swap table |
| Nothing auto-publishes | Hash-bound approval; approval refused for invalid content; both publishers re-check; live confirmation page |
| Official APIs only | Graph API Content Publishing + Insights; no scraping |

## §8 Deliverables

| Deliverable | Location |
|---|---|
| Repo + README (setup, architecture, assumptions, trade-offs) | [README.md](../README.md) |
| Benchmark table | README “Results”, `benchmarks/results.md`, `benchmarks/results.json`, `benchmarks/uplift.png` |
| Approach & research note | [RESEARCH.md](RESEARCH.md) |
| 3–5 min video walkthrough | **To record** — use the slide deck / README diagrams as the outline |
| One-week bilingual calendar + full Reel concept | `data/sample_outputs/sample_campaign_output.md` (exported from a live campaign by `scripts/export_deliverables.py`) |
| One-page brand identity | [BRAND.md](BRAND.md) (rendered from the brand JSON) |
| "If this were real" note | README “If this were real” |

## UX / navigation issues found and fixed

| Issue | Fix |
|---|---|
| Step bar linked to the **latest** campaign even while viewing another one | Step links follow the campaign being viewed; a "Working on … / Switch campaign" bar was added |
| Future steps were dead labels | Every step is a link; completed steps show ✓ based on real progress |
| Improve page wrote a new recommendation row on every page view | GET is read-only; recommendations persist only when used |
| Results allowed loading metrics before publishing | Button disabled with a "Publish approved items first" path |
| Bulk approve could approve items failing blocking checks | Checkboxes are hidden for invalid items; the service refuses; the API returns 409 |
| Judge problems and suggestions were never shown to the reviewer | Shown on the review page, with a hint to feed them into "Request revision" |
| "Approve & next" jumped to the next item even if it was already approved | Jumps to the next item still needing a decision; after the last approval, redirects to Publish |
| Regenerate skipped the judge (stale or missing scores) | Regenerate runs the full validator + judge + revision gate |
| Error messages in redirects were not URL-encoded | All flash messages are encoded |
| New-campaign estimates were hard-coded (1,800 tokens, 4–10 s) | Estimates come from this install's job history |
| Language-mode select did nothing | Removed (the brief requires both languages) |
| Live benchmark ran inside the HTTP request | Runs in a background thread with a status line |
