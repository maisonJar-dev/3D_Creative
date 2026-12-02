from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from studio.api.routes import router
from studio.api.studio import Studio, build_studio
from studio.config import get_settings

NO_UI = """<!doctype html><title>3D Creative</title><body style="font-family:system-ui,sans-serif;
background:#f5f5f7;color:#1d1d1f;padding:3rem"><h1>3D Creative API is running</h1><p>The web UI
is not built yet. Run <code>make web</code> (or <code>./install.sh</code>) and reload.</p>
<p>API docs: <a style="color:#0071e3" href="/docs">/docs</a></p></body>"""


def create_app(studio: Studio | None = None) -> FastAPI:
    settings = get_settings()
    studio = studio or build_studio(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if studio.terminals:
            studio.terminals.close_all()

    app = FastAPI(title="3D Creative", lifespan=lifespan)
    app.state.studio = studio
    app.include_router(router)
    if (settings.web_dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=settings.web_dist, html=True), name="web")
    else:

        @app.get("/", include_in_schema=False)
        def no_ui() -> HTMLResponse:
            return HTMLResponse(NO_UI)

    return app
