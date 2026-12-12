# Insta Bay — Engineering Backlog & Implementation Checklist

## 0. Project conventions

### Development principles

- Build a small, complete end-to-end system before expanding individual components.
- Prefer simple Python orchestration over introducing an agent framework without a demonstrated need.
- Use Pydantic for data contracts.
- Keep prompts separate from application logic.
- Keep model calls behind a reusable client.
- Keep external integrations behind interfaces/adapters.
- Never publish externally without explicit human approval.
- Make synthetic data and mock integrations clearly identifiable.
- Every task must have a testable definition of done.
- Commit completed, tested work independently.

### Suggested technology stack

| Area | Choice |
|---|---|
| Language | Python |
| LLM | Gemini through Google AI Studio |
| Validation | Pydantic |
| Storage | SQLite |
| Configuration | python-dotenv |
| Testing | pytest |
| Dashboard | Streamlit |
| Orchestration | Plain Python |
| Publishing | Mock Instagram adapter initially |
| Analytics | Pandas / Python |

### Git conventions

Use the following commit format:

`<type>(<scope>): <short description>`

Examples:

- `chore(setup): initialize project structure`
- `feat(brand): add brand identity schema`
- `feat(generator): generate bilingual post content`
- `test(evaluator): add Arabic quality evaluation tests`
- `fix(publishing): prevent publishing unapproved content`
- `docs(architecture): document publishing adapter design`

Commit types:

- `feat`: New functionality.
- `fix`: Bug fix.
- `test`: Tests only.
- `docs`: Documentation.
- `refactor`: Code restructuring without intended behavior changes.
- `chore`: Configuration, dependencies, tooling.

Do not make one enormous commit containing the entire project.

---

# PHASE 1 — PROJECT FOUNDATION

## T01 — Define the MVP requirements

Priority: Critical

### Objective
Translate the challenge brief into a small, testable first version.

### Implementation
1. Create `docs/REQUIREMENTS.md`.
2. Define the minimum user journey:
   - Load the Insta Bay brand.
   - Create a campaign.
   - Generate a content idea.
   - Generate bilingual content.
   - Validate the content.
   - Evaluate the content.
   - Request human approval.
   - Mock-publish approved content.
   - Generate engagement metrics.
   - Produce an optimization recommendation.
3. Define what will not be implemented:
   - Real Instagram publishing.
   - Real Instagram analytics.
   - Automatic image/video generation.
   - Complex multi-agent orchestration.
4. Document assumptions and constraints.

### Expected outcome
A written MVP specification with functional requirements and explicit exclusions.

### Tests / verification
- Every required challenge outcome is represented.
- Every excluded feature is explicitly documented.
- The MVP can be demonstrated without external Instagram credentials.

### Git commit
`docs(requirements): define MVP scope and acceptance criteria`

---

## T02 — Design the system architecture

Priority: Critical

### Objective
Define component responsibilities and data flow before implementation.

### Implementation
1. Create `docs/ARCHITECTURE.md`.
2. Document the responsibilities of:
   - Brand manager.
   - Campaign planner.
   - Content generator.
   - Content validator.
   - Content evaluator.
   - Approval manager.
   - Publisher.
   - Analytics engine.
   - Optimizer.
3. Define how these components communicate.
4. Define the content lifecycle.
5. Document why a single Python orchestrator is sufficient for the MVP.
6. Document the mock-to-real integration strategy.

### Expected outcome
A system diagram and a short architectural explanation.

### Tests / verification
- Every component has one clearly defined responsibility.
- The publisher does not generate content.
- The evaluator does not publish content.
- Approval is a separate operation.
- The optimizer produces information that can influence the next campaign.

### Git commit
`docs(architecture): define components and system workflow`

---

## T03 — Bootstrap the repository

Priority: Critical

### Objective
Create a clean, reproducible development environment.

### Implementation
1. Initialize Git.
2. Create a Python virtual environment.
3. Add dependencies.
4. Add `.gitignore`.
5. Add `.env.example`.
6. Add a minimal application entry point.
7. Add a basic pytest configuration.
8. Create the initial directory structure.

