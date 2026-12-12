"""
Production entry point: one process serves the API and the built frontend from the same origin.

    /api/...  -> the FastAPI app in main.py (the frontend calls VITE_API_BASE_URL=/api, as in dev)
    /...      -> frontend/dist (the React app); unknown paths get index.html so deep links such as
                 /documents or /reset-password?token=... load the app, which routes them itself.

Same origin means no CORS setup is needed. Run with:

    uvicorn serve:app --host 0.0.0.0 --port 8080 --proxy-headers --forwarded-allow-ips="*"

(the Dockerfile does). Development keeps using `uvicorn main:app` plus the Vite dev server.
"""
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

# Logs: the app's own loggers (app.*, main) at LOG_LEVEL (INFO by default: pool warm-up, cache hits,
# HR request actions...), third-party libraries at WARNING (httpx alone logs every outgoing request).
logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for _name in ("app", "main"):
    logging.getLogger(_name).setLevel(os.getenv("LOG_LEVEL", "INFO").upper())

# Production: don't publish the API's Swagger UI / OpenAPI schema under /api (main.py reads this).
# setdefault, so API_DOCS=true can still turn them on for a staging deploy.
os.environ.setdefault("API_DOCS", "false")
from main import app as api, lifespan as api_lifespan  # noqa: E402  (after API_DOCS is set)

STATIC_DIR = Path(os.getenv("FRONTEND_DIST", Path(__file__).resolve().parent / "frontend" / "dist"))


class SinglePageApp(StaticFiles):
    """Static files, with index.html for any path that isn't a file (client-side routes)."""

    async def get_response(self, path, scope):
        asset = path.replace("\\", "/").startswith("assets/")  # StaticFiles uses os separators
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as e:
            if e.status_code != 404:
                raise
            response = None
        if response is None or response.status_code == 404:
            # A missing asset (a hashed .js after a deploy) must stay a 404, not turn into HTML.
            if asset or Path(path).suffix:
                raise StarletteHTTPException(status_code=404)
            response = await super().get_response("index.html", scope)
        if asset:
            # Vite fingerprints these file names, so they can be cached for good.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            # index.html (also when served for "/") and other unhashed files: revalidate, so a
            # deploy's new index.html, pointing at new asset names, is picked up at once.
            response.headers["Cache-Control"] = "no-cache"
        return response


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Starlette doesn't run a mounted app's lifespan, so run the API's here (DB pool, workers).
    async with api_lifespan(api):
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/api", api)
if STATIC_DIR.is_dir():
    app.mount("/", SinglePageApp(directory=STATIC_DIR, html=True), name="frontend")
