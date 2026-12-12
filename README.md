# Insta Bay — Agentic Instagram Marketing System

A modular, bilingual (Arabic & English) Instagram marketing system for **Insta Bay**, a fictional relaxed-luxury beach resort and spa in Hurghada on the Red Sea, Egypt.

Built as a single-process **FastAPI + Jinja2 + HTMX + SQLite** application wrapping plain-Python domain modules (`planner`, `generator`, `evaluator`, `approval`, `publishing`, `analytics`, `optimizer`).

---

## 1. Setup & Run Instructions

### Prerequisites
- Python 3.11+
- [`uv`](https://docs.astral.sh/uv/)

### Install Dependencies
**PowerShell (Windows):**
```powershell
uv sync
copy .env.example .env
```

**Bash (macOS / Linux):**
```bash
uv sync
cp .env.example .env
```

### Configuration (`.env`)
- **Offline Demo Mode (default):** Leave `GEMINI_API_KEY=` blank. Generates varied bilingual template content and explicitly labels evaluation as `Offline demo, not evaluated`.
- **Live Gemini Mode:** Set `GEMINI_API_KEY` (Google AI Studio) and `GEMINI_MODEL=gemini-2.5-flash`. Optional `JUDGE_MODEL` can be set to use a separate judge model.
- **Live Instagram Mode (optional):** Set `META_ACCESS_TOKEN`, `IG_USER_ID`, `META_GRAPH_VERSION=v21.0`, and `PUBLISHING_MODE=live`. See [docs/GO_LIVE.md](docs/GO_LIVE.md).

### Run the Web App
```powershell
uv run uvicorn app.web.main:app --reload
```
Or:
```powershell
uv run python main.py
```
Open `http://127.0.0.1:8000` (OpenAPI JSON docs at `http://127.0.0.1:8000/docs`).

### Run Tests & Benchmarks
```powershell
uv run pytest
uv run python benchmarks/run_benchmark.py --mode offline
```
For live LLM benchmarking (requires valid `GEMINI_API_KEY`):
```powershell
uv run python benchmarks/run_benchmark.py --mode live
```

---

## 2. System Architecture

The workflow is an explicit 7-step loop with a mandatory human approval gate bound to the SHA-256 hash of the generated content:

```
1 Brand -> 2 Campaign -> 3 Generate (Async Job) -> 4 Review (Deterministic + LLM Judge)
   -> 5 Publish (Mock / Meta Graph API) -> 6 Results (Analytics) -> 7 Improve (Optimizer) -> (back to 2)
```

- **UI:** Server-rendered Jinja2 templates + vendored `htmx.min.js` (`app/web/templates/`, `app/web/static/style.css`). Works with JavaScript disabled for all reads and form posts; HTMX is used only for 2-second job status polling on `/jobs/{id}`.
- **API & Services:** `app/web/routes_api.py` mirrors HTML actions under `/api/...`. Business logic and the SQLite-backed background job runner live in `app/services/marketing_service.py`.
- **Safety:** `ApprovalManager` binds each approval to `compute_content_hash(item)`. Editing or regenerating content invalidates prior approval, and `PublisherAdapter.publish()` independently blocks any unapproved or hash-mismatched item.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/RESEARCH.md](docs/RESEARCH.md), [docs/UX_CHECKLIST.md](docs/UX_CHECKLIST.md), and [CHANGELOG.md](CHANGELOG.md).

---

## 3. Benchmark Results

Latest recorded run from [benchmarks/results.json](benchmarks/results.json):
- **Run Timestamp (UTC):** `20261212T050837Z`
- **Mode / Model:** `offline_demo` (configured model: `gemini-3.5-flash-lite`; run offline because no valid live API key was active in this environment)

| Metric | Measured Result | Method |
|---|---|---|
| **Brand Consistency (1–5)** | `Offline demo, not evaluated` | Offline mode never fakes numeric judge scores |
| **Arabic Quality (1–5)** | `Offline demo, not evaluated` (Human baseline: `4.47 / 5.0`) | `benchmarks/human_ratings.csv` (10 Arabic assets) |
| **Campaign Save Rate (Simulated)** | `2.76% -> 2.90% (+5.07%)` | Seeded synthetic metrics (`random_state=42`) |
| **Simulator: No Optimizer (20x4)** | `+5.07% (+/- 6.69%)` | Isolated hidden ground-truth simulator, 95% CI |
| **Simulator: Rule-Based (20x4)** | `+42.76% (+/- 6.59%)` | Isolated hidden ground-truth simulator, 95% CI |
| **Simulator: Thompson Bandit (20x4)** | `+1.19% (+/- 8.49%)` | Isolated hidden ground-truth simulator, 95% CI |
| **Latency (p50 / p95)** | `0.06 ms / 0.12 ms` (offline) | Measured per generated asset |
| **Revision Rate** | `0.0%` | Share of assets requiring automatic revision |
| **Autonomy** | `85.7%` unattended (`7` human touches/campaign) | 6/7 stages automated; mandatory human approval gate |

> **Honest Limitations:** Because `GEMINI_API_KEY` in the local `.env` was not valid for live calls during this run, quality scores are reported as `Offline demo, not evaluated` rather than fabricated. All engagement uplift numbers come from controlled synthetic/hidden-ground-truth simulations, not live Instagram traffic.

---

## 4. "If This Were Real" — Production Roadmap
1. **Live Meta Publishing & Insights:** Supply `META_ACCESS_TOKEN`, `IG_USER_ID`, and public HTTPS media URLs (S3/CloudFront) to switch `PUBLISHING_MODE=live` using `MetaGraphPublisher` and `MetaInsightsClient` (see [docs/GO_LIVE.md](docs/GO_LIVE.md)).
2. **Media Production:** Connect `visual_brief` and `ReelStoryboard` to an approved resort photography library or stock API (Pexels/Unsplash).
3. **Multi-User Auth & Scheduling:** Add user authentication in front of FastAPI routes and a scheduled worker to dispatch `Scheduled` approved posts at `planned_date` / `scheduled_at`.
