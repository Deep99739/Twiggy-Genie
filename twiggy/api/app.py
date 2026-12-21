from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.routing import Route

from twiggy.api import auth as auth_routes
from twiggy.api import eval as eval_routes
from twiggy.api import v1 as v1_routes
from twiggy.api.deps import ApiError, api_error_handler
from twiggy.mcp.server import MCP_PATH, build_mcp_app


def create_app(sessionmaker: async_sessionmaker[AsyncSession] | None = None) -> FastAPI:
    """Build the app. `sessionmaker` defaults to the one for DATABASE_URL."""
    mcp = build_mcp_app(sessionmaker)
    # FastMCP's lifespan starts its session manager; without it /mcp cannot answer.
    app = FastAPI(title="Twiggy", lifespan=mcp.lifespan)
    app.state.sessionmaker = sessionmaker
    app.add_exception_handler(ApiError, api_error_handler)

    @app.get("/api/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(eval_routes.router)
    app.include_router(auth_routes.router)
    app.include_router(v1_routes.router)
    # A route, not a mount: a mount at /mcp would redirect POST /mcp to /mcp/, and some
    # clients do not follow redirects on POST. First, so no route added later (a
    # catch-all for the web app, say) can shadow it.
    app.router.routes.insert(0, Route(MCP_PATH, endpoint=mcp.app))
    return app