Suggested structure:

    instabay-marketing-engine/
    ├── app/
    │   ├── core/
    │   ├── schemas/
    │   ├── brand/
    │   ├── planner/
    │   ├── generator/
    │   ├── evaluator/
    │   ├── approval/
    │   ├── publishing/
    │   ├── analytics/
    │   └── optimizer/
    ├── prompts/
    ├── data/
    │   ├── brand/
    │   └── synthetic/
    ├── tests/
    │   ├── unit/
    │   ├── integration/
    │   └── e2e/
    ├── docs/
    ├── benchmarks/
    ├── README.md
    ├── requirements.txt
    └── .env.example

### Expected outcome
A project that installs and runs locally.

### Tests / verification
- Install dependencies in a clean environment.
- Run the application entry point.
- Run `pytest`.
- Verify `.env` is excluded from Git.
- Verify no API keys are committed.

### Git commit
`chore(setup): initialize project structure and development environment`

---

## T04 — Define Pydantic data contracts

Priority: Critical

### Objective
Define the data exchanged between system components.

### Implementation
Create schemas for:

1. Brand identity.
2. Campaign.
3. Content calendar item.
4. Generated post.
5. Reel storyboard.
6. Content evaluation.
7. Approval decision.
8. Publishing result.
9. Engagement metrics.
10. Optimization recommendation.

For the first version, focus on brand, campaign, content, evaluation, and publishing.

Define required fields, optional fields, types, enums, and validation rules.

### Expected outcome
A collection of reusable, validated data models.

### Tests / verification
- Valid example data passes.
- Missing required fields fail.
- Invalid status values fail.
- Invalid language or format values fail.
- JSON serialization and deserialization work.
- Nested models validate correctly.

### Git commit
`feat(schemas): define core application data contracts`

---

## T05 — Create the brand identity

Priority: Critical

### Objective
Turn the fictional business description into an explicit brand specification.

### Implementation
Create `data/brand/instabay.json`.

Include:

1. Brand positioning.
2. Mission.
3. Brand personality.
4. Target audience segments.
5. Tone of voice.
6. Preferred vocabulary.
7. Words and claims to avoid.
8. Content pillars.
9. Visual direction.
10. Language guidelines.
11. Hashtag strategy.
12. Posting cadence.
13. Marketing objectives.
14. Factual constraints.

Make the identity sufficiently detailed to guide content generation and evaluation.

### Expected outcome
A brand profile that can be loaded and validated by the application.

### Tests / verification
- Load the JSON file.
- Validate it against the Brand schema.
- Check all required fields.
- Confirm that each content pillar has a description and objective.
- Confirm that the language guidelines distinguish Arabic and English.
- Confirm that unsupported business claims are prohibited.

### Git commit
`feat(brand): define and validate Insta Bay brand identity`

---

# PHASE 2 — CORE INTELLIGENCE

## T06 — Integrate Gemini

Priority: Critical

### Objective
Create a reusable interface for LLM calls.

### Implementation
1. Create `app/core/llm_client.py`.
2. Load API credentials from environment variables.
3. Configure the model through application settings.
4. Implement a reusable generation method.
5. Support structured output or JSON parsing.
6. Add error handling.
7. Record request latency and token usage when available.
8. Keep model-specific code inside the client.

Do not scatter API calls throughout the application.

### Expected outcome
One reusable client that other components can call.

### Tests / verification
- Test configuration loading without an API call.
- Test missing API credentials.
- Make one real API call.
- Verify the response can be parsed.
- Test malformed output handling.
- Test API failure handling.
- Record the latency of a successful call.

### Git commit
`feat(llm): add reusable Gemini client`

---

## T07 — Implement the campaign planner

Priority: Critical

### Objective
Generate a weekly content calendar from brand identity and marketing objectives.

### Implementation
1. Create `app/planner/planner.py`.
2. Define planner inputs:
   - Brand profile.
   - Campaign objective.
   - Target audience.
   - Number of days.
   - Historical performance insights, if available.
3. Create a dedicated planner prompt.
4. Ask Gemini to generate structured calendar items.
5. Validate the returned calendar.
6. Save the generated calendar.

