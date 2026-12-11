# Engineering Decisions (T21)

## 1. Model Selection: Gemini (`gemini-2.5-flash`)
- **Why**: Low latency, native JSON response mode (`response_mime_type="application/json"`), strong multilingual Arabic/English capability, and free/low-cost tier via Google AI Studio.
- **Abstraction**: All calls are isolated in `app/core/llm_client.py` behind `BaseLLMClient`, with an `OfflineDemoLLMClient` fallback so the system runs and tests deterministically without API keys.

## 2. Plain Python Orchestration over Multi-Agent Frameworks
- **Adopted**: Explicit Python orchestrator (`app/core/orchestrator.py`) calling typed components sequentially.
- **Rejected**: LangGraph, CrewAI, AutoGen for this MVP.
- **Why**: A marketing workflow (Plan -> Generate -> Validate -> Evaluate -> Revise -> Approve -> Publish -> Analyze -> Optimize) is a well-defined directed pipeline with a mandatory human gate. Plain Python gives 100% stack-trace clarity, predictable cost, zero hidden retry loops, and fast unit testing.

## 3. Pydantic v2 Data Contracts
- **Why**: Enforces strict field validation, enums (`ContentFormat`, `ApprovalStatus`, `PublishingStatus`), and JSON serialization/deserialization at every component boundary.

## 4. Two-Stage Quality Gate (Deterministic + LLM-as-a-Judge)
- **Why**: Running deterministic regex/structural checks (`ContentValidator`) before `LLMContentEvaluator` eliminates wasted LLM tokens on empty captions, invalid hashtags, or prohibited pricing claims.

## 5. Mock Publishing & Seeded Synthetic Analytics
- **Why**: Challenge rules prohibit scraping and do not require live Meta App Review. `MockInstagramPublisher` implements `PublisherAdapter` and independently checks `ApprovalStatus.APPROVED` in SQLite. Synthetic metrics use `np.random.default_rng(42)` and are tagged `DataSourceType.SYNTHETIC`.

## 6. Rule-Based Optimizer with Experimentation Reserve
- **Why**: Transparent Python rules (save rate weighted 2x + engagement rate) are auditable and never fabricate conclusions when `total_items < 2`. A 25% experimentation reserve prevents collapsing into a single content format.
