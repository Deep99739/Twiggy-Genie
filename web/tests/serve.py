"""Start the app for the Playwright UI tests: `uv run python web/tests/serve.py` from the repo root.

Migrates and seeds the test database (TEST_DATABASE_URL, read through the app's own
settings and never printed), clears its rate-limit counts so back-to-back runs can sign
up again, then replaces this process with uvicorn on UI_TEST_PORT. The server takes
scripted mock models only (ALLOW_MOCK_MODELS=1, no provider keys), makes no weather calls,
and moves orders at one simulated minute per second. Refuses to run against the app's own database.
"""

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.conftest import unsafe_test_database  # noqa: E402
from twiggy.config import get_settings  # noqa: E402
from twiggy.db.seed import seed_catalog  # noqa: E402
from twiggy.db.session import make_engine, make_sessionmaker  # noqa: E402

HOST = "127.0.0.1"
TEST_INTERNAL_SECRET = "ui-tests-internal-token-secret-0123456789"


def _migrate(url: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    config.attributes["skip_logging"] = True
    command.upgrade(config, "head")


async def _seed_and_reset(url: str) -> None:
    engine = make_engine(url)
    try:
        async with make_sessionmaker(engine)() as session:
            await seed_catalog(session)
            await session.execute(text("DELETE FROM rate_limits"))
            await session.commit()
    finally:
        await engine.dispose()


def main() -> None:
    settings = get_settings()
    url = settings.TEST_DATABASE_URL
    if reason := unsafe_test_database(url, settings.DATABASE_URL):
        sys.exit(reason)
    _migrate(url)
    asyncio.run(_seed_and_reset(url))

    port = os.environ.get("UI_TEST_PORT", "8770")
    env = {
        **os.environ,
        "ENV": "test",
        "DATABASE_URL": url,
        "APP_URL": f"http://{HOST}:{port}",
        # Genie's loopback to this server's own /mcp (it defaults to port 8000).
        "INTERNAL_MCP_URL": f"http://{HOST}:{port}",
        "INTERNAL_TOKEN_SECRET": TEST_INTERNAL_SECRET,
        "ALLOW_MOCK_MODELS": "1",
        "ORDER_SIM_SECONDS_PER_MINUTE": "1",
        # No weather lookups: suggestions go by the time of day, with no outside call.
        "WEATHER_ENABLED": "false",
        # Empty, so they override any keys in .env: the server cannot reach a provider.
        "GROQ_API_KEYS": "",
        "GEMINI_API_KEYS": "",
        "PYTHONUNBUFFERED": "1",
    }
    args = [
        sys.executable,
        "-m",
        "uvicorn",
        "--factory",
        "twiggy.api.app:create_app",
        "--host",
        HOST,
        "--port",
        port,
        "--log-level",
        "warning",
    ]
    os.chdir(ROOT)
    os.execve(sys.executable, args, env)


if __name__ == "__main__":
    main()
