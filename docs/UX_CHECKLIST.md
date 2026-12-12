# UX Acceptance Checklist

| Criterion | Status | Notes |
|---|---|---|
| New user can go from empty DB to published dry-run post using only on-screen buttons | PASS | Verified via `/` -> `/campaigns/new` -> `/jobs/{id}` -> `/campaigns/{id}/review` -> `/content/{id}` Approve -> `/campaigns/{id}/publish` |
| Every page shows step indicator, status line, and visible next action | PASS | Rendered in `app/web/templates/base.html` across all pages |
| One accent color (`#0052cc`) plus semantic status colors; zero CSS `transition`, `animation`, or `@keyframes` | PASS | Verified by `test_css_has_no_animations_or_transitions` |
| Arabic renders right-to-left (`dir="rtl" lang="ar"`) at >= 18px | PASS | `.arabic-block` uses `font-size: 18px; direction: rtl; text-align: right;` |
| Starting generation never blocks; closing/reopening tab shows job still running | PASS | `POST /campaigns/new` returns 303 to `/jobs/{id}` immediately; state lives in SQLite |
| Every error shows a readable message and next step | PASS | `.callout-bad` banners + dedicated 404/500 `error.html` |
| Review item page shows captions, verdict strip, IG previews, storyboard, checks, and sticky Approve bar without tabs | PASS | Verified in `test_review_queue_item_and_job_partial_polish` |
| Technical details (hashes, tokens, raw JSON) are collapsed by default | PASS | `<details class="card">` used for Meta panel, History panel, Job technical details, and Activity JSON |
| Mobile layout usable at 375px wide without page-level horizontal scroll | PASS | `@media (max-width: 720px)` stacks columns and wraps wide tables in `.table-wrap` |
| Works with JavaScript disabled for all reads and form posts | PASS | Standard HTML `<form method="post">` + Post/Redirect/Get; HTMX is used only for `/jobs/{id}/partial` polling |
