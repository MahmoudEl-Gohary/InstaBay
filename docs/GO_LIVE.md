# Going Live with the Instagram Graph API

The app picks the publisher at startup (`build_publisher` in `app/services/marketing_service.py`):
`MetaGraphPublisher` only when `PUBLISHING_MODE=live` **and** `META_ACCESS_TOKEN` + `IG_USER_ID` are set; otherwise the dry-run `MockInstagramPublisher`. Both share `app/publishing/graph_plan.py`, so the request plan shown on the Publish page in dry run is exactly what live mode sends.

## 0. Switch-over checklist
```env
PUBLISHING_MODE=live
META_ACCESS_TOKEN=<long-lived token>
IG_USER_ID=<instagram business account id>
META_GRAPH_VERSION=v21.0          # bump to the current Graph version
PUBLIC_BASE_URL=https://insta.example.org   # only if you publish *uploaded* pool files (see §3)
```
Then fill the **Media pool** (`/media`) and choose media for each post on the Publish page (see §3).
Restart the app: the status bar shows **Publishing: LIVE**, every publish goes through a confirmation page, and Results reads Instagram Insights for live-published media instead of the simulator.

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

## 3. Media pool & public hosting
- Every post publishes with media a person picks from the **Media pool** (`/media`) on the Publish page (**Choose media**): Feed post = 1 JPEG image, Reel = 1 MP4/MOV video, Carousel = 2–10 images (the order you set is the slide order). Both adapters block publishing until a valid selection exists, and the selection is locked once the post is published.
- The Instagram Graph API **does not accept local file paths**: Meta's servers download each `image_url` / `video_url` during container creation.
  - **Add by URL (recommended):** paste a public HTTPS URL (S3/CloudFront, GCS, Cloudinary…). Works immediately.
  - **Local files (upload or folder scan):** files live in `MEDIA_DIR` and are served at `/media-files/<file>`. Drop many files into `MEDIA_DIR` (sub-folders become tags) and click **Scan folder** on the Media library page (API: `POST /api/media/scan`) to add them all; they are used in place, and removing one from the library never deletes the file. Live mode builds each URL from `PUBLIC_BASE_URL` and blocks publishing if it is unset.

### Exposing local files with a tunnel
```bash
winget install --id Cloudflare.cloudflared     # once (macOS: brew install cloudflared)
uv run python scripts/run_public.py            # tunnel + app; prints the public URL
```
The script starts a free, account-less Cloudflare *quick tunnel* to `127.0.0.1:8000`, then starts the app with `PUBLIC_BASE_URL` set to the `https://<random>.trycloudflare.com` address (as an environment variable, so it overrides `.env`; the address changes every run and is never written to disk). Already running ngrok or a named tunnel? `uv run python scripts/run_public.py --url https://your-tunnel.example`.

Then open **Settings → Test public URL**: it fetches a library file through the tunnel exactly as Instagram will.

**Only media is public.** Requests that arrive through a tunnel or proxy (detected from `X-Forwarded-For` / `Cf-Connecting-Ip` / a non-local `Host`) can only `GET /media-files/*`; everything else, including the console, API and docs, returns a bare 404, because the console has no login. Use the console locally at `http://127.0.0.1:8000`. `ALLOW_REMOTE_UI=true` lifts this guard; only do that behind your own authentication. Quick tunnels have no uptime guarantee, so use a CDN or a named tunnel for anything beyond testing.
- Changing a post's media does not reset its approval: the approval hash covers the copy, and media is picked as a separate step just before publishing.
- If Meta rejects a URL, Meta's own error message (e.g. *Media download has failed*) is shown on the Publish page.

## 4. Publishing Flow & Rate Limits
- **Single Feed Post:** `POST /{ig-user-id}/media` (`image_url`, `caption`) -> `POST /{ig-user-id}/media_publish` (`creation_id`).
- **Carousel:** Create child containers with `is_carousel_item=true`, create parent container with `media_type=CAROUSEL` and `children`, then `media_publish`.
- **Reels:** Create container with `media_type=REELS` and `video_url`, poll `GET /{container-id}?fields=status_code` until `FINISHED` (handling `IN_PROGRESS`, `ERROR`, `EXPIRED`), then `media_publish`.
- **Rate Limits:** Meta's current docs state 50 API-published posts per account per rolling 24 h (a carousel counts as one) and 400 containers per 24 h; older pages say 25 or 100. Live mode therefore queries `GET /{ig-user-id}/content_publishing_limit?fields=quota_usage,config` before each publish; dry run enforces `IG_DAILY_PUBLISH_LIMIT` (default 50) so the behaviour can be demonstrated.
- **Caption limits:** 2,200 characters for the combined caption (Arabic + English + hashtags) and 30 hashtags — checked by both adapters before any call.

## 5. Results source: live Insights or synthetic
The Results page offers two explicit actions (API: `POST /api/campaigns/{id}/metrics/ingest?source=live|synthetic|auto`):
- **Pull live Instagram Insights**: reads Insights for posts that were published live. Dry-run posts are skipped and reported.
- **Generate synthetic metrics**: runs every published post through the simulated audience.

Each post keeps metrics from one source at a time, so loading from the other source replaces that post's numbers and live and synthetic data are never double-counted.

### Insights ingestion (`MetaInsightsClient`)
- Queries `GET /{ig-media-id}/insights?metric=views,reach,saved,shares,likes,comments` (plus `ig_reels_avg_watch_time` for Reels).
- `views` is used rather than deprecated `impressions` / `plays`.
- `watch_through_rate` is derived (`avg_watch_seconds / declared_duration_seconds`), not a native Meta field.

## 6. What Is Stubbed in This Repository (and how it is swapped)
| Stub | Real counterpart | Swap |
|---|---|---|
| `MockInstagramPublisher` (records the Graph API request plan, enforces gates) | `MetaGraphPublisher` | env vars above |
| Simulated audience (`app/analytics/simulator.py`) | `MetaInsightsClient` | automatic for items published live |
| Scheduling: `scheduled_at` stored, publish is manual | scheduler worker that publishes approved items at `scheduled_at` | cron / APScheduler calling `publish_item` |