Each calendar item should contain:
- Date or day.
- Content pillar.
- Format.
- Target audience.
- Marketing objective.
- Content idea.
- Suggested CTA.
- Suggested publishing time.

### Expected outcome
A valid seven-day bilingual marketing plan, with ideas ready for content generation.

### Tests / verification
- Test with a fixed brand profile.
- Test the expected number of calendar items.
- Verify valid content pillars.
- Verify supported formats.
- Verify every item has an objective.
- Verify malformed planner responses are rejected.
- Verify the planner can operate without historical metrics.

### Git commit
`feat(planner): generate structured weekly content calendars`

---

## T08 — Implement bilingual content generation

Priority: Critical

### Objective
Generate usable Instagram content from a selected calendar item.

### Implementation
Start with one feed post.

Generate:
- Arabic caption.
- English caption.
- Hashtags.
- CTA.
- Visual brief.
- Content objective.
- Target audience.

Then extend the generator to Reels.

A Reel should contain:
- Hook.
- Scene-by-scene storyboard.
- Arabic voiceover.
- English voiceover.
- Text overlays.
- Suggested duration.
- Visual and editing instructions.
- CTA.

Arabic and English should be natural adaptations, not literal translations.

Keep prompts in separate files under `prompts/`.

### Expected outcome
One valid bilingual post and one complete Reel concept.

### Tests / verification
- Both language fields are present.
- The generated content follows the expected schema.
- The post has a valid CTA.
- Hashtags are correctly formatted.
- The Reel has multiple ordered scenes.
- Every Reel scene contains the required information.
- The output does not invent factual amenities or offers.
- Run at least three different generation examples and manually inspect them.

### Git commit
`feat(generator): generate bilingual Instagram posts and Reels`

---

## T09 — Implement deterministic content validation

Priority: Critical

### Objective
Reject structurally invalid or clearly non-compliant content before evaluation.

### Implementation
Create `app/evaluator/validator.py`.

Check:
- Required fields.
- Empty captions.
- Language presence.
- Hashtag formatting.
- Content format.
- Reel storyboard completeness.
- CTA presence.
- Brand constraints.
- Unsupported claims where detectable.

Return:
- Validation status.
- Errors.
- Warnings.

Keep deterministic validation separate from LLM evaluation.

### Expected outcome
A validator that returns predictable results.

### Tests / verification
Create test cases for:
1. Valid bilingual post.
2. Missing Arabic caption.
3. Missing English caption.
4. Empty caption.
5. Missing CTA.
6. Invalid hashtags.
7. Incomplete Reel.
8. Prohibited or unsupported claims.

Verify that each case returns the expected result.

### Git commit
`feat(validation): add deterministic content validation`

---

## T10 — Implement LLM-based content evaluation

Priority: Critical

### Objective
Evaluate subjective qualities that deterministic validation cannot reliably assess.

### Implementation
Create `app/evaluator/llm_evaluator.py`.

Evaluate on a documented scale, such as 1–5:

- Brand consistency.
- Arabic fluency and naturalness.
- English quality.
- Audience relevance.
- Creativity.
- CTA relevance.

The evaluator should return:
- Scores.
- Explanation for each score.
- Detected problems.
- Suggested improvements.
- Pass/revise recommendation.

Set a configurable acceptance threshold.

Do not treat an LLM score as objective ground truth. Manually inspect a sample.

### Expected outcome
A structured content evaluation.

### Tests / verification
- Valid content produces all required scores.
- Scores stay within the defined scale.
- Missing evaluation fields are rejected.
- The evaluator returns actionable feedback.
- Run evaluations on several generated samples.
- Manually compare evaluator judgments with your own.

### Git commit
`feat(evaluator): add structured content quality evaluation`

---

## T11 — Implement the revision workflow

Priority: High

### Objective
Allow generated content to improve using evaluation feedback.

### Implementation
1. Generate content.
2. Run deterministic validation.
3. Run LLM evaluation.
4. If validation fails or evaluation requires revision, construct a revision request.
5. Send the original content and specific feedback to Gemini.
6. Revalidate the revised output.
7. Re-evaluate if appropriate.
8. Limit automatic revisions to one attempt in the MVP.
9. Send unresolved content to human review.

