import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.routing import Route

from twiggy.api import auth as auth_routes
from twiggy.api import chat as chat_routes
from twiggy.api import eval as eval_routes
from twiggy.api import events as events_routes
from twiggy.api import groups as groups_routes
from twiggy.api import oauth as oauth_routes
from twiggy.api import v1 as v1_routes
from twiggy.api.cleanup import cleaning_up
from twiggy.api.deps import (
    ApiError,
    api_error_handler,
    genie_turn_allowed,
    get_clock,
    request_sessionmaker,
)
from twiggy.api.shutdown import Shutdown
from twiggy.api.web import mount_web_app
from twiggy.config import Settings, get_settings
from twiggy.genie.tracing import TraceFilter
from twiggy.mcp.server import MCP_PATH, build_mcp_app

REPO_ROOT = Path(__file__).resolve().parents[2]
# %(trace)s is the reference of the Genie turn a line belongs to, if any (TraceFilter).
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s%(trace)s: %(message)s"
HEALTH_DB_TIMEOUT_SECONDS = 5

logger = logging.getLogger(__name__)


def configure_logging(settings: Settings) -> None:
    """Timestamped, named log lines on stderr at LOG_LEVEL.

    Only when nothing has configured logging yet (a test runner or an embedding process
    keeps its own handlers); uvicorn's access and error loggers keep their own format.
    """
    handler = logging.StreamHandler()
    handler.addFilter(TraceFilter())
    logging.basicConfig(level=settings.LOG_LEVEL, format=LOG_FORMAT, handlers=[handler])
    logging.getLogger("twiggy").setLevel(settings.LOG_LEVEL)


def quiet_pydantic_ai() -> None:
    """No startup banner and no daily version check (a request to pydantic.dev) from the
    server's agent runs. setdefault, so a value already in the environment is kept."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")


async def _database_answers(request: Request) -> bool:
    try:
        async with asyncio.timeout(HEALTH_DB_TIMEOUT_SECONDS):
            async with request_sessionmaker(request)() as session:
                await session.execute(text("SELECT 1"))
    except Exception as e:  # any failure means "not healthy"; the reason goes to the log
        logger.warning("health check: database unreachable (%s)", type(e).__name__)
        return False
    return True


def default_web_dist() -> Path:
    """Where `npm run build` puts the web app: web/dist at the repository root."""
    return REPO_ROOT / "web" / "dist"


def create_app(sessionmaker: async_sessionmaker[AsyncSession] | None = None) -> FastAPI:
    """Build the app. `sessionmaker` defaults to the one for DATABASE_URL.

    Settings are read here, so a misconfigured deployment (see `Settings`) fails to start
    instead of failing its first request.
    """
    settings = get_settings()
    configure_logging(settings)
    quiet_pydantic_ai()
    mcp = build_mcp_app(sessionmaker)
    shutdown = Shutdown()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[Any]:
        # FastMCP's lifespan starts its session manager; without it /mcp cannot answer. Turns
        # call /mcp, so they end before it does.
        async with (
            mcp.lifespan(app) as state,
            cleaning_up(sessionmaker, get_clock()),
            shutdown.let_turns_finish(),
        ):
            yield state

    app = FastAPI(title="Twiggy", lifespan=lifespan)
    app.state.sessionmaker = sessionmaker
    app.state.shutdown = shutdown
    app.add_exception_handler(ApiError, api_error_handler)

    @app.get("/api/health")
    async def health(request: Request, db: bool = False) -> JSONResponse:
        """Liveness; with `?db=1` also readiness: 503 when the database does not answer.

        The plain check never touches the database, so a slow database start never gets
        the process restarted; point the host's health check at whichever it should act on.
        """
        if not db:
            return JSONResponse({"ok": True})
        up = await _database_answers(request)
        return JSONResponse({"ok": up, "db": up}, status_code=200 if up else 503)

    app.include_router(eval_routes.router)
    app.include_router(auth_routes.router)
    app.include_router(v1_routes.router)
    # A Genie turn can end in an order, so a token barred from ordering gets none.
    app.include_router(chat_routes.router, dependencies=[Depends(genie_turn_allowed)])
    app.include_router(chat_routes.chats_router)
    app.include_router(events_routes.router)
    app.include_router(groups_routes.router)
    # OAuth for connectors, with its /.well-known discovery documents.
    app.include_router(oauth_routes.router)
    # A route, not a mount: a mount at /mcp would redirect POST /mcp to /mcp/, and some
    # clients do not follow redirects on POST. First, so no route added later (a
    # catch-all for the web app, say) can shadow it.
    app.router.routes.insert(0, Route(MCP_PATH, endpoint=mcp.app))
    # Last, and only for requests no route took (see twiggy.api.web).
    dist = Path(settings.WEB_DIST_DIR) if settings.WEB_DIST_DIR else default_web_dist()
    if not mount_web_app(app, dist):
        logger.info("no web app build at %s; serving the API only", dist)
    return app
