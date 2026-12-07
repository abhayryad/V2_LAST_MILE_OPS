"""MPOS Collection: the /api endpoints plus the built React frontend (mpos-frontend/).

The one-portal server is app.main (V2 Dispatch + MPOS together); it uses the pieces below:

    npm --prefix mpos-frontend install && npm --prefix mpos-frontend run build   (after frontend changes)
    python -m uvicorn app.main:app --port 8010                                    -> http://localhost:8010

`python -m uvicorn mpos.main:app --port 8028` still runs MPOS on its own.
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from .api import device_api, routers
from .config import settings

log = logging.getLogger("mpos")


@asynccontextmanager
async def lifespan(_app):
    """mPOS switches into memory and phone check-ins out to Snowflake - only when Snowflake is set
    up in .env, so the rest of the portal also runs without it (phones then get 503)."""
    if not (settings.sf_account and settings.sf_user):
        log.warning("SNOWFLAKE_ACCOUNT / SNOWFLAKE_USER not set: MPOS logins and mPOS devices are off")
        yield
        return
    stops = device_api.start()
    try:
        yield
    finally:
        device_api.stop(stops)


def include_routes(app: FastAPI) -> None:
    for router in routers:
        app.include_router(router)


class FrontendFiles(StaticFiles):
    """index.html is always revalidated so a rebuild reaches every browser;
    hashed files under assets/ never change and can be cached for a year."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path.replace("\\", "/").startswith("assets/"):  # Windows passes assets\...
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


def mount_frontend(app: FastAPI) -> None:
    """Serve the built portal at /. Call last, so every API route takes precedence."""
    if settings.frontend_dist.is_dir():
        app.mount("/", FrontendFiles(directory=settings.frontend_dist, html=True), name="frontend")
    else:
        @app.get("/", include_in_schema=False)
        def frontend_missing():
            return Response("Portal not built. Run:  npm --prefix mpos-frontend install && "
                            "npm --prefix mpos-frontend run build",
                            media_type="text/plain", status_code=503)


app = FastAPI(title="MPOS Collection", lifespan=lifespan)
include_routes(app)
mount_frontend(app)
