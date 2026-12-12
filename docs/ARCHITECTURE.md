# System Architecture (`docs/ARCHITECTURE.md`)

## 1. Overview
The Insta Bay Marketing Engine is a single-process **FastAPI + Jinja2 + HTMX + SQLite** application wrapping modular Python domain packages under `app/`.

```
Browser (Jinja2 + HTMX, JS-optional) / JSON API (/api/*)
                 |
                 v
     app/web/routes_html.py  &  app/web/routes_api.py
                 |
                 v
     app/services/marketing_service.py  (Background Job Thread + Audit Log)
                 |
   +-------------+-------------+-------------+-------------+
   v             v             v             v             v
Brand        Planner &     Validator &   Approval      Publishers
Strategist   Generator     Evaluator     Manager       (Mock / MetaGraph)
(instabay    (Gemini /     (Regex +      (SHA-256      (PublisherAdapter)
 .json)      Offline)      1-5 Rubric)   Hash-Bound)
```

## 2. Key Components
- **`app/web/`**: Server-rendered Jinja2 templates (`app/web/templates/`), vendored `htmx.min.js`, plain CSS (`app/web/static/style.css`), HTML routes (`routes_html.py`), and mirrored JSON API (`routes_api.py`, OpenAPI at `/docs`).
- **`app/services/marketing_service.py`**: Coordinates non-blocking background generation jobs (`jobs` and `job_items` tables), cancellation, per-slot retries, stale-job recovery on startup, audit logging (`audit_log`), and hash-bound approvals.
- **`app/core/hashing.py`**: Computes canonical SHA-256 `content_hash` over captions, hashtags, CTA, and storyboard. Editing or regenerating an item invalidates prior approvals.
- **`app/publishing/`**: `PublisherAdapter` interface with `MockInstagramPublisher` (dry-run) and `MetaGraphPublisher` (official 3-step container + `content_publishing_limit` flow).
- **`app/analytics/`**: `SyntheticEngagementGenerator` (seeded, `DataSourceType.SYNTHETIC`), `MetaInsightsClient` (`DataSourceType.REAL`), and `AnalyticsEngine` (Pandas).
- **`app/optimizer/engine.py`**: Transparent rule-based optimizer with a 25% experimentation reserve.
