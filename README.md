# Insta Bay — AI Instagram Marketing Engine

An end-to-end, human-supervised system that runs Instagram marketing for **Insta Bay**, a fictional relaxed-luxury beach resort and spa in Hurghada on Egypt's Red Sea. From a thin brief it:

1. builds the brand,
2. plans a bilingual (Arabic + English) content calendar,
3. writes the posts and Reel storyboards,
4. checks and scores them with an independent AI judge,
5. waits for a human to approve,
6. publishes through the Instagram Graph API (dry run by default),
7. measures engagement,
8. and uses the results to plan a better next campaign.

| | |
|---|---|
| **Stack** | Python 3.11+ · FastAPI · Jinja2 + HTMX (works without JavaScript) · SQLite · Pydantic v2 · Google Gemini (`google-genai`) |
| **LLMs** | Generator `gemini-3.5-flash-lite` · independent judge `gemini-3.5-flash` (free tier) |
| **Runs offline?** | Yes. With no API key, a template "demo" mode exercises the whole loop at $0 and never fakes quality scores |
| **Tests** | `uv run pytest`: unit, integration (full UI click-through) and end-to-end |

---

## Contents
1. [Quick start](#1-quick-start)
2. [How it works (high-level view)](#2-how-it-works)
3. [Benchmark results](#3-benchmark-results)
4. [Using the app](#4-using-the-app)
5. ["If this were real"](#5-if-this-were-real)
6. [Repository map](#6-repository-map)
7. [Assumptions, trade-offs & limitations](#7-assumptions-trade-offs--limitations)
8. [Documentation index](#8-documentation-index)

---

## 1. Quick start

**Prerequisites:** Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync                      # install dependencies
cp .env.example .env         # Windows PowerShell: copy .env.example .env
```

Open `.env` and set `GEMINI_API_KEY` (free key from [Google AI Studio](https://aistudio.google.com/apikey)). If you leave it blank, the app runs in offline demo mode.

```bash
uv run uvicorn app.web.main:app --reload     # → http://127.0.0.1:8000  (API docs at /docs)
```

| Task | Command |
|---|---|
| Run tests | `uv run pytest` |
| Benchmark, offline (seconds, $0) | `uv run python benchmarks/run_benchmark.py --mode offline` |
| Benchmark, live Gemini (~4 min on the free tier) | `uv run python benchmarks/run_benchmark.py --mode live` |
| Export the brand one-pager + sample week | `uv run python scripts/export_deliverables.py --generate` |

<details>
<summary><strong>Configuration reference (.env)</strong></summary>

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | — | Blank = offline demo mode |
| `GEMINI_MODEL` / `JUDGE_MODEL` | `gemini-3.5-flash-lite` / `gemini-3.5-flash` | Generator and independent judge |
| `GEMINI_RPM` / `JUDGE_RPM` | `15` / `5` | Free-tier pacing per model; HTTP 429s also honour the server's `retryDelay` |
| `LLM_PRICE_INPUT_PER_M_USD` / `..._OUTPUT_...` | `0.10` / `0.40` | Price basis for cost reporting |
| `EVAL_PASS_THRESHOLD` / `MAX_REVISIONS` | `3.5` / `1` | Quality gate |
| `PUBLISHING_MODE` | `dry_run` | `live` + `META_ACCESS_TOKEN` + `IG_USER_ID` switches to the real Graph API ([GO_LIVE.md](docs/GO_LIVE.md)) |
| `PUBLIC_BASE_URL` | — | Public address of this app, so Meta can fetch *uploaded* pool media in live mode |
| `MEDIA_DIR` | `data/media` | Where uploaded pool files are stored |
| `META_IMAGE_URL` / `META_VIDEO_URL` | — | Legacy: imported once into the Media pool. Media is now chosen per post |
| `IG_DAILY_PUBLISH_LIMIT` | `50` | Rolling 24 h cap enforced in dry run (live mode reads the real quota) |
| `DATABASE_PATH` | `data/instabay.db` | SQLite file. Real environment variables override `.env` |

</details>

---

## 2. How it works

### The loop

```mermaid
flowchart LR
    A[Brief] --> B[Brand strategist<br/><i>LLM</i>]
    B --> C[Slot planner<br/><i>code</i>]
    C --> D[Campaign planner<br/><i>LLM</i>]
    D --> E[Copywriter &amp;<br/>Reel director<br/><i>LLM</i>]
    E --> F[Validator<br/><i>code</i>]
    F --> G[Independent judge<br/><i>different LLM</i>]
    G -- below threshold --> H[Reviser<br/><i>LLM, max 1×</i>]
    H --> F
    G -- pass --> I{{Human approval}}
    I --> J[Publisher<br/><i>Graph API / dry run</i>]
    J --> K[Measurement<br/><i>Insights / simulated audience</i>]
    K --> L[Optimizer<br/><i>code</i>]
    L -- next pillar mix, format mix, times --> C
```

**Design principle: code decides structure, LLMs do language and judgment.**

- **Code decides:**
  - which pillar, format, audience and posting time each day gets;
  - what is valid;
  - what may be published.
- **LLMs:**
  - invent ideas;
  - write natural Arabic and English (adapted, not translated);
  - script Reels;
  - critique the output.

That split is what makes the loop measurable: when the optimizer says "more carousels at 19:30", the next calendar contains exactly that.

### The roles

| # | Role | Kind | What it does |
|---|---|---|---|
| 1 | **Brand strategist** | LLM | Turns a short brief into a full brand: voice, pillars, audiences with Arabic register, hashtags, visual direction, cadence. Human-editable afterwards |
| 2 | **Slot planner** | code | Allocates days to pillars and formats exactly to the target mix, and spreads them so formats don't repeat back-to-back |
| 3 | **Campaign planner** | LLM | Writes the creative idea and CTA for each slot, informed by what the optimizer learned |
| 4 | **Copywriter / Reel director** | LLM | Bilingual caption, hashtags, CTA and visual brief; Reels also get a hook and scene-by-scene storyboard with AR/EN voice-over |
| 5 | **Validator** | code | Hard rules: Instagram limits (2,200 characters, 30 hashtags), banned claims in EN and AR, branded hashtag present, Reel scene timings add up |
| 6 | **Judge** | LLM (different model) | Scores 7 dimensions from 1 to 5: brand consistency, Arabic fluency, Arabic naturalness, English quality, audience fit, creativity, CTA. Gives reasons and fixes |
| 7 | **Reviser** | LLM | One automatic rewrite using the validator's and judge's feedback, then a re-check. Anything still weak is flagged to the human |
| 8 | **Human gate** | person | Approve, reject, edit or request revision. Approval is bound to a SHA-256 of the content, so any edit voids it |
| 9 | **Publisher** | code | Instagram Graph API container → status → publish flow, with quota and caption checks; the dry run records the exact calls |
| 10 | **Measurement + optimizer** | code | Measures reach, likes, comments, saves, shares and watch-through; finds what works; rebalances the next campaign within on-brand limits |

### Safety guarantees
- **Nothing publishes without approval.** Both publishers re-check the approval and the content hash themselves, not only the UI.
- **Content that fails a blocking check cannot be approved**, whether from the UI, bulk approve or the API (which returns 409).
- **Live publishing needs explicit configuration and a confirmation page.** Deleting a campaign never touches Instagram.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · design rationale: [docs/DECISIONS.md](docs/DECISIONS.md) · research basis: [docs/RESEARCH.md](docs/RESEARCH.md).

---

## 3. Benchmark results

Live run `20261212T074446Z`, 14 assets: a baseline week, then a week optimized from its results. Generator `gemini-3.5-flash-lite`, judge `gemini-3.5-flash`. Reproduce with `uv run python benchmarks/run_benchmark.py --mode live`. The full table is in [benchmarks/results.md](benchmarks/results.md) and the raw data in [results.json](benchmarks/results.json).

| Dimension | Result | How it is measured |
|---|---|---|
| **Brand consistency** | **4.45 / 5** (± 0.18) | Independent judge model with an anchored rubric; the generator never grades itself |
| **Arabic quality** | **4.10 / 5** (± 0.47) | Mean of judge fluency (4.11) and *naturalness* (4.09), which penalises translation-sounding Arabic |
| Self-grading bias (measured) | +0.41 overall, +0.29 brand | Same items re-scored by the generator model. This is why a separate judge is used |
| **Optimization uplift: live loop** | Save rate **2.12% → 2.85%** (+34%); engagement 7.27% → 8.22% (+13%) | Real generated campaigns, simulated audience, n = 7 per week (directional) |
| **Optimization uplift: policy simulation** | Our optimizer **+21.6%** ± 3.8, keeping 3.8 of 4 pillars · fixed mix +0.9% · Thompson bandit +27.7% but only 2.9 of 4 pillars · oracle +71.9% | 100 runs (10 hidden "audience worlds" × 10 seeds), 4 rounds, 95% CI |
| **Efficiency** | ~9.1k tokens/asset · **$0.0015/asset** at pay-as-you-go prices ($0 on the free tier) · generation p50 1.6 s / p95 2.7 s · 14 s/asset wall clock incl. judge and free-tier pacing | API usage metadata; configurable price basis |
| **Quality gate** | 100% first-pass valid · 0% needed auto-revision | Validator + judge threshold 3.5 |
| **Autonomy** | **81.6%** of actions unattended (62 automated vs 14 human decisions) | Every asset still needs one human approve/reject; bulk approve makes that one click per campaign |

![Policy simulation](benchmarks/uplift.png)

**How to read these numbers honestly.**
- Engagement comes from a **simulated audience**, because there is no live Instagram account.
  - It reacts to what is published: format, posting time, CTA type (EN and AR), and Reel hook and length.
  - Its ground truth is hidden from the optimizer.
  - See [RESEARCH.md §6](docs/RESEARCH.md).
- **Judge scores** come from an LLM. A blind native-speaker rating sheet is written to `benchmarks/arabic_rating_sheet.csv`. Once someone fills it in, judge-vs-human agreement appears in the table automatically.
- **The bandit trade-off.** It learns faster but drops pillars. For a brand account, consistency is part of the goal, so the constrained optimizer was kept.

---

## 4. Using the app

The step bar at the top (**Brand → Campaign → Generate → Review → Publish → Results → Improve**) follows the campaign you are viewing. Every step is clickable and shows ✓ when done.

| Page | What you do there |
|---|---|
| **Home** | Shows the single most useful next action |
| **Dashboard** (`/campaigns`) | KPIs across all campaigns; *what works best* (pillar, format, time, CTA, top post); *did the optimizer help?* (each optimized campaign vs its source); charts; and campaign management. Select one or more campaigns to **delete**; a confirmation page shows exactly what will be removed |
| **Brand** | Edit the brief and regenerate the brand with AI, or edit fields directly |
| **New campaign** | Objective, dates, audiences, pillar and format mix (prefilled by the optimizer when continuing a campaign) |
| **Review** | Each item shows Instagram-style AR/EN previews, the Reel storyboard, judge scores with reasons, and validator checks. Approve / edit / reject / request revision; "Approve & next" moves through the queue |
| **Publish** | Quota, the exact Graph API request plan, and publish (dry run, or live after confirmation) |
| **Results** | Highlights, a comparison against the campaign it learned from, and bar charts by pillar, format, posting hour, CTA type and post (hover for all rates; every chart has a table view) |
| **Improve** | Current vs recommended mix as charts, the instructions passed to the planner, and **one click to generate the next campaign** |
| **Benchmarks / Activity / Settings** | Run benchmarks in the background, read the audit log, and test the generator and judge connections |

Everything is also available as JSON under `/api/*` (OpenAPI at `/docs`), including `GET /api/dashboard` and `DELETE /api/campaigns/{id}`.

---

## 5. "If this were real"

**Going live (days, not weeks).**
- Set `PUBLISHING_MODE=live`, a long-lived token and `IG_USER_ID`, and host approved media on S3 or CloudFront. The Graph API adapter, quota checks and Insights ingestion are already built and wired ([GO_LIVE.md](docs/GO_LIVE.md)).
- Add a scheduler that publishes approved items at their `scheduled_at` time. Times are already planned and stored.

**Media.**
- Connect visual briefs and storyboards to the resort's photo and video library, or to an image/video model, with a human picking the asset at approval time.
- Store `media_url` per post.

**Measurement.**
- Replace the simulator with Insights (automatic for live posts).
- Run 2–4 weeks before trusting the optimizer: real n is small, so keep the floors.
- Move to a constrained Thompson sampler once there are 50+ posts.
- Track bookings via UTM links, so the objective can become revenue rather than saves.

**Quality.**
- Calibrate the judge against 50–100 native-speaker ratings, and use a 2–3 model jury for borderline items.
- Feed past top performers to the copywriter as few-shot examples (this is the point where retrieval starts to pay).

**Operations.**
- Add auth and roles (marketer, approver).
- Move to Postgres plus a job queue for multiple brands.
- Use secret storage for tokens and refresh them before the 60-day expiry.
- Add tracing per LLM call, and cost budgets and alerts.

**Governance.**
- Keep the human gate.
- Log every decision (already in the audit log).
- Get a legal review of claims, and bring in Meta's branded-content rules for partnerships.

---

## 6. Repository map

```
app/
├── brand/          Brand strategist (brief → BrandIdentity) and loader
├── planner/        slot_plan.py (deterministic mix/sequence) · planner.py (LLM ideas)
├── generator/      Copywriter & Reel director · revision.py (judge → revise loop)
├── evaluator/      validator.py (hard rules) · llm_evaluator.py (independent judge)
├── approval/       Hash-bound human approval
├── publishing/     graph_plan.py (shared gates + request plan) · mock_instagram.py (dry run) · meta_graph.py (live)
├── analytics/      simulator.py (simulated audience) · meta_insights.py (live) · engine.py · portfolio.py (dashboard)
├── optimizer/      Bounded, explainable mix/time optimizer
├── services/       marketing_service.py: jobs, retries, pacing, audit log (the app's single entry point)
├── core/           config, Gemini client (pacing, 429 handling, token accounting), hashing, orchestrator facade
├── storage/        SQLite schema + repository
├── schemas/        Pydantic contracts for every hand-off
└── web/            FastAPI routes (HTML + /api), Jinja templates, JS-free charts (charts.py, _charts.html)
prompts/            All LLM prompts, as editable markdown templated from the brand
data/brand/         brief.md (input) · instabay.json (generated, human-edited brand)
benchmarks/         run_benchmark.py · results.md/json · uplift.png · runs/ (history)
scripts/            export_deliverables.py (BRAND.md + sample week from live data)
docs/               Architecture, research, decisions, go-live, brief coverage, UX checklist
tests/              unit · integration (UI click-through) · e2e (full lifecycle)
```

---

## 7. Assumptions, trade-offs & limitations

**Assumptions.**
- Insta Bay is fictional.
- Its facts (amenities, location) come only from the brand file, and the copy is forbidden from inventing prices, awards or amenities.
- The audience splits into Egyptian domestic travellers, GCC visitors and European tourists, each with its own Arabic register.

**Trade-offs.**

| Chose | Over | Because |
|---|---|---|
| Plain-Python workflow | Agent frameworks (LangGraph / CrewAI) | Known pipeline with a mandatory human gate; easier to test and to cost |
| Mix decided in code | Asking the LLM to follow quotas | LLMs miss quotas, and the optimizer's changes must land exactly |
| Cross-model judge | Self-evaluation | Measured +0.41 self-grading inflation |
| One automatic revision | Unbounded refinement | Quality gains flatten quickly; free-tier quota matters |
| Constrained optimizer | Pure bandit | Keeps the brand's pillar mix; explainable to a marketer |
| SQLite + background thread | Queue + Postgres | Zero-ops for a single brand |

**Limitations (honest).**
- Engagement is simulated until live publishing is switched on.
- Judge scores have not yet been validated against native speakers (the rating sheet is ready).
- The free-tier judge (about 5 requests/minute) makes a 7-day campaign take about 2 minutes.
- No image or video is generated: briefs and storyboards only.
- Single user, no auth.

The full brief → implementation coverage, including the gaps found in the audit and how each was fixed, is in [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md).

---

## 8. Documentation index

| Document | Contents |
|---|---|
| [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | Every brief requirement → where it is met; audit gaps and fixes |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data flow, state, runtime |
| [docs/RESEARCH.md](docs/RESEARCH.md) | Approach & research note: sources, what was adopted and rejected, and why |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Engineering decisions and accepted trade-offs |
| [docs/GO_LIVE.md](docs/GO_LIVE.md) | Switching to the real Instagram Graph API |
| [docs/BRAND.md](docs/BRAND.md) | One-page brand identity (generated from the brand file) |
| [data/sample_outputs/](data/sample_outputs/) | One-week bilingual calendar with a full Reel concept |
| [docs/UX_CHECKLIST.md](docs/UX_CHECKLIST.md) | UX acceptance criteria and the tests that verify them |
| [CHANGELOG.md](CHANGELOG.md) | What changed and why |