### Expected outcome
A bounded generation-and-revision workflow.

### Tests / verification
- Passing content is not unnecessarily regenerated.
- Failing content receives feedback.
- Revision count cannot exceed the configured maximum.
- A failed revision reaches human review.
- A revision cannot bypass deterministic validation.

### Git commit
`feat(generator): add bounded feedback-based revision workflow`

---

# PHASE 3 — EXECUTION AND LEARNING

## T12 — Implement SQLite persistence

Priority: Critical

### Objective
Persist campaign and content state rather than keeping everything in memory.

### Implementation
Create a storage layer.

Suggested entities:
- Campaigns.
- Content items.
- Evaluations.
- Approval events.
- Publishing events.
- Engagement metrics.
- Optimization insights.

Define relationships and unique identifiers.

Keep database access out of the business logic where practical.

### Expected outcome
Application data survives restarts.

### Tests / verification
- Create and retrieve a campaign.
- Save and retrieve content.
- Save evaluations.
- Save approval events.
- Save publishing results.
- Save analytics records.
- Verify relationships between records.
- Test duplicate identifiers and invalid references.

### Git commit
`feat(storage): add SQLite persistence layer`

---

## T13 — Implement human approval

Priority: Critical

### Objective
Make human approval a mandatory step before publishing.

### Implementation
Create an approval manager.

Support:
- Pending approval.
- Approved.
- Rejected.
- Revision requested.

Record:
- Content ID.
- Decision.
- Timestamp.
- Optional feedback.

Separate content evaluation status from approval status and publishing status.

### Expected outcome
Content cannot be published without explicit approval.

### Tests / verification
- Pending content cannot be published.
- Rejected content cannot be published.
- Approved content can proceed.
- Revision-requested content returns to the generation/review process.
- Approval decisions are persisted.
- Publisher independently checks approval status.

### Git commit
`feat(approval): implement human approval workflow`

---

## T14 — Implement the publishing adapter

Priority: Critical

### Objective
Create a publisher interface that supports both mock and future real Instagram integration.

### Implementation
1. Define a publisher interface.
2. Implement `MockInstagramPublisher`.
3. Accept an approved content item.
4. Simulate publishing.
5. Return:
   - Publishing status.
   - Media ID.
   - Timestamp.
   - Error information if applicable.
6. Persist the result.
7. Document the future Meta Graph API integration.

### Expected outcome
The system can simulate publishing without an Instagram account.

### Tests / verification
- Approved content publishes successfully in mock mode.
- Unapproved content is blocked.
- Failed publishing is represented correctly.
- Publishing status is persisted.
- Repeated requests do not accidentally create duplicate mock publications.

### Git commit
`feat(publishing): implement mock Instagram publisher adapter`

---

## T15 — Create synthetic engagement data

Priority: Critical

### Objective
Create reproducible engagement data for the analytics and optimization pipeline.

### Implementation
Generate synthetic data for different content types and pillars.

Include:
- Reach.
- Likes.
- Comments.
- Saves.
- Shares.
- Views.
- Watch-through where relevant.

Use controlled assumptions rather than completely independent random values.

For example:
- Educational guides may have relatively high save rates.
- Reels may have higher reach.
- Resort photography may produce more likes.
- Offers may generate stronger CTA interactions.

These are simulation assumptions, not real performance findings.

Use a fixed random seed.

### Expected outcome
A small, reproducible synthetic engagement dataset.

### Tests / verification
- Dataset contains the required metrics.
- Values obey logical constraints.
- The same seed reproduces the same dataset.
- Content IDs correspond to known content records.
- Synthetic data is clearly labelled.

### Git commit
`feat(analytics): add reproducible synthetic engagement dataset`

---

## T16 — Implement analytics

Priority: Critical

### Objective
Calculate useful metrics from engagement data.

### Implementation
Implement:

Engagement rate:

(likes + comments + saves + shares) / reach × 100

Save rate:

saves / reach × 100

Also calculate:
- Average reach.
- Average engagement rate.
- Average save rate.
- Performance by content pillar.
- Performance by format.
- Performance by target audience.

