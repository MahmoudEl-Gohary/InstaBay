# Insta Bay AI Marketing Engine — MVP Requirements (T01)

## 1. Purpose
Build a modular, end-to-end agentic Instagram marketing system for **Insta Bay**, a fictional Red Sea beach resort and spa in Hurghada, Egypt. The system translates a thin brand brief into a structured brand identity, plans bilingual (Arabic and English) campaigns, generates posts and Reels, validates and evaluates quality, enforces mandatory human-in-the-loop approval, simulates Instagram publishing, analyzes engagement metrics, and feeds optimization insights into subsequent campaigns.

## 2. Minimum User Journey
1. **Load Brand Identity**: Load and validate `data/brand/instabay.json` against the `BrandIdentity` Pydantic schema.
2. **Create Campaign**: Define a campaign with objective, target audience segment, and duration (default 7 days).
3. **Generate Content Calendar**: Produce a structured 7-day bilingual content plan across defined content pillars and formats (Feed Post, Carousel, Reel).
4. **Generate Bilingual Content**: Generate natural Arabic and English captions (not literal translations), hashtags, CTA, visual brief, and full scene-by-scene Reel storyboards.
5. **Deterministic Validation**: Reject structurally invalid, empty, unformatted, or claim-violating content before LLM evaluation.
6. **LLM Quality Evaluation**: Score content (1-5) on brand consistency, Arabic fluency, English quality, audience relevance, creativity, and CTA relevance.
7. **Bounded Revision**: Automatically revise failing content at most once (`max_revisions = 1`) using explicit evaluator feedback, then re-validate.
8. **Human Approval**: Require explicit human approval (`APPROVED`, `REJECTED`, `REVISION_REQUESTED`) before any publishing action.
9. **Mock Publishing**: Publish approved content via `MockInstagramPublisher` (behind a `PublisherAdapter` interface ready for Meta Graph API) and persist publishing state.
10. **Ingest & Analyze Metrics**: Load reproducible synthetic engagement data (explicitly labeled as synthetic) and compute engagement rate, save rate, reach, and breakdowns by pillar, format, and audience.
11. **Optimize Next Campaign**: Generate transparent rule-based recommendations (preserving an experimentation budget) and pass them to the next campaign planner.

## 3. Explicit Exclusions (Not Implemented in MVP)
- **Live Instagram Graph API Publishing**: Replaced by `MockInstagramPublisher` with documented Meta Graph API 3-step Reel/container flow for future go-live.
- **Live Instagram Insights Ingestion**: Replaced by seeded, reproducible synthetic engagement data (`random_state=42`).
- **Automated Image/Video Rendering**: System outputs detailed visual briefs and scene-by-scene Reel storyboards rather than generating pixels or video files.
- **Multi-Agent Frameworks (LangGraph/CrewAI/AutoGen)**: Replaced by an explicit, traceable plain-Python orchestrator.

## 4. Assumptions and Constraints
- **No Unapproved Publishing**: The publisher independently verifies `ApprovalStatus.APPROVED` in storage before publishing.
- **Bilingual Integrity**: Arabic (Egyptian/Modern Standard warm hospitality register) and English must be culturally adapted, not literal translations.
- **Factual Guardrails**: Content must not invent unverified prices, discounts, amenities, or awards.
- **Cost & Reproducibility**: Default to `gemini-2.5-flash` via Google AI Studio (`GEMINI_API_KEY`) with full offline/mock support for deterministic testing and zero-cost verification.
