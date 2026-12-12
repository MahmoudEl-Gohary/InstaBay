# Changelog

## 2026-12-12 — Media folder scan & public tunnel

- **Scan folder** (Media library, `POST /api/media/scan`): registers every JPEG / MP4 / MOV under `MEDIA_DIR` in place. Sub-folder names become tags, hidden and non-media files are skipped, empty or over-limit files are reported, and library files missing from disk are flagged. Re-scanning is idempotent.
- Scanned files are marked *imported*: removing one from the library **never deletes the file**, and later scans skip it (tick *Include previously removed* to bring it back). Uploads keep their old behaviour.
- Local media URLs are percent-encoded, so names with spaces work in previews and in the URL Meta fetches.
- `scripts/run_public.py`: starts a Cloudflare quick tunnel and the app with `PUBLIC_BASE_URL` set to the tunnel address (`--url` to bring your own tunnel, `--reload` for development).
- **Remote-access guard**: requests that arrive through a tunnel or proxy can only `GET /media-files/*`; the console, API and docs return a bare 404 (the console has no login). `ALLOW_REMOTE_UI=true` lifts it.
- Settings: remote-access status and **Test public URL**, which fetches a library file through the tunnel exactly as Instagram will.

## 2026-12-12 — UI/UX redesign

Reviewed the whole user journey (brand → plan → generate → review → publish → results → improve) and rebuilt the console around one obvious next action per screen, with detail tucked behind progressive disclosure.

### Layout & navigation
- New app shell: **left sidebar** (Overview, Campaigns, Brand, Media library · Benchmarks, Activity log, Settings) with a primary *New campaign* button, and a pure-HTML mobile menu.
- **Top bar** with breadcrumbs and always-visible environment pills (LLM live/offline, publishing dry run / LIVE). Replaces the four stacked header rows.
- **Campaign header** with stepper tabs (Overview → Generate → Review → Publish → Results → Improve), ✓ when done and a count when something needs you (e.g. *Review 7*). Outside a campaign, the sidebar shows where the latest campaign is in the loop.

### Pages
- **Overview**: hero *next action* + the loop at a glance, KPIs, recent campaign cards with progress meters, status strip, activity timeline.
- **Campaigns**: a compact management table (stage, progress meter, judge avg, save rate) first; *what works best*, optimizer lineage and the two key charts below; other breakdowns collapsed.
- **Campaign overview**: the calendar as day cards (format icon, pillar, status, score) instead of a table.
- **Review a post**: one Instagram-style preview with an **العربية / English** toggle (CSS only, no JS), verdict strip (checks · judge score · approval), judge score bars with reasons on demand, Reel storyboard as a timeline of scene cards, and all fix actions grouped under *Fix or change*.
- **Publish**: each post is a readiness checklist (approved ✓ hash · media ✓ · sent) with thumbnail and the actions it needs; Graph API plans stay one click away.
- **Brand**: brand book at a glance (positioning, personality, pillar cards, audiences, guardrails); edit, regenerate and raw JSON are collapsed.
- **Media library**, **Choose media**, **Results**, **Improve**, **Benchmarks** (now a readable scorecard instead of a raw key dump), **Settings**, **Activity**, confirmation and error pages restyled to match.

### Design system
- `app/web/static/style.css` rewritten as a token-based design system (navy + one interactive accent, semantic status colours always paired with labels/icons). Plain CSS: no build step, no CDN, works offline and without JavaScript. Still no transitions or animations.
- Inline SVG icon set (`templates/_icons.html`), format icons for Reel / Carousel / Feed post.
- Single-series chart bars stay on the validated categorical slot (`#257de0`); the new UI accent is kept out of the charts.

### Docs
- README restructured for presenting: high-level overview, system-context diagram, user-journey and screen-map diagrams, generation sequence, publish gate, data model and content state machine.

## 2026-12-12 — Media pool & results source

### Per-post media (replaces fixed `META_IMAGE_URL` / `META_VIDEO_URL`)
- New **Media pool** (`/media`, nav "Media"): add images/videos by public URL, or upload JPEG/MP4/MOV files (served at `/media-files/`, publicly reachable through `PUBLIC_BASE_URL`).
- Publish page: a **Media** column, plus a **Choose media** page per post that shows the visual brief next to the matching pool assets. Carousel slide order is set with the order fields.
- Format rules shared by the dry-run and live adapters (`app/media/pool.py`): Feed = 1 image, Reel = 1 video, Carousel = 2–10 images. Publishing is blocked without a valid selection, and live mode also blocks uploads Meta can't reach. Selection locks after publish.
- The request plan, the live-publish confirmation page and the review preview all show the chosen media.
- Graph API failures show Meta's own error message (token still redacted).
- The legacy env URLs are imported into the pool once. API: `GET/POST /api/media` and `GET/PUT /api/content/{id}/media`.

