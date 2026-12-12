"""Entry point starting the Insta Bay FastAPI + Jinja2 + HTMX server."""

from __future__ import annotations

import uvicorn


def main() -> None:
    """Run the Uvicorn server for app.web.main:app."""
    uvicorn.run("app.web.main:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
