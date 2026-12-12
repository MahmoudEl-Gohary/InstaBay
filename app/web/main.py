"""FastAPI application entrypoint serving HTML pages and JSON API."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import PROJECT_ROOT, Settings, load_settings
from app.services.marketing_service import MarketingService
from app.web.routes_api import router as api_router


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

    application.include_router(api_router)

    @application.get("/", response_class=HTMLResponse, include_in_schema=False)
    def root_placeholder() -> str:
        return "<h1>Insta Bay Marketing Engine</h1><p>API ready at <a href='/docs'>/docs</a>.</p>"

    return application


app = create_app()
