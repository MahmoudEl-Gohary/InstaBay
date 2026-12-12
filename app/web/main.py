"""FastAPI application entrypoint serving HTML pages and JSON API."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import PROJECT_ROOT, Settings, load_settings
from app.media.pool import MEDIA_ROUTE
from app.services.marketing_service import MarketingService
from app.web.routes_api import router as api_router
from app.web.routes_html import router as html_router
from app.web.routes_html import templates


SERVED_BY_HEADER = "X-Served-By"
SERVED_BY_VALUE = "instabay"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}
_FORWARDING_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip", "cf-connecting-ip")


def is_remote_request(request: Request) -> bool:
    """True when a request came through a tunnel / reverse proxy or addresses a non-local host name.

    Tunnels (cloudflared, ngrok) connect to the app from 127.0.0.1, so the client address alone can't
    tell them apart from the local browser; the forwarding headers and public Host they add can.
    """
    if any(h in request.headers for h in _FORWARDING_HEADERS):
        return True
    return (request.url.hostname or "").strip("[]").lower() not in _LOCAL_HOSTS


def create_app(settings: Settings | None = None, service: MarketingService | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or load_settings()
    svc = service or MarketingService(settings=cfg)

    application = FastAPI(
        title="Insta Bay Marketing Engine",
        version="0.2.0",
        description="Bilingual Instagram marketing pipeline with human approval and audit trail.",
    )
    application.state.settings = cfg
    application.state.service = svc

    static_dir = PROJECT_ROOT / "app" / "web" / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    application.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    # Uploaded pool media. Meta fetches these via PUBLIC_BASE_URL + /media-files/<file> when publishing live.
    media_dir = svc.settings.media_dir
    media_dir.mkdir(parents=True, exist_ok=True)
    application.mount(MEDIA_ROUTE, StaticFiles(directory=str(media_dir)), name="media-files")

    application.include_router(api_router)
    application.include_router(html_router)

    @application.middleware("http")
    async def remote_access_guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Publicly, expose only media files: the console has no login (ALLOW_REMOTE_UI=true lifts this)."""
        if not svc.settings.allow_remote_ui and is_remote_request(request):
            media_get = request.method in ("GET", "HEAD") and request.url.path.startswith(MEDIA_ROUTE + "/")
            if not media_get:
                return PlainTextResponse("Not found", status_code=404, headers={SERVED_BY_HEADER: SERVED_BY_VALUE})
            response = await call_next(request)
            if response.status_code >= 400:  # never render the app's HTML error page to the outside
                return PlainTextResponse(
                    "Not found", status_code=response.status_code, headers={SERVED_BY_HEADER: SERVED_BY_VALUE}
                )
        else:
            response = await call_next(request)
        response.headers[SERVED_BY_HEADER] = SERVED_BY_VALUE
        return response

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> HTMLResponse:
        if request.url.path.startswith("/api/"):
            return HTMLResponse(
                content=f'{{"detail": "{exc.detail}"}}',
                status_code=exc.status_code,
                media_type="application/json",
            )
        return templates.TemplateResponse(
            request,
            "error.html",
            {
                "request": request,
                "current_step": 0,
                "status_code": exc.status_code,
                "message": str(exc.detail),
            },
            status_code=exc.status_code,
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> HTMLResponse:
        svc.repo.log_audit("system", "unhandled_error", "http", request.url.path, {"error": str(exc)[:300]})
        if request.url.path.startswith("/api/"):
            return HTMLResponse(
                content='{"detail": "Internal server error"}',
                status_code=500,
                media_type="application/json",
            )
        return templates.TemplateResponse(
            request,
            "error.html",
            {
                "request": request,
                "current_step": 0,
                "status_code": 500,
                "message": "An unexpected error occurred. Check the activity log for details.",
            },
            status_code=500,
        )

    return application


app = create_app()
