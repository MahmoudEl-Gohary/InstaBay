# Changelog

All correctness, safety, and UX fixes implemented in the rebuild:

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