Handle zero denominators and missing values explicitly.

### Expected outcome
A reproducible analytics report.

### Tests / verification
- Test metric calculations with manually calculated examples.
- Test zero reach.
- Test missing metrics.
- Test aggregation by format.
- Test aggregation by pillar.
- Verify that real and synthetic data are not mixed without labels.

### Git commit
`feat(analytics): calculate content performance metrics`

---

## T17 — Implement the optimization engine

Priority: Critical

### Objective
Use analytics results to influence the next campaign.

### Implementation
Start with transparent Python rules.

Example:
1. Group content by pillar and format.
2. Calculate average save rate and engagement rate.
3. Identify strong and weak categories.
4. Produce recommendations.
5. Preserve some content experimentation.
6. Pass recommendations to the next campaign planner.
7. Persist the recommendations.

Gemini can explain the recommendations, but Python should calculate the underlying metrics.

### Expected outcome
A measurable feedback loop between campaigns.

### Tests / verification
- Recommendations are generated from actual analytics inputs.
- Missing data does not produce fabricated performance conclusions.
- The next planner receives the recommendations.
- A new campaign reflects at least one recommendation.
- The system retains room for experimentation rather than repeating only the apparent winner.

### Git commit
`feat(optimizer): add performance-driven campaign recommendations`

---

# PHASE 4 — INTERFACE AND DELIVERY

## T18 — Build a minimal dashboard

Priority: High

### Objective
Make the workflow easy to demonstrate and inspect.

### Implementation
Use Streamlit.

Include:
1. Campaign overview.
2. Weekly calendar.
3. Content preview.
4. Arabic and English captions.
5. Evaluation scores.
6. Approval controls.
7. Publishing status.
8. Analytics summary.
9. Optimization recommendations.

Keep the dashboard simple. It is an interface to the workflow, not the core application.

### Expected outcome
A reviewer can understand the system without reading the source code.

### Tests / verification
- Dashboard launches.
- Campaign data loads.
- Content preview works.
- Approval decisions persist.
- Publishing status updates.
- Analytics display the correct values.
- No approval button bypasses backend authorization checks.

### Git commit
`feat(ui): add Streamlit campaign review dashboard`

---

## T19 — Create the benchmark suite

Priority: Critical

### Objective
Measure whether the system performs well.

### Implementation
Create `benchmarks/`.

Measure:

1. Brand consistency: manually rated 1–5 using a documented rubric.
2. Arabic quality: manually rated 1–5 for fluency, naturalness and brand voice.
3. Optimization uplift: before-and-after save rate or engagement rate.
4. Efficiency: latency and token usage or estimated API cost per generated asset.
5. Autonomy: percentage of workflow steps that run unattended, with mandatory human approval explicitly reported.

Define:
- Dataset.
- Number of samples.
- Evaluation method.
- Baseline.
- Optimized condition.
- Metric formulas.

### Expected outcome
A repeatable benchmark script and results table.

### Tests / verification
- Benchmark runs from a documented command.
- Metrics are calculated consistently.
- Baseline and optimized conditions use the same metric definitions.
- Results are reproducible.
- Synthetic results are explicitly labelled as simulated.
- Do not claim real-world uplift from synthetic data.

### Git commit
`feat(benchmarks): add reproducible system evaluation`

---

## T20 — Run end-to-end tests

Priority: Critical

### Objective
Verify that the application works as a complete system.

### Implementation
Test the following workflow:

Brand → Campaign → Planner → Generator → Validator → Evaluator → Approval → Mock Publisher → Analytics → Optimizer → Next Campaign.

Test failure scenarios as well.

### Expected outcome
A demonstrably working end-to-end MVP.

### Tests / verification
1. Successful campaign.
2. Invalid generated content.
3. Failed content revision.
4. Rejected approval.
5. Unapproved publishing attempt.
6. Successful mock publishing.
7. Publishing failure.
8. Missing analytics data.
9. Optimization with insufficient samples.
10. A subsequent campaign using optimization recommendations.

### Git commit
`test(e2e): cover complete campaign lifecycle`

