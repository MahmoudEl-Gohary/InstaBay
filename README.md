# Insta Bay — AI Instagram Marketing Engine

**An AI marketing teammate for a (fictional) beach resort in Hurghada, on Egypt's Red Sea.**

Give it a short brief. It builds a brand, writes a week of Instagram posts and Reels in Arabic and English, has a second AI score them, and waits for you to approve. Then it publishes, measures what worked, and plans a better next week.

> **The idea in one line:** code decides the structure, AI writes and judges, a person decides what goes out, and every week is measured so the next one is better.

**Brand 4.45/5** · **Arabic 4.10/5** · **+34% saves** after one round · **$0.0015 per post** · **82% runs on its own**

---

## Get it running

### What you need

| Need | Required? | Where to get it |
|---|---|---|
| Python 3.11+ and [`uv`](https://docs.astral.sh/uv/) | Yes | `pip install uv` or the uv installer |
| `GEMINI_API_KEY` | No, but recommended | Free from [Google AI Studio](https://aistudio.google.com/apikey). Without it an offline demo mode runs the whole loop, and quality scores are never faked |
| Instagram Graph API token + account ID | Only to post to real Instagram | See [Connect a real Instagram account](#connect-a-real-instagram-account) below |
| [`cloudflared`](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) | Only to post photos from your own computer | `winget install --id Cloudflare.cloudflared` (macOS: `brew install cloudflared`) |

### 1. Install

```bash
uv sync
cp .env.example .env          # Windows: copy .env.example .env
```

Open `.env` and paste your `GEMINI_API_KEY` (optional).

### 2. Start the app: pick one

| Command | What it starts | Use it when |
|---|---|---|
| `uv run uvicorn app.web.main:app --reload` | **The app only**, on your machine | Day-to-day use, demos, dry-run publishing. **No tunnel is started**, so Instagram can't reach your local files. That's fine: dry run never sends anything |
| `uv run python scripts/run_public.py` | **A Cloudflare tunnel + the app** | Live publishing of photos/videos stored on your computer. Instagram downloads media from a public HTTPS URL, so this opens a temporary `https://<random>.trycloudflare.com` address and sets `PUBLIC_BASE_URL` for you |

Either way, open **http://127.0.0.1:8000** (API docs at `/docs`).

> **Why two commands?** Instagram's API never accepts a file upload. It takes a URL and downloads the file itself. `uvicorn` only listens on your machine, so the Graph API can't see it. `run_public.py` puts a public tunnel in front of the app, but through that tunnel **only `/media-files/*` is reachable**. The console has no login, so everything else returns 404 from outside. Add `--reload` while developing, or `--url https://your-own-tunnel` to use ngrok or a named tunnel instead. You don't need the tunnel at all if you add media by public URL (S3, Cloudinary…).

### Other commands

| I want to… | Run |
|---|---|
| Run the tests | `uv run pytest` |
| Benchmark, offline (seconds, free) | `uv run python benchmarks/run_benchmark.py --mode offline` |
| Benchmark, real Gemini (~4 min) | `uv run python benchmarks/run_benchmark.py --mode live` |
| Export the brand page + sample week | `uv run python scripts/export_deliverables.py --generate` |

### Connect a real Instagram account

Skip this for demos: by default `PUBLISHING_MODE=dry_run` records the exact API calls without sending them. To post for real, the app uses the **Instagram API with Facebook Login** (`graph.facebook.com`).

1. **Make the Instagram account a Professional account.** In the Instagram app: *Settings → Account type and tools → Switch to professional account → Business*.
2. **Link it to a Facebook Page.** Create a Page if you don't have one, then link it in *Meta Business Suite → Settings → Instagram accounts* (or the Page's *Linked accounts*).
3. **Create a Meta app.** Go to [developers.facebook.com/apps](https://developers.facebook.com/apps) → *Create app* → type **Business**. Add the **Instagram** product and choose *API setup with Facebook login*. While the app is in Development mode, your own account works without App Review.
4. **Get a token.** Open the [Graph API Explorer](https://developers.facebook.com/tools/explorer/), pick your app, click *Generate Access Token* and grant:
   `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`, `pages_show_list`, `pages_read_engagement`, `business_management`.
5. **Make it last 60 days.** The Explorer token expires in about an hour. Exchange it (App ID and App Secret are under *App settings → Basic*):
   ```
   GET https://graph.facebook.com/v21.0/oauth/access_token?grant_type=fb_exchange_token&client_id=APP_ID&client_secret=APP_SECRET&fb_exchange_token=SHORT_TOKEN
   ```
   Check it in the [Access Token Debugger](https://developers.facebook.com/tools/debug/accesstoken/).
6. **Find your Instagram account ID.** In the Explorer, run `me/accounts` to get your Page ID, then `PAGE_ID?fields=instagram_business_account`. The `id` it returns is your `IG_USER_ID` (a long number, not your @username).
7. **Put it in `.env` and restart:**
   ```env
   PUBLISHING_MODE=live
   META_ACCESS_TOKEN=<long-lived token>
   IG_USER_ID=<instagram_business_account id>
   ```
   The top bar now shows **Publishing: LIVE**, and every publish asks for confirmation. Add photos and videos under **Media** (by URL, or via the tunnel above), pick them per post on the Publish tab, then publish. Use **Settings → Test public URL** to check that Instagram can fetch your files.

Limits to know: 50 API posts per 24 h, JPEG images only, Reels need MP4/MOV, and the token must be refreshed before day 60. More detail: [docs/GO_LIVE.md](docs/GO_LIVE.md).

<details>
<summary><b>All settings (.env)</b></summary>

| Setting | Default | What it does |
|---|---|---|
| `GEMINI_API_KEY` | empty | Leave empty for offline demo mode |
| `GEMINI_MODEL` / `JUDGE_MODEL` | `gemini-3.5-flash-lite` / `gemini-3.5-flash` | The writer and the judge (different models on purpose) |
| `GEMINI_RPM` / `JUDGE_RPM` | `15` / `5` | Free-tier speed limits per model |
| `LLM_PRICE_INPUT_PER_M_USD` / `..._OUTPUT_...` | `0.10` / `0.40` | Prices used for cost reports |
| `EVAL_PASS_THRESHOLD` / `MAX_REVISIONS` | `3.5` / `1` | Quality bar and number of automatic rewrites |
| `PUBLISHING_MODE` | `dry_run` | `live` + `META_ACCESS_TOKEN` + `IG_USER_ID` posts to real Instagram |
| `PUBLIC_BASE_URL` | empty | Public address so Instagram can fetch local media (set by `run_public.py`) |
| `MEDIA_DIR` | `data/media` | Media folder; **Scan folder** adds every JPEG/MP4/MOV in it |
| `ALLOW_REMOTE_UI` | `false` | Through a tunnel only media is reachable; `true` exposes the console (no login!) |
| `IG_DAILY_PUBLISH_LIMIT` | `50` | Posts per 24 h in dry run (live mode reads the real quota) |
| `DATABASE_PATH` | `data/instabay.db` | SQLite file |

</details>

---

## How it works

One loop, run every week. **Blue** steps use AI, **orange** is you, **grey** is plain code.

```mermaid
flowchart LR
    Brief([Brief]) --> Brand[Brand strategist]
    Brand --> Slots[Slot planner]
    Slots --> Ideas[Campaign planner]
    Ideas --> Write[Copywriter &<br/>Reel director]
    Write --> Check[Validator]
    Check --> Judge[Independent judge]
    Judge -. "score below 3.5:<br/>one rewrite" .-> Write
    Judge --> You{{You approve}}
    You --> Publish[Publisher]
    Publish --> Measure[Measurement]
    Measure --> Learn[Optimizer]
    Learn -- "next week's mix<br/>and posting times" --> Slots

    Gemini[(Google Gemini)]
    IG[(Instagram<br/>Graph API)]
    Brand & Ideas & Write & Judge -.- Gemini
    Publish -- "approved posts only" --> IG
    IG -- "likes, reach, saves" --> Measure

    classDef ai fill:#E3F2FD,stroke:#1E88E5,color:#0D2A3A
    classDef human fill:#FFF0E8,stroke:#F4511E,color:#0D2A3A
    classDef code fill:#F5F5F5,stroke:#9E9E9E,color:#0D2A3A
    classDef ext fill:#FFFFFF,stroke:#0D2A3A,color:#0D2A3A
    class Brand,Ideas,Write,Judge ai
    class You human
    class Brief,Slots,Check,Publish,Measure,Learn code
    class Gemini,IG ext
```

**Four rules make it work:**

1. **Code decides the plan, AI writes the words.** Which topic, format and time each day gets is calculated, so the optimizer's changes land exactly. AI writes ideas, captions, Reel scripts and reviews.
2. **The writer never grades itself.** A different model scores every post. Letting the writer grade its own work inflated scores by **+0.41**.
3. **Nothing posts without you.** Your approval is locked to a fingerprint (SHA-256) of the post. Edit one word and it needs approving again.
4. **Every week is measured.** Results shift next week's mix towards what worked, but never drop a brand topic entirely.

<details>
<summary><b>What each step does</b></summary>

| Step | Type | What it does |
|---|---|---|
| Brand strategist | AI | Turns the brief into a brand: voice, 4 content pillars, audiences, hashtags, posting rhythm. You can edit it |
| Slot planner | Code | Gives each day a pillar, format and time, exactly matching the target mix |
| Campaign planner | AI | Writes the idea and call to action for each day |
| Copywriter & Reel director | AI | Arabic + English captions, hashtags, visual brief; Reels get a hook and a scene-by-scene script |
| Validator | Code | Hard rules: Instagram limits (2,200 characters, 30 hashtags), banned claims in both languages, Reel timings add up |
| Independent judge | AI (other model) | Scores 7 things from 1 to 5: brand fit, Arabic fluency, Arabic naturalness, English, audience fit, creativity, call to action |
| Rewrite | AI | One automatic fix using the judge's notes. Anything still weak is flagged to you |
| You | Person | Approve, reject, edit or ask for a rewrite |
| Publisher | Code | Instagram's container → status → publish flow. Dry run records the exact calls instead of sending them |
| Measurement + optimizer | Code | Reach, likes, comments, saves, shares, watch-through → a better mix for next week |

</details>

<details>
<summary><b>Safety: what can never happen</b></summary>

- **A post going out without approval.** Both publishers re-check the approval and fingerprint themselves, not just the UI.
- **Approving a post that breaks a hard rule.** Blocked in the UI, bulk approve and the API (409).
- **Posting without the right media.** Feed = 1 image, Reel = 1 video, Carousel = 2–10 images.
- **Going live by accident.** Live mode needs explicit settings and a confirmation page. Deleting a campaign never touches Instagram.

</details>

### One week being generated

This is what happens after you click **Generate**.

```mermaid
sequenceDiagram
    autonumber
    actor U as You
    participant S as App
    participant P as Planner
    participant W as Writer (AI)
    participant V as Validator
    participant J as Judge (other AI)
    participant DB as Database
    U->>S: Create campaign (goal, mix, audiences)
    S->>P: Plan the days exactly to the mix, then write ideas
    S-->>U: Progress page (runs in the background)
    loop each day
        S->>W: Write Arabic + English post (+ Reel script)
        W-->>S: Draft
        S->>V: Check the hard rules
        S->>J: Score it, 1–5, with reasons
        alt score too low or rule broken
            S->>W: Rewrite once, with the feedback
            S->>V: Check again
            S->>J: Score again
        end
        S->>DB: Save post, scores, tokens, cost
    end
    S-->>U: "7 posts ready to review"
```

### What it stores

Everything lives in one SQLite file. Each optimized campaign points back to the one it learned from.

```mermaid
erDiagram
    campaigns ||--o{ content_items : contains
    campaigns ||--o{ jobs : "generated by"
    jobs ||--o{ job_items : "one per day"
    content_items ||--o{ evaluations : "scored by judge"
    content_items ||--o{ approval_events : "your decisions"
    content_items ||--o{ publishing_events : "publish attempts"
    content_items ||--o{ engagement_metrics : measured
    content_items ||--o{ content_media : uses
    media_assets ||--o{ content_media : "chosen for"
    campaigns ||--o{ optimization_recommendations : "learned from"
    campaigns |o--o{ campaigns : "optimized from"
```

Plus `audit_log`, a record of every automatic step and human decision.

---

## Using the app

Inside a campaign, follow the tabs left to right: **Overview → Generate → Review → Publish → Results → Improve**. Each tab shows ✓ when done, or a count when it needs you (*Review 7*).

- **Review**: an Instagram-style preview with an **العربية / English** switch, the judge's scores and reasons, and **Approve & next**.
- **Publish**: each post shows a checklist (approved, media chosen, sent) and the exact Instagram API calls.
- **Results → Improve**: what worked, the recommended new mix, and one click to generate next week.

The top bar always shows whether AI is **live or demo** and publishing is **dry run or LIVE**. Everything is also available as JSON under `/api/*`.

---

## Results

A real Gemini run: 14 posts, one normal week, then one week improved from its results.

| Metric | Result | How it's measured |
|---|---|---|
| **Brand consistency** | **4.45 / 5** (± 0.18) | Scored by a separate judge model against a fixed rubric |
| **Arabic quality** | **4.10 / 5** (± 0.47) | Average of fluency (4.11) and naturalness (4.09); naturalness marks down Arabic that sounds translated |
| Self-grading bias | +0.41 | The same posts scored by the writer model instead. That's why the judge is separate |
| **Improvement, real loop** | Saves **2.12% → 2.85% (+34%)**; engagement 7.27% → 8.22% (+13%) | Two generated weeks, simulated audience, 7 posts each (a direction, not proof) |
| **Improvement, 100 simulations** | **Ours +21.6%** (keeps 3.8 of 4 topics) · no optimizer +0.9% · bandit +27.7% (keeps 2.9 of 4) · perfect knowledge +71.9% | 10 hidden audiences × 10 seeds, 4 weeks each, 95% confidence |
| **Cost and speed** | **$0.0015 per post** (~9.1k tokens; free on the free tier) · 1.6 s per AI call · 14 s per post overall | Token counts from the API; the 14 s is mostly free-tier waiting |
| **Autonomy** | **81.6%** of actions run on their own (62 vs 14) | Counted from the run. The only human step is approve/reject |

![Bar chart of save-rate uplift after 4 weeks: fixed mix +0.9%, our optimizer +21.6%, Thompson bandit +27.7%, oracle +71.9%](benchmarks/uplift.png)

**How to read the chart:** each bar is one way of planning the next week, run for 4 simulated weeks in 100 different worlds. Height is how much the save rate grew from week 1 to week 4. The label shows how many of the 4 brand topics were still posted in week 4. *Fixed mix* never learns. *Oracle* already knows the answer, so it's the ceiling. The *bandit* gains a bit more than ours but drops about one topic. Ours keeps the brand almost whole.

**Read these honestly:**
- **Engagement is simulated**, since there's no real Instagram account yet. The simulated audience reacts to format, time, call to action and Reel length, and the optimizer can't see how it works. [Details](docs/RESEARCH.md)
- **Scores come from an AI judge.** A blind rating sheet for native Arabic speakers is ready (`benchmarks/arabic_rating_sheet.csv`). Fill it in and the human-vs-judge agreement shows up here automatically.
- **Why not the bandit, which scored higher?** It drops brand topics. For a brand account, staying consistent is part of the goal.

Full table: [benchmarks/results.md](benchmarks/results.md).

---

## Choices and limits

| I chose | Over | Because |
|---|---|---|
| A plain Python workflow | LangGraph / CrewAI | The steps are known and a human must approve; easier to test and predict cost |
| Code deciding the mix | Asking the AI to follow quotas | AI often misses quotas, and the optimizer's changes must land exactly |
| A separate judge model | Self-grading | Self-grading inflated scores by 0.41 |
| One automatic rewrite | Rewriting until it's good | Gains flatten fast and each try costs quota |
| A cautious optimizer | A pure bandit | Keeps every brand topic and is easy to explain |
| SQLite | Postgres + a queue | Nothing to run or manage for one brand |

**Limits today:**
- Engagement is simulated until live publishing is on.
- The judge hasn't been checked against native speakers yet.
- No images or videos are generated: the AI writes visual briefs and a person picks real media.
- Single user, no login.

**Assumptions:** Insta Bay is fictional. Its facts come only from the brand file, so the AI can't invent prices, awards or amenities. Audiences are Egyptian, GCC and European travellers, each with its own Arabic style.

---

## If this were real

1. **Go live (days, not weeks).** Add a token and account ID, add media by URL or through the tunnel, and schedule approved posts at their planned times. The Instagram code, quota checks and Insights are already built ([guide](docs/GO_LIVE.md)).
2. **Measure for real.** Use Instagram Insights instead of the simulator, run 2–4 weeks before trusting the optimizer, and track bookings with UTM links so the goal becomes revenue.
3. **Check the judge.** Get 50–100 ratings from native speakers, and use 2–3 judge models on borderline posts.
4. **Make it multi-client.** Login and roles, Postgres and a job queue, secure token storage with refresh before the 60-day expiry, and cost alerts.
5. **Keep the human gate.** Plus a legal review of claims.

---

<details>
<summary><b>Where things are in the code</b></summary>

```
app/
├── brand/          Brief → brand
├── planner/        slot_plan.py (the mix, in code) · planner.py (AI ideas)
├── generator/      Copywriter & Reel director · revision.py (one rewrite)
├── evaluator/      validator.py (hard rules) · llm_evaluator.py (judge)
├── approval/       Fingerprint-locked approval
├── publishing/     graph_plan.py (shared checks) · mock_instagram.py (dry run) · meta_graph.py (live)
├── analytics/      simulator.py (simulated audience) · meta_insights.py (live)
├── optimizer/      Next week's mix and times
├── services/       marketing_service.py: jobs, retries, speed limits, audit log
├── core/           Settings, Gemini client, hashing
├── storage/        SQLite
├── schemas/        Typed data passed between steps
└── web/            Pages, API, styles
prompts/            Every AI prompt, as editable markdown
benchmarks/         run_benchmark.py and results
docs/               The deeper documents below
tests/              Unit, integration and end-to-end
```

</details>

**Read more:** [Architecture](docs/ARCHITECTURE.md) · [Decisions](docs/DECISIONS.md) · [Research](docs/RESEARCH.md) · [Going live](docs/GO_LIVE.md) · [Brand page](docs/BRAND.md) · [Sample week](data/sample_outputs/) · [Brief coverage](docs/REQUIREMENTS.md) · [Changelog](CHANGELOG.md)
