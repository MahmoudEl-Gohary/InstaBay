# Research & SOTA Grounding (T21)

## Techniques Explored & Adopted
1. **LLM-as-a-Judge with Explicit Rubrics**
   - *Reference*: Zheng et al. (2023), *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena* (arXiv:2306.05685).
   - *Adopted*: 6-dimension 1–5 scoring rubric with explicit per-dimension explanations and a configurable pass threshold (`3.5`).
   - *Mitigation*: Combined with deterministic pre-checks so subjective LLM scoring never overrides hard brand constraints.

2. **Bounded Self-Refinement (Reflexion / Self-Refine Pattern)**
   - *Reference*: Madaan et al. (2023), *Self-Refine: Iterative Refinement with Self-Feedback* (arXiv:2303.17651).
   - *Adopted*: Structured feedback from validator + evaluator is fed back to the generator, strictly bounded to `max_revisions = 1` before human escalation.
   - *Rejected*: Unbounded autonomous loops, which inflate latency/cost without guaranteed convergence.

3. **Human-in-the-Loop (HITL) Gatekeeping**
   - *Adopted*: Mandatory `ApprovalManager` decoupled from evaluation and independently verified by `PublisherAdapter` before any external action.

4. **Culturally Adapted Bilingual Generation (Transcreation vs. Translation)**
   - *Adopted*: Brand guidelines and prompt templates explicitly instruct natural Arabic (warm Egyptian/MSA hospitality register) and editorial English as parallel adaptations rather than literal translations.

## Techniques Rejected for MVP
- **Vector RAG over Large Brand Corpora**: Insta Bay's brand identity is compact (~3 KB JSON), so injecting the full validated `BrandIdentity` directly into prompts avoids retrieval noise and extra infrastructure.
- **Multi-Agent Debate Swarms**: Unnecessary token overhead for a linear creative-and-review pipeline.