---

## T21 — Document research and engineering decisions

Priority: High

### Objective
Show that architectural and technical choices were deliberate.

### Implementation
Create:

- `docs/DECISIONS.md`
- `docs/RESEARCH.md`

Document:
- Why the chosen LLM was selected.
- Why plain Python orchestration was selected.
- Why a multi-agent framework was not necessary for this MVP.
- Why structured schemas are used.
- Why mock publishing is appropriate.
- Why the initial optimizer is rule-based.
- What current research or tools informed the design.
- What you would change with more time.

### Expected outcome
A defensible technical approach note.

### Tests / verification
- Every major architecture choice has a rationale.
- Sources are linked.
- Adopted and rejected techniques are distinguished.
- Limitations are honestly stated.
- You can explain each decision without relying on AI-generated explanations.

### Git commit
`docs(research): document technical research and trade-offs`

---

## T22 — Finalize submission

Priority: Critical

### Objective
Package the project for evaluation.

### Implementation
Finalize:

1. README with setup and execution instructions.
2. Architecture diagram.
3. Benchmark table.
4. Research and approach note.
5. One-week bilingual calendar.
6. One complete Reel concept.
7. One-page brand identity.
8. Future production roadmap.
9. Three-to-five-minute demo video.

### Expected outcome
A reproducible GitHub repository and complete challenge submission.

### Tests / verification
- Clone the repository into a clean environment.
- Follow the README from scratch.
- Run the complete demonstration.
- Verify all required deliverables exist.
- Verify no secrets or private credentials are present.
- Verify the demo shows the feedback loop, not only generated captions.

### Git commit
`docs(release): finalize challenge submission and demo materials`

---

# 5. Final MVP acceptance checklist

The MVP is complete only when all of the following work:

- [ ] Brand profile loads and validates.
- [ ] A campaign can be created.
- [ ] A weekly calendar can be generated.
- [ ] A bilingual post can be generated.
- [ ] A complete Reel concept can be generated.
- [ ] Deterministic validation works.
- [ ] LLM evaluation works.
- [ ] Revision is bounded.
- [ ] Human approval is mandatory.
- [ ] Mock publishing works.
- [ ] Publishing status is persisted.
- [ ] Synthetic engagement metrics can be loaded.
- [ ] Analytics calculations are tested.
- [ ] Optimization recommendations are generated.
- [ ] A subsequent campaign uses those recommendations.
- [ ] Benchmark results are reproducible.
- [ ] README and demo are complete.

# 6. Suggested final Git history

The following is an example of the kind of meaningful commit history to aim for. Actual commit messages should describe the changes you really made.

1. `docs(requirements): define MVP scope and acceptance criteria`
2. `docs(architecture): define components and system workflow`
3. `chore(setup): initialize project structure`
4. `feat(schemas): define core application data contracts`
5. `feat(brand): define Insta Bay brand identity`
6. `feat(llm): add reusable Gemini client`
7. `feat(planner): generate weekly content calendars`
8. `feat(generator): generate bilingual Instagram content`
9. `feat(validation): add deterministic content validation`
10. `feat(evaluator): implement LLM-based content evaluation`
11. `feat(generator): add bounded revision workflow`
12. `feat(storage): add SQLite persistence`
13. `feat(approval): implement human approval`
14. `feat(publishing): add mock publisher`
15. `feat(analytics): add synthetic engagement data`
16. `feat(analytics): calculate performance metrics`
17. `feat(optimizer): add campaign optimization`
18. `feat(ui): add campaign review dashboard`
19. `feat(benchmarks): add reproducible evaluation`
20. `test(e2e): cover complete workflow`
21. `docs(research): document architecture and trade-offs`
22. `docs(release): finalize challenge submission`

# 7. Working agreement

For each task:

1. Read its objective.
2. Understand the concepts involved.
3. Make your own implementation decision.
4. Write the smallest implementation that satisfies the requirements.
5. Run the tests.
6. Inspect the code and test results.
7. Document any important decision.
8. Commit only after the task passes its acceptance criteria.

Do not move to the next task just because the code runs. Move when the task's expected behavior has been verified.