from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.api import eval as eval_routes


def create_app(sessionmaker: async_sessionmaker[AsyncSession] | None = None) -> FastAPI:
    """Build the app. `sessionmaker` defaults to the one for DATABASE_URL."""
    app = FastAPI(title="Twiggy")
    app.state.sessionmaker = sessionmaker

    @app.get("/api/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(eval_routes.router)
    return app
