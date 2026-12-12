# Insta Bay — AI Instagram Marketing Engine

An end-to-end, **human-supervised** system that runs Instagram marketing for **Insta Bay**, a fictional relaxed-luxury beach resort and spa in Hurghada on Egypt's Red Sea. You give it a short brief. It builds the brand, plans and writes a bilingual (Arabic + English) week of posts and Reels, has an independent AI judge score them, waits for you to approve, publishes through the Instagram Graph API (dry run by default), measures engagement, and uses the results to plan a better next campaign.

> **In one sentence:** *code decides structure, LLMs do language and judgment, a human decides what goes out — and every round is measured so the next one is better.*

| | |
|---|---|
| **Stack** | Python 3.11+ · FastAPI · Jinja2 + HTMX (works without JavaScript) · SQLite · Pydantic v2 · Google Gemini (`google-genai`) |
| **LLMs** | Generator `gemini-3.5-flash-lite` · independent judge `gemini-3.5-flash` (free tier) |
| **UI** | Server-rendered console with a plain-CSS design system (no build step, no CDN, works offline) |
| **Runs offline?** | Yes. With no API key, a template "demo" mode exercises the whole loop at $0 and never fakes quality scores |
| **Tests** | `uv run pytest`: unit, integration (full UI click-through) and end-to-end |

---

