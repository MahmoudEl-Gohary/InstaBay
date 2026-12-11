# Insta Bay — Agentic Instagram Marketing Engine

A modular, traceable, bilingual (Arabic & English) Instagram marketing system built for **Insta Bay**, a fictional relaxed-luxury beach resort and spa in Hurghada, Red Sea, Egypt.

The system handles the complete closed-loop marketing lifecycle:
**Brand Identity -> Campaign Planning -> Bilingual Content Generation (Posts & Reels) -> Deterministic Validation -> LLM Quality Evaluation -> Bounded Revision -> Mandatory Human Approval -> Mock Instagram Publishing -> Engagement Analytics -> Rule-Based Optimization -> Next Campaign.**

---

## 1. Setup & Run Instructions (Using `uv`)

### Prerequisites
- Python 3.11+
- [`uv`](https://docs.astral.sh/uv/) package manager

### Installation
```powershell
uv sync
```

### Configuration (Optional Live Gemini API)
Copy `.env.example` to `.env`:
```powershell
copy .env.example .env
```
- **Offline / Demo Mode (Default):** Leave `GEMINI_API_KEY=` blank in `.env`. The system uses `OfflineDemoLLMClient` for zero-cost, deterministic testing and dashboard demos.
- **Live Gemini Mode:** Add your Google AI Studio key to `GEMINI_API_KEY` in `.env` (default model: `gemini-2.5-flash`).

### Running the Application
1. **Launch the Streamlit Review Dashboard:**
   ```powershell
   uv run streamlit run app/ui/dashboard.py
   ```
2. **Run the Reproducible Benchmark Suite:**
   ```powershell
   uv run python benchmarks/run_benchmark.py
   ```
3. **Run All Unit, Integration, and End-to-End Tests:**
   ```powershell
   uv run pytest
   ```
4. **CLI Smoke Check:**
   ```powershell
   uv run python main.py
   ```

---

## 2. Codebase Traceability Guide

Every module has one clear responsibility and communicates via typed Pydantic v2 contracts in `app/schemas/`.

| Directory / File | Responsibility | Key Entry Points |
|---|---|---|
| `app/core/config.py` | Loads `.env` settings (`GEMINI_API_KEY`, DB path, thresholds) | `load_settings()` |
| `app/core/llm_client.py` | Single gateway for Gemini API + `OfflineDemoLLMClient` | `create_llm_client()`, `generate_json()` |
| `app/core/orchestrator.py` | Plain-Python pipeline coordinator | `MarketingOrchestrator.run_campaign_pipeline()` |
| `app/schemas/` | Pydantic v2 data contracts for all entities | `BrandIdentity`, `Campaign`, `ContentItem`, `ContentEvaluation`, `ApprovalDecision`, `PublishingResult`, `EngagementMetrics`, `OptimizationRecommendation` |
| `app/brand/loader.py` | Loads & validates `data/brand/instabay.json` | `load_brand_identity()` |
| `app/planner/planner.py` | Generates 7-day bilingual calendars; accepts optimization insights | `CampaignPlanner.create_campaign()` |
| `app/generator/generator.py` | Generates bilingual Feed Posts, Carousels, and Reel storyboards | `ContentGenerator.generate()` |
| `app/generator/revision.py` | Bounded feedback-driven revision (`max_revisions=1`) | `RevisionWorkflow.run()` |
| `app/evaluator/validator.py` | Zero-cost deterministic checks (Arabic/English script, hashtags, CTA, prohibited claims, Reel scenes) | `ContentValidator.validate()` |
| `app/evaluator/llm_evaluator.py` | 1–5 rubric scoring across 6 dimensions | `LLMContentEvaluator.evaluate()` |
| `app/storage/` | SQLite schema (`database.py`) and CRUD repository (`repository.py`) | `MarketingRepository` |
| `app/approval/manager.py` | Records human decisions (`APPROVED`, `REJECTED`, `REVISION_REQUESTED`) | `ApprovalManager.record_decision()` |
| `app/publishing/` | `PublisherAdapter` interface + `MockInstagramPublisher` | `MockInstagramPublisher.publish()` |
| `app/analytics/synthetic.py` | Seeded (`random_state=42`) synthetic engagement generator | `SyntheticEngagementGenerator.generate_for_items()` |
| `app/analytics/engine.py` | Pandas engagement rate & save rate breakdowns | `AnalyticsEngine.analyze()` |
| `app/optimizer/engine.py` | Rule-based optimizer with 25% experimentation reserve | `OptimizationEngine.recommend()` |
| `app/ui/dashboard.py` | Neutral, high-clarity Streamlit dashboard | `main()` |
| `prompts/` | Externalized Markdown prompt templates | `planner.md`, `post_generator.md`, `reel_generator.md`, `evaluator.md`, `revision.md` |

---

## 3. System Architecture & Lifecycle

```
BrandIdentity (instabay.json)
       |
       v
CampaignPlanner ---> ContentGenerator ---> ContentValidator (Deterministic)
                                                  |
                                           [Pass] v
ApprovalManager <--- RevisionWorkflow <--- LLMContentEvaluator (1-5 Rubric)
       |              (max_revisions=1)
       | [Mandatory Human Approval]
       v
MockInstagramPublisher (PublisherAdapter)
       |
       v
AnalyticsEngine (Synthetic/Real) ---> OptimizationEngine ---> Next CampaignPlanner
```

**Key Guardrails:**
- `MockInstagramPublisher` independently queries SQLite for `ApprovalStatus.APPROVED` before publishing; pending or rejected items are blocked even if called directly.
- Repeated publish requests for an already-published `content_id` are idempotent and do not create duplicate mock media IDs.
- All synthetic engagement records are explicitly tagged `DataSourceType.SYNTHETIC`.

---

## 4. Benchmark Results

Generated reproducibly via `uv run python benchmarks/run_benchmark.py` (saved to `benchmarks/results.json` and `benchmarks/results.md`):

| Metric | Result | Measurement Method |
|---|---|---|
| **Brand Consistency (1–5)** | `4.5 / 5.0` | 6-dimension rubric evaluation across 14 generated assets (7 baseline + 7 optimized) |
| **Arabic Quality (1–5)** | `4.5 / 5.0` | Rubric score for Arabic fluency, register, and non-literal cultural adaptation |
| **Optimization Uplift (Save Rate, Simulated)** | `2.76% -> 2.90% (+5.07%)` | Seeded synthetic metrics (`random_state=42`) before vs. after optimizer loop |
| **Optimization Uplift (Engagement Rate, Simulated)** | `9.03% -> 9.33% (+3.32%)` | Seeded synthetic metrics (`random_state=42`) before vs. after optimizer loop |
| **Efficiency (Offline Demo / Live)** | `0.05 ms / 0 tokens` (offline) | Per-asset latency & token counter recorded in `LLMClient` |
| **Autonomy** | `85.7%` unattended (6/7 stages) | Planning through evaluation & optimization are automated; Human Approval is mandatory before Publishing |

> **Honesty Note:** Uplift numbers above are computed from controlled, seeded synthetic data (`random_state=42`) to verify the closed-loop feedback pipeline, not real Instagram performance.

---

## 5. Research & Engineering Summary

- **Adopted:** LLM-as-a-Judge with structured 1–5 rubrics, bounded self-refinement (`max_revisions=1`), two-stage deterministic + LLM validation, and strict Pydantic contracts.
- **Rejected:** Multi-agent frameworks (LangGraph/CrewAI) and vector RAG—unnecessary complexity given a compact 3 KB brand spec and a deterministic pipeline.
- **Detailed Notes:** See [docs/RESEARCH.md](docs/RESEARCH.md), [docs/DECISIONS.md](docs/DECISIONS.md), [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md), and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Sample Deliverables:** See [data/sample_outputs/sample_campaign_output.md](data/sample_outputs/sample_campaign_output.md).

---

## 6. "If This Were Real" — Production Go-Live Path

1. **Meta Graph API Publisher (`MetaGraphPublisher`):** Implement `PublisherAdapter` using an Instagram Business Account linked to a Facebook Page with `instagram_content_publish` permission:
   - `POST /v21.0/{ig-user-id}/media` (create media/Reel container)
   - `GET /v21.0/{creation-id}?fields=status_code` (poll until `FINISHED`)
   - `POST /v21.0/{ig-user-id}/media_publish` (publish container, respecting the 50 posts/24h cap)
2. **Live Insights Ingestion:** Replace `SyntheticEngagementGenerator` with a `MetaInsightsClient` calling `GET /v21.0/{ig-media-id}/insights` and tagging records `DataSourceType.REAL`.
3. **Media Asset Pipeline:** Connect `visual_brief` and `ReelStoryboard` to cloud asset storage (S3/GCS) so approved copy pairs with real resort photography and edited video files before container creation.
