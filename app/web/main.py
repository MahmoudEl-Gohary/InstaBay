"""FastAPI application entrypoint serving HTML pages and JSON API."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import PROJECT_ROOT, Settings, load_settings
from app.media.pool import MEDIA_ROUTE
from app.services.marketing_service import MarketingService
from app.web.routes_api import router as api_router
from app.web.routes_html import router as html_router
from app.web.routes_html import templates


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
