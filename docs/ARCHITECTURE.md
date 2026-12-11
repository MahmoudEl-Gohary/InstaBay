# System Architecture (T02)

## 1. Architectural Overview
The Insta Bay Marketing Engine uses a **modular pipeline architecture** coordinated by a single, deterministic Python orchestrator (`app/core/orchestrator.py`). Each stage communicates exclusively through strongly-typed **Pydantic v2** data contracts and persists state to **SQLite**.

```
+------------------+     +-------------------+     +---------------------+
|  Brand Manager   | --> | Campaign Planner  | --> |  Content Generator  |
| (instabay.json)  |     |  (7-day calendar) |     |  (Posts & Reels)    |
+------------------+     +-------------------+     +---------------------+
                                                              |
                                                              v
+------------------+     +-------------------+     +---------------------+
|  Human Approval  | <-- |  LLM Evaluator    | <-- | Deterministic       |
|  (Mandatory Gate)|     |  (1-5 Rubric)     |     | Validator           |
+------------------+     +-------------------+     +---------------------+
         |                        | (Fail <= 1x)              | (Fail <= 1x)
         |                        +--------> Revision <-------+
         v
+------------------+     +-------------------+     +---------------------+
| Mock Publisher   | --> | Analytics Engine  | --> | Optimization Engine |
| (Adapter Pattern)|     | (Synthetic/Real)  |     | (Next Campaign)     |
+------------------+     +-------------------+     +---------------------+
```

## 2. Component Responsibilities
1. **Brand Manager (`app/brand/`)**: Loads and validates `data/brand/instabay.json`. Single source of truth for voice, pillars, constraints, and hashtags.
2. **Campaign Planner (`app/planner/`)**: Generates a 7-day bilingual content calendar from brand identity, campaign objective, and optional optimization insights from prior campaigns.
3. **Content Generator (`app/generator/`)**: Produces bilingual Feed Posts, Carousels, and full scene-by-scene Reel storyboards. Prompts live in `prompts/` separate from Python code.
4. **Deterministic Validator (`app/evaluator/validator.py`)**: Fast, zero-cost structural and policy checks (required fields, Arabic/English presence, hashtag format, CTA, prohibited claims). Does not call any LLM.
5. **LLM Evaluator (`app/evaluator/llm_evaluator.py`)**: Scores subjective quality (1-5 across 6 dimensions) and outputs actionable revision feedback. Does not publish or mutate approval state.
6. **Revision Workflow (`app/generator/revision.py`)**: Bounded to `max_revisions = 1`. Sends validator errors and evaluator feedback back to the generator, then re-validates. Unresolved items are escalated to human review.
7. **Storage Layer (`app/storage/`)**: SQLite persistence via `sqlite3` with explicit foreign keys and repository methods. Keeps SQL out of business logic.
8. **Approval Manager (`app/approval/`)**: Manages `PENDING`, `APPROVED`, `REJECTED`, and `REVISION_REQUESTED` states with audit timestamps and reviewer notes.
9. **Publisher Adapter (`app/publishing/`)**: Abstract `PublisherAdapter` interface with `MockInstagramPublisher`. Independently verifies approval status in SQLite and prevents duplicate publishes.
10. **Analytics Engine (`app/analytics/`)**: Computes engagement rate, save rate, and breakdowns by pillar, format, and audience using Pandas/Python. Explicitly tags data source (`SYNTHETIC` vs `REAL`).
11. **Optimizer (`app/optimizer/`)**: Transparent rule-based engine that identifies top/bottom performing pillars and formats, preserves an experimentation allocation (20-30%), and feeds structured recommendations to the next Campaign Planner.

## 3. Content Lifecycle State Machine
`DRAFT` -> `VALIDATED` -> `EVALUATED` -> `PENDING_APPROVAL` -> (`APPROVED` | `REJECTED` | `REVISION_REQUESTED`) -> `PUBLISHED` (only from `APPROVED`)

## 4. Why Plain Python Orchestration
- **Traceability**: Every hand-off is a standard Python function call with inspectable inputs/outputs and zero framework magic.
- **Predictable Cost & Latency**: No hidden agent loops or uncontrolled tool-calling retries.
- **Testability**: Each component can be unit-tested with injected mock LLM clients and in-memory/temp SQLite databases.

## 5. Mock-to-Real Integration Strategy
- **Publishing**: Implement `MetaGraphPublisher(PublisherAdapter)` using the 3-step Instagram Graph API container flow (`POST /{ig-user-id}/media` -> poll status -> `POST /{ig-user-id}/media_publish`).
- **Analytics**: Replace `SyntheticEngagementGenerator` with a `MetaInsightsClient` querying `GET /{ig-media-id}/insights`.
- **Swap Mechanism**: Inject the production adapter at startup in `app/core/orchestrator.py` without changing upstream generation, validation, or approval logic.