### Results source
- Results page: **Pull live Instagram Insights** or **Generate synthetic metrics** (API `?source=live|synthetic|auto`). A post keeps one source at a time, so switching replaces its numbers. Insights failures and skipped dry-run posts are reported. Live metrics get their posting hour from `scheduled_at`.

## 2026-12-12 — Brief audit: live LLM, closed loop, navigation

Audited against `InstaBay_AI_Challenge_Brief.docx`. Full traceability: [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md).

### LLM layer
- Generator `gemini-3.5-flash-lite` plus an **independent judge** `gemini-3.5-flash`. `JUDGE_MODEL` was previously displayed but never used. Judge failures fall back to the generator, and the model that actually judged is recorded on each evaluation.
- Per-model request pacing shared across threads (`GEMINI_RPM`, `JUDGE_RPM`). HTTP 429 honours the server's `retryDelay`, and malformed JSON is retried.
- Input/output tokens recorded per item; cost computed from `LLM_PRICE_*_PER_M_USD` instead of a flat constant.
- Judge rubric rewritten: 7 anchored dimensions, including the new `arabic_naturalness` and AR/EN parity, plus `critical_issue`, with problems and suggestions shown to the reviewer.
- All prompts are templated from the brand (no hard-coded brand name or location). The revision prompt now carries the brand guardrails.

### Planning & optimization loop
- New deterministic **slot planner** (`app/planner/slot_plan.py`): the pillar mix, format mix, audiences and posting times are honoured exactly, and the LLM only writes the idea and CTA. The form's mix fields were previously validated and then discarded.
- Optimizer outputs a structured pillar mix, format mix and best posting time per format: bounded `(score/mean)^3` reweighting with floors.
- One-click **Generate next campaign** from Improve. Campaigns record `source_campaign_id` and the mixes they used.

### Publishing & measurement
- `MetaGraphPublisher` is now actually selected when `PUBLISHING_MODE=live` and credentials are set.
- Dry run records the exact Graph API calls and enforces the approval hash, the 2,200-character / 30-hashtag limits, and the 50-per-24 h cap.
- Only **published** items are measured, with one idempotent row per item. Live media use Instagram Insights.
- New brand-agnostic, content-aware simulated audience (`app/analytics/simulator.py`) replaces two inconsistent synthetic models that hard-coded pillar names.
- Analytics adds breakdowns by format × posting hour and by CTA intent, plus Reel watch-through.

### Safety
- Content failing blocking checks cannot be approved (UI, bulk approve, and the API returns 409).
- Regenerate runs the full validator + judge + revision gate.

### UX & navigation
- The step bar follows the campaign being viewed and every step is a link. Added a campaign context and switch bar.
- Next-action guidance on Home and the campaign page follows real loop progress.
- "Approve & next" jumps to the next item still needing a decision.
- Results and Improve show guided empty states, and the Improve GET is read-only.
- The new-campaign form takes objectives from the brand, estimates from job history, and is prefilled by the optimizer.
- The brand page has an editable brief and shows the hashtag system and visual direction.
- Redirect messages are URL-encoded. The live benchmark runs in the background.

### Dashboard & visuals
- `/campaigns` is now a **Dashboard**:
  - portfolio KPIs;
  - "what works best" (pillar, format, format × time, CTA, top post, each shown with the numbers behind it);
  - "did the optimizer help?" (each optimized campaign vs its source);
  - bar charts and a loop-progress funnel.
- **Campaign deletion**, single or bulk, always via a confirmation page showing exactly what will be removed. It is blocked while a job is running, warns about live Instagram posts, and is recorded in the audit log. Also available as `DELETE /api/campaigns/{id}`, plus `GET /api/dashboard`.
- Results page: highlights, a comparison against the source campaign, and charts by pillar, format, posting hour, CTA type and post.
- Improve page: current vs recommended mix charts.
- Charts are JS-free HTML/CSS. Each has hover tooltips, visible value labels and a table view, and uses a colour palette validated for colour-blind separation.
- Real environment variables now override `.env`. Previously `.env` silently won.

