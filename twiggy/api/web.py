"""Serve the built web app (web/dist) next to the API.

Hashed bundles under /assets are cached for a year; every other path that is not a file
gets index.html, uncached, so the browser always picks up a new build and the client-side
router handles the URL. Nothing is served in place of /api, /mcp, /.well-known or /oauth:
the fallback lives in the 404 handler, so it only runs when no route matched, and paths
under those prefixes keep the API's own JSON 404 (and a wrong method on a real route
keeps its 405).
"""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

ASSETS_CACHE = "public, max-age=31536000, immutable"
INDEX_CACHE = "no-cache"
# /.well-known and /oauth: OAuth discovery and endpoints. An unknown one must be a JSON
# 404, never the app's index.html, or a client would try to parse HTML as metadata.
RESERVED_PREFIXES = ("/api", "/mcp", "/assets", "/.well-known", "/oauth")
SPA_METHODS = frozenset({"GET", "HEAD"})
INDEX_HEADERS = {
    "Cache-Control": INDEX_CACHE,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}


def _reserved(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in RESERVED_PREFIXES)


class _HashedAssets(StaticFiles):
    """/assets: Vite puts a content hash in every file name, so they never change."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = ASSETS_CACHE
        return response


def _root_file(dist: Path, path: str) -> Path | None:
    """A file at the top of the build (favicon.svg, say), or None. Only the top level, only
    plain names, and only a file that resolves inside `dist`: a symlink out of the build is
    never followed."""
    name = path.lstrip("/")
    if not name or "/" in name or name.startswith("."):
        return None
    candidate = dist / name
    if not candidate.is_file():
        return None
    try:
        candidate.resolve().relative_to(dist.resolve())
    except ValueError:
        return None
    return candidate


def mount_web_app(app: FastAPI, dist: Path) -> bool:
    """Serve `dist` if it holds a build; returns whether it did. Call after the routes."""
    index = dist / "index.html"
    if not index.is_file():
        return False
    if (dist / "assets").is_dir():
        app.mount("/assets", _HashedAssets(directory=dist / "assets"), name="assets")

    async def not_found(request: Request, exc: Exception) -> Response:
        assert isinstance(exc, StarletteHTTPException)
        path = request.url.path
        if exc.status_code != 404 or request.method not in SPA_METHODS or _reserved(path):
            return await http_exception_handler(request, exc)
        if (file := _root_file(dist, path)) is not None:
            return FileResponse(file)
        if "." in path.rsplit("/", 1)[-1]:  # a missing file, not an app route
            return await http_exception_handler(request, exc)
        return FileResponse(index, media_type="text/html", headers=INDEX_HEADERS)

    app.add_exception_handler(StarletteHTTPException, not_found)
    return True
