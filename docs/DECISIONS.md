# Engineering Decisions & Trade-offs

| # | Decision | Why | Trade-off accepted |
|---|---|---|---|
| 1 | **Gemini 3.5 Flash-Lite** generates; **Gemini 3.5 Flash** judges | Free tier, native JSON mode, solid Arabic; a different judge model limits self-preference bias | Judge free tier is ~5 RPM → ~10–20 s per asset wall clock |
| 2 | Plain-Python workflow, no agent framework | Known DAG with a human gate; deterministic control, cheap to test | No visual graph editor / built-in tracing |
| 3 | **Slot mix decided in code**, ideas by LLM | LLMs are unreliable at quotas; makes optimizer changes take effect exactly | Planner can't "decide" to break the mix even when it would be clever |
| 4 | Deterministic validator before the judge | Banned claims / limits are binary; saves judge quota | Regex-level checks can miss paraphrased claims (the judge's `critical_issue` covers them) |
| 5 | Max 1 automatic revision | Self-refinement gains flatten fast; quota matters | Some items reach the human with judge notes attached |
| 6 | Approval bound to SHA-256 content hash, re-verified by publishers | Any edit after approval voids it — no stale approvals | Re-approval needed after trivial edits |
| 7 | Cannot approve content failing blocking checks | Human gate shouldn't be able to wave through a banned claim | Reviewer must edit/regenerate first |
| 8 | Dry-run publisher records the exact Graph API calls | Demonstrates real flow & limits without an app review | Media URLs are placeholders until hosted assets exist |
| 9 | Simulated audience reacts to content, hidden from optimizer | Gives the loop a world to learn from; reproducible | Uplift is simulated, not Instagram traffic (labelled everywhere) |
| 10 | Bounded optimizer with floors instead of a pure bandit | Brand consistency is part of the objective; explainable | Benchmarked: bandit learns faster but drops pillars |
| 11 | Full brand JSON in context, no RAG | ~4 KB spec; retrieval adds noise | Revisit when there's a corpus of past winners |
| 12 | SQLite + background thread | Zero-ops, enough for one brand | Not multi-worker; swap to Postgres + a queue for multi-tenant |
| 13 | Offline demo mode kept | Tests and demos run with no key, at $0 | Offline copy is template-based and never scored |