### Benchmarks & docs
- The benchmark uses the same service code path as the app. It reports a live content loop, a self-judge bias check, a policy simulation across 10 worlds × 10 seeds (with pillar-diversity), and autonomy and cost computed from actual counts.
- The unverifiable "human baseline" is no longer reported. A blind Arabic rating sheet is generated instead.
- `scripts/export_deliverables.py` renders `docs/BRAND.md` and the sample calendar from live data.
- Rewrote README, ARCHITECTURE, RESEARCH, DECISIONS, REQUIREMENTS (coverage matrix) and GO_LIVE.

## Earlier rebuild

## Phase 1 — Backend Foundation
- Added SQLite tables `jobs`, `job_items`, `audit_log`, `settings_kv`, plus `content_hash`, `planned_date`, and `scheduled_at` columns (`app/storage/database.py`, `app/storage/repository.py`).
- Added single-thread background job runner in `app/services/marketing_service.py` with slot-level error isolation, cancellation, retry of failed slots, and stale `Running` job recovery on startup.
- Added SHA-256 canonical content hashing (`app/core/hashing.py`) bound to `ApprovalDecision` and verified by `PublisherAdapter.publish()`.
- Added timeout (60s) and exponential-backoff retries (3 attempts on 429/5xx) in `GeminiLLMClient`.
- Added FastAPI JSON API under `/api/...` (`app/web/routes_api.py`).

## Phase 2 — FastAPI + Jinja2 + HTMX UI
- Replaced Streamlit with server-rendered Jinja2 templates, vendored `htmx.min.js`, and a plain neutral `style.css` (<150 lines, zero animations/transitions/gradients/shadows/emoji).
- Implemented all 14 routes in section 3.1, fixed status vocabulary, step indicator on every page, Post/Redirect/Get forms, and JS-disabled compatibility.

## Phase 3 — Correctness & Content Quality (Section 5)
- **Offline Demo Honesty:** `OfflineDemoLLMClient` now generates varied templates (3 variants per pillar) and returns `None` / `"not evaluated (offline)"` for quality evaluation instead of hardcoded 4.5 scores.
- **Validator:** Added Arabic avoid-list checks, Reel duration sum check (+/-1s tolerance), Instagram 2200-char length limit, and campaign-level duplicate caption detection.
- **BrandStrategist & Audience-Aware Arabic:** Added `app/brand/strategist.py` and per-segment `arabic_register` in `BrandIdentity` passed into generator prompts.

## Phase 4 — Instagram Graph API Integration
- Added `MetaGraphPublisher` (`app/publishing/meta_graph.py`) with runtime `content_publishing_limit` quota check, 3-step Reel container polling, and token redaction.
- Added `MetaInsightsClient` (`app/analytics/meta_insights.py`) using `views` and derived `watch_through_rate`.
- Added live-publish second confirmation page and `docs/GO_LIVE.md`.

## Phase 5 — Benchmarks & Documentation
- Rebuilt `benchmarks/run_benchmark.py` with `--mode live|offline`, `benchmarks/human_ratings.csv`, hidden ground-truth simulator (`benchmarks/simulator.py`) comparing No Optimizer vs. Rule-Based vs. Thompson Sampling over 20 seeds x 4 rounds, and `benchmarks/uplift.png`.
- Updated `docs/RESEARCH.md`, `docs/ARCHITECTURE.md`, and `README.md`.

## UI Polish Revamp (7 Phases)
- Rewrote `app/web/static/style.css` with a centered 1100px layout, semantic status badges, `.kv` definition lists, `.stat-grid`, `.callout` banners, `.table-wrap` responsive scrolling, and zero CSS transitions/animations.
- Added `app/web/ui_helpers.py` (`status_badge_class`, `humanize_event`, `time_ago`) and `app/web/templates/_macros.html`.
- Rebuilt `base.html` with primary nav + JS-free `<details>` "More" menu, 7-step `<ol class="step-bar">` stepper, chip status line, and slim offline-demo banner.
- Rebuilt `/content/{id}` (`review_item.html`) with a 3-card verdict strip, Instagram-style Arabic (RTL 18px+) and English previews, Reel scene cards, collapsed Meta/History/Other-action panels, and a sticky bottom Approve bar.
- Updated `review_queue.html`, `campaign_overview.html`, `campaigns.html`, `home.html`, `job_progress.html`, `campaign_new.html` (progressive disclosure), `publish.html`, `results.html`, `improve.html`, `activity.html`, `settings.html`, `brand.html`, `benchmarks.html`, and `error.html`.
- Verified with `tests/unit/test_ui_polish.py` and `tests/unit/test_ui_helpers.py`.
