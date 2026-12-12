# Going Live with Instagram Graph API (`docs/GO_LIVE.md`)

This document describes how to switch Insta Bay from `MockInstagramPublisher` (dry-run mode) to `MetaGraphPublisher` using the official Instagram Platform API.

## 1. Account & App Prerequisites
1. **Instagram Professional Account:** Convert the Insta Bay Instagram account to a **Business** account.
2. **Linked Facebook Page:** Link the Instagram Business account to a dedicated Facebook Page.
3. **Meta Developer App:** Create an app in Meta for Developers with the **Instagram** / **Facebook Login for Business** product configured.
4. **Required Permissions:**
   - `instagram_basic`
   - `instagram_content_publish`
   - `instagram_manage_insights`
   - `pages_show_list` / `pages_read_engagement`
5. **App Mode & Review:** Development mode works for test accounts and app roles; Live mode requires Meta App Review and **Page Publishing Authorization** if publishing at scale.

## 2. Token Management
- Generate a **long-lived User/Page access token** (60-day expiry) and set up a scheduled token refresh before expiration.
- Store `META_ACCESS_TOKEN`, `IG_USER_ID`, `META_GRAPH_VERSION` (e.g., `v21.0`), and `PUBLISHING_MODE=live` in `.env` only. Never commit `.env`, never log tokens, and never render tokens in HTML or API responses.

## 3. Public Media Hosting Requirement
- The Instagram Graph API **does not accept local file paths**. `image_url` (Feed/Carousel) and `video_url` (Reels) must be publicly reachable HTTPS URLs (e.g., S3/CloudFront or GCS signed URLs) that Meta's servers can fetch during container creation.

## 4. Publishing Flow & Rate Limits
- **Single Feed Post:** `POST /{ig-user-id}/media` (`image_url`, `caption`) -> `POST /{ig-user-id}/media_publish` (`creation_id`).
- **Carousel:** Create child containers with `is_carousel_item=true`, create parent container with `media_type=CAROUSEL` and `children`, then `media_publish`.
- **Reels:** Create container with `media_type=REELS` and `video_url`, poll `GET /{container-id}?fields=status_code` until `FINISHED` (handling `IN_PROGRESS`, `ERROR`, `EXPIRED`), then `media_publish`.
- **Rate Limits:** Always query `GET /{ig-user-id}/content_publishing_limit?fields=quota_usage,config` at runtime rather than hardcoding 50 or 100, as Meta's 24-hour rolling cap varies by account tier.

## 5. Insights Ingestion (`MetaInsightsClient`)
- Queries `GET /{ig-media-id}/insights?metric=views,reach,saved,shares,likes,comments` (plus `ig_reels_avg_watch_time` for Reels).
- `views` is used rather than deprecated `impressions` / `plays`.
- `watch_through_rate` is derived (`avg_watch_seconds / declared_duration_seconds`), not a native Meta field.

## 6. What Is Stubbed in This Repository
- `MockInstagramPublisher` simulates container publishing locally without network calls.
- `SyntheticEngagementGenerator` simulates engagement metrics tagged `DataSourceType.SYNTHETIC` so the analytics and optimization loop can be demonstrated without a verified Business account.
