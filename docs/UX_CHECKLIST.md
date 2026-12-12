# UX Acceptance Checklist

| Criterion | Status | Notes |
|---|---|---|
| New user can go from empty DB to published dry-run post using only on-screen buttons | PASS | Verified via `/` -> `/campaigns/new` -> `/jobs/{id}` -> `/campaigns/{id}/review` -> `/content/{id}` Approve -> `/campaigns/{id}/publish` |
| Every page shows step indicator, status line, and visible next action | PASS | `base.html`: stepper tabs inside a campaign, compact loop stepper in the sidebar elsewhere; environment pills in the top bar |
| One interactive accent (`#0b63ce`) on a navy shell, plus semantic status colors; zero CSS `transition`, `animation`, or `@keyframes` | PASS | Verified by `test_css_has_no_animations_or_transitions` |
| Arabic renders right-to-left (`dir="rtl" lang="ar"`) at >= 18px | PASS | `.arabic-block` uses `font-size: 18px; direction: rtl; text-align: right;` |
| Starting generation never blocks; closing/reopening tab shows job still running | PASS | `POST /campaigns/new` returns 303 to `/jobs/{id}` immediately; state lives in SQLite |
| Every error shows a readable message and next step | PASS | `.callout-bad` banners + dedicated 404/500 `error.html` |
| Review item page shows one IG preview with an AR/EN toggle (CSS only), verdict strip, judge score bars, storyboard timeline, checks, and a sticky Approve bar | PASS | Verified in `test_review_queue_item_and_job_partial_polish` |
| Technical details (hashes, tokens, raw JSON) are collapsed by default | PASS | `<details class="card">` used for Meta panel, History panel, Job technical details, and Activity JSON |
| Mobile layout usable at 375px wide without page-level horizontal scroll | PASS | `@media (max-width: 720px)` stacks columns and wraps wide tables in `.table-wrap` |
| Works with JavaScript disabled for all reads and form posts | PASS | Standard HTML `<form method="post">` + Post/Redirect/Get; HTMX is used only for `/jobs/{id}/partial` polling |
| Step bar links point to the campaign being viewed; every step reachable | PASS | `tests/integration/test_ui_loop.py::test_step_bar_links_follow_the_viewed_campaign` |
| Full loop (create → approve → publish → measure → improve → next campaign) using only buttons | PASS | `tests/integration/test_ui_loop.py::test_full_loop_through_html` |
| Invalid content cannot be approved from any entry point | PASS | `test_cannot_approve_content_that_fails_blocking_checks` (HTML, bulk, API 409) |
| Empty states guide to the previous step (Results before publish, Improve before results) | PASS | Same loop test |
| Dashboard shows cross-campaign winners with their numbers, optimizer before/after, and charts with table views | PASS | `test_dashboard_charts_and_campaign_delete` |
| Campaign delete is two-step (confirm page lists what is removed), blocked while generating, audited | PASS | Same test (GET never deletes; POST without confirmation redirects) |
| Sidebar navigation collapses to a pure-HTML menu on narrow screens; long tables scroll inside their card | PASS | `.mobile-nav` (`<details>`) below 860 px; checked at 390 px |