## Contents
1. [Quick start](#1-quick-start)
2. [High-level overview](#2-high-level-overview)
3. [How it works](#3-how-it-works)
4. [Using the app (user journey)](#4-using-the-app)
5. [Benchmark results](#5-benchmark-results)
6. [Diagrams for presenting](#6-diagrams-for-presenting)
7. ["If this were real"](#7-if-this-were-real)
8. [Repository map](#8-repository-map)
9. [Assumptions, trade-offs & limitations](#9-assumptions-trade-offs--limitations)
10. [Documentation index](#10-documentation-index)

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
| Run with a public tunnel (local media for live publishing) | `uv run python scripts/run_public.py` — needs [`cloudflared`](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/); see [GO_LIVE.md §3](docs/GO_LIVE.md) |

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
| `PUBLIC_BASE_URL` | — | Public HTTPS address of this app, so Meta can fetch *local* media in live mode. `scripts/run_public.py` sets it from a tunnel |
| `MEDIA_DIR` | `data/media` | Local media folder: uploads land here, and **Scan folder** adds every JPEG/MP4/MOV you drop in (sub-folders become tags) |
| `ALLOW_REMOTE_UI` | `false` | Through a tunnel/proxy only `/media-files/*` is reachable; `true` exposes the whole console (it has no login) |
| `META_IMAGE_URL` / `META_VIDEO_URL` | — | Legacy: imported once into the media library. Media is now chosen per post |
| `IG_DAILY_PUBLISH_LIMIT` | `50` | Rolling 24 h cap enforced in dry run (live mode reads the real quota) |
| `DATABASE_PATH` | `data/instabay.db` | SQLite file. Real environment variables override `.env` |

</details>

---

## 2. High-level overview

### What problem it solves
A small hotel marketing team needs a steady stream of on-brand, **natively bilingual** Instagram content, and needs to know what actually works. Doing it by hand is slow; letting an LLM post on its own is risky. Insta Bay sits in between: AI does the volume work, a human keeps control of every published word, and measurement closes the loop.

### The system at a glance

```mermaid
flowchart LR
    subgraph People
        M([Marketer / approver])
    end
    subgraph App["Insta Bay engine (FastAPI · single process)"]
        UI[Web console<br/>Jinja2 + HTMX]
        API[JSON API<br/>/api/*]
        SVC[MarketingService<br/>jobs · gates · audit]
        AG[AI roles<br/>strategist · planner · writer · judge]
        CODE[Deterministic code<br/>slot planner · validator · optimizer]
        DB[(SQLite)]
        FS[(Media files)]
    end
    subgraph External
        G[Google Gemini<br/>generator + judge]
        IG[Instagram Graph API<br/>publish + Insights]
    end
    M --> UI
    UI --> SVC
    API --> SVC
    SVC --> AG
    SVC --> CODE
    SVC --> DB
    SVC --> FS
    AG --> G
    SVC -- "only approved, hash-checked posts" --> IG
    IG -- engagement --> SVC
```

### Four ideas that make it work

| Idea | What it means in practice |
|---|---|
| **Code decides structure, LLMs do language** | Which pillar, format and time each day gets is computed, so the optimizer's changes land exactly. LLMs write ideas, Arabic and English copy, Reel storyboards, and critiques |
| **The generator never grades itself** | A different model judges every post on a 1–5 rubric. Measured self-grading bias: **+0.41** |
| **Nothing publishes without a human** | Approval is bound to a SHA-256 of the content; any edit voids it. Both publishers re-check this themselves |
| **Every round is measured** | Results feed a bounded optimizer that rebalances the next campaign without abandoning any brand pillar |

### Headline numbers (live run, 14 posts)
**Brand consistency 4.45/5** · **Arabic quality 4.10/5** · save rate **+34%** after one optimization round · **$0.0015/post** · **81.6%** of actions unattended. Details in [§5](#5-benchmark-results).

---

## 3. How it works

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
| 9 | **Publisher** | code | Instagram Graph API container → status → publish flow, with quota, caption and media checks; the dry run records the exact calls |
| 10 | **Measurement + optimizer** | code | Measures reach, likes, comments, saves, shares and watch-through; finds what works; rebalances the next campaign within on-brand limits |

### Safety guarantees
- **Nothing publishes without approval.** Both publishers re-check the approval and the content hash themselves, not only the UI.
- **Content that fails a blocking check cannot be approved**, whether from the UI, bulk approve or the API (which returns 409).
- **Every post needs valid media** (Feed 1 image · Reel 1 video · Carousel 2–10 images) before it can be sent.
- **Live publishing needs explicit configuration and a confirmation page.** Deleting a campaign never touches Instagram.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · design rationale: [docs/DECISIONS.md](docs/DECISIONS.md) · research basis: [docs/RESEARCH.md](docs/RESEARCH.md).

---

## 4. Using the app

### Layout
- **Left sidebar**: the workspace: *Overview*, *Campaigns*, *Brand*, *Media library*, and *Benchmarks / Activity log / Settings*. Outside a campaign it also shows where the latest campaign is in the loop.
- **Top bar**: breadcrumbs plus two always-visible environment pills: **LLM** (live model or offline demo) and **Publishing** (dry run, or a red *LIVE* pill).
- **Campaign header**: inside a campaign, a stepper tab bar, **Overview → Generate → Review → Publish → Results → Improve**. Each tab shows ✓ when done and a count when something needs you (for example *Review 7*).
- **Sticky action bar**: on pages where you decide something (review, publish, choose media, improve), the main action stays at the bottom of the screen.
- **Progressive disclosure**: the essentials are visible; technical detail (hashes, tokens, Graph API calls, raw JSON, breakdown tables) sits in collapsible sections.

### The user journey

```mermaid
journey
    title A marketer's week with Insta Bay
    section Set up (once)
      Check the brand book: 4: Marketer
      Add photos and videos to the media library: 3: Marketer
    section Plan and generate
      Set the goal and the mix: 5: Marketer
      AI writes, the judge scores, weak posts are revised: 5: AI
    section Decide
      Review each post (preview, checks, score): 4: Marketer
      Approve, or fix and re-approve: 5: Marketer
    section Ship and learn
      Choose media and publish: 4: Marketer
      Load results: 4: Marketer
      One click to generate the improved next week: 5: Marketer
```

### Screen map

```mermaid
flowchart TD
    H[Overview<br/>next action · KPIs · activity] --> N[New campaign<br/>goal · mix · audiences]
    H --> CL[Campaigns<br/>list · what works best · charts]
    CL --> O
    N --> J[Generation progress<br/>live, every 2 s]
    J --> R[Review queue<br/>filters · bulk approve]
    O[Campaign overview<br/>calendar of day cards] --> R
    R --> I[Review a post<br/>IG preview AR/EN · verdict · fix actions]
    I -- approve & next --> I
    I --> P[Publish<br/>readiness per post]
    P --> CM[Choose media<br/>from the library]
    CM --> P
    P --> RS[Results<br/>KPIs · highlights · charts]
    RS --> IM[Improve<br/>now vs recommended mix]
    IM -- generate next campaign --> J
    ML[Media library] -.-> CM
    B[Brand] -.-> N
```

| Page | What you do there |
|---|---|
| **Overview** | One prominent *next action*, the loop at a glance, KPIs, recent campaigns and activity |
| **Campaigns** | All campaigns with stage and progress; *what works best* (pillar, format, time, CTA, top post); *did the optimizer help?*; charts; bulk delete with a confirmation page |
| **Brand** | Positioning, personality, pillars, audiences and guardrails at a glance; edit fields or regenerate from the brief |
| **New campaign** | Objective, dates and mode up front; audiences and pillar/format mix one click away (prefilled by the optimizer when continuing a campaign) |
| **Campaign overview** | Next step, KPIs, and the calendar as day cards (format, pillar, status, score) |
| **Review a post** | One Instagram-style preview with an **العربية / English** toggle; verdict strip (checks · judge score · approval); judge score bars with reasons; Reel storyboard as a timeline; request revision, edit, regenerate or reject; **Approve & next** |
| **Publish** | Each post as a readiness checklist (approved ✓ · media ✓ · sent); choose media; the exact Graph API request plan; publish one or all |
| **Media library** | **Scan folder** to add everything in `MEDIA_DIR` at once, or add by public URL / upload; filter by kind; see which posts use each asset |
| **Results** | Load live Insights or synthetic metrics; KPIs, highlights, comparison with the parent campaign, charts (each with a table view) |
| **Improve** | What was learned, current vs recommended mix, the instructions passed to the planner, and **one click to generate the next campaign** |
| **Benchmarks / Activity / Settings** | Quality, uplift and cost scorecard; the audit trail; configuration status and an LLM connection test |

Everything is also available as JSON under `/api/*` (OpenAPI at `/docs`), including `GET /api/dashboard` and `DELETE /api/campaigns/{id}`.

---

## 5. Benchmark results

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

## 6. Diagrams for presenting

### Inside one generation job (per day of the campaign)

```mermaid
sequenceDiagram
    autonumber
    participant U as Marketer
    participant S as MarketingService
    participant P as Planner (code + LLM)
    participant W as Writer (LLM)
    participant V as Validator (code)
    participant J as Judge (other LLM)
    participant DB as SQLite
    U->>S: Create campaign (goal, mix, audiences)
    S->>P: Allocate slots exactly to the mix, then write ideas
    S-->>U: 303 → progress page (job runs in background)
    loop each day
        S->>W: Write AR + EN caption, hashtags, CTA (+ storyboard)
        W-->>S: Draft
        S->>V: Hard rules (limits, banned claims, timings)
        S->>J: Score 7 dimensions, 1–5, with reasons
        alt below threshold or invalid
            S->>W: One revision with the feedback
            S->>V: Re-check
            S->>J: Re-score
        end
        S->>DB: Save item, scores, tokens, cost
    end
    S-->>U: "Review 7 items →"
```

### The publish gate

```mermaid
flowchart TD
    A[Publish requested] --> B{Approved?}
    B -- no --> X1[Blocked: not approved]
    B -- yes --> C{Approval hash ==<br/>current content hash?}
    C -- no --> X2[Blocked: content changed after approval]
    C -- yes --> D{Media valid for format?<br/>Feed 1 img · Reel 1 video · Carousel 2–10}
    D -- no --> X3[Blocked: choose media]
    D -- yes --> E{Caption limits &amp;<br/>24 h quota OK?}
    E -- no --> X4[Blocked: limits / quota]
    E -- yes --> F{PUBLISHING_MODE}
    F -- dry_run --> G[Record exact Graph API calls<br/>mark Published · dry run]
    F -- live --> H[Confirmation page] --> I[Graph API: container → status → publish]
```

### Data model (SQLite)

```mermaid
erDiagram
    campaigns ||--o{ content_items : contains
    campaigns ||--o{ jobs : "generated by"
    jobs ||--o{ job_items : "one per day"
    content_items ||--o{ evaluations : "scored by judge"
    content_items ||--o{ approval_events : "human decisions"
    content_items ||--o{ publishing_events : "publish attempts"
    content_items ||--o{ engagement_metrics : measured
    content_items ||--o{ content_media : uses
    media_assets ||--o{ content_media : "chosen for"
    campaigns ||--o{ optimization_recommendations : "learned from"
    campaigns |o--o{ campaigns : "optimized from"
```

Plus `audit_log` (every automated step and human decision) and `settings_kv`.

### Content state machine

```mermaid
stateDiagram-v2
    [*] --> Generating
    Generating --> ValidationFailed: blocking check fails
    Generating --> ReadyForReview: checks pass
    ValidationFailed --> ReadyForReview: edit / regenerate
    ReadyForReview --> Approved: approve (hash recorded)
    ReadyForReview --> Rejected: reject (reason required)
    ReadyForReview --> ReadyForReview: request revision
    Approved --> ReadyForReview: edited → approval voided
    Rejected --> Approved: re-approve
    Approved --> Published: publish gate passes
    Published --> Measured: metrics loaded
    Measured --> [*]
```

---

## 7. "If this were real"

**Going live (days, not weeks).**
- Set `PUBLISHING_MODE=live`, a long-lived token and `IG_USER_ID`. For local media, run `scripts/run_public.py` (tunnel → `PUBLIC_BASE_URL`), or add media by public URL. The Graph API adapter, quota checks and Insights ingestion are already built and wired ([GO_LIVE.md](docs/GO_LIVE.md)).
- Add a scheduler that publishes approved items at their `scheduled_at` time. Times are already planned and stored.

**Media.**
- Per-post media selection already exists (Media library → Choose media). Next: sync the library from the resort's DAM or an S3 bucket, and suggest the best-matching asset for each visual brief automatically.
- Optionally generate stand-in visuals with an image/video model, still picked by a human.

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

## 8. Repository map

```
app/
├── brand/          Brand strategist (brief → BrandIdentity) and loader
├── planner/        slot_plan.py (deterministic mix/sequence) · planner.py (LLM ideas)
├── generator/      Copywriter & Reel director · revision.py (judge → revise loop)
├── evaluator/      validator.py (hard rules) · llm_evaluator.py (independent judge)
├── approval/       Hash-bound human approval
├── publishing/     graph_plan.py (shared gates + request plan) · mock_instagram.py (dry run) · meta_graph.py (live)
├── analytics/      simulator.py (simulated audience) · meta_insights.py (live) · engine.py · portfolio.py (dashboard)
├── media/          Media library: format rules (Feed 1 image · Reel 1 video · Carousel 2–10), public URLs; folder scan lives in the service
├── optimizer/      Bounded, explainable mix/time optimizer
├── services/       marketing_service.py: jobs, retries, pacing, audit log (the app's single entry point)
├── core/           config, Gemini client (pacing, 429 handling, token accounting), hashing, orchestrator facade
├── storage/        SQLite schema + repository
├── schemas/        Pydantic contracts for every hand-off
└── web/            FastAPI routes (HTML + /api), Jinja templates, design system (static/style.css), JS-free charts
prompts/            All LLM prompts, as editable markdown templated from the brand
data/brand/         brief.md (input) · instabay.json (generated, human-edited brand)
benchmarks/         run_benchmark.py · results.md/json · uplift.png · runs/ (history)
scripts/            export_deliverables.py (BRAND.md + sample week) · run_public.py (Cloudflare tunnel + app)
docs/               Architecture, research, decisions, go-live, brief coverage, UX checklist
tests/              unit · integration (UI click-through) · e2e (full lifecycle)
```

---

## 9. Assumptions, trade-offs & limitations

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
- No image or video is generated: the AI writes visual briefs and storyboards, and a person picks real media from the library.
- Single user, no auth.

The full brief → implementation coverage, including the gaps found in the audit and how each was fixed, is in [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md).

---

## 10. Documentation index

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
