import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import URL, Connection, MetaData, make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock
from twiggy.api.app import create_app
from twiggy.api.deps import get_clock
from twiggy.config import get_settings
from twiggy.core.cart import add_to_cart
from twiggy.core.quotes import PreviewResult, preview_order
from twiggy.core.types import Ctx
from twiggy.core.users import create_eval_user
from twiggy.db.models import Base
from twiggy.db.seed import seed_catalog
from twiggy.db.session import make_engine, make_sessionmaker

ROOT = Path(__file__).resolve().parent.parent

# Reference data loaded once per run; everything else is wiped after each test.
KEEP_TABLES = {"restaurants", "dishes"}


LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
ALLOW_REMOTE_TEST_DB = "TWIGGY_ALLOW_REMOTE_TEST_DB"


def unsafe_test_database(test_url: str, app_url: str, allow_remote: bool = False) -> str | None:
    """Why the suite must not drop `test_url`, or None if it may.

    The suite drops every table in TEST_DATABASE_URL. It refuses when that is the app's own
    DATABASE_URL, or (unless explicitly allowed) a database on another machine. The reason
    names the settings only; URLs can carry passwords.
    """
    test, app = make_url(test_url), make_url(app_url)

    def where(url: URL) -> tuple[str, int, str | None]:
        host = url.host or "localhost"  # no host: the local unix socket
        return ("localhost" if host in LOCAL_HOSTS else host, url.port or 5432, url.database)

    if where(test) == where(app):
        return "TEST_DATABASE_URL names the same database as DATABASE_URL; refusing to drop it."
    if not allow_remote and (test.host or "localhost") not in LOCAL_HOSTS:
        return (
            "TEST_DATABASE_URL is not on localhost; refusing to drop it. Set "
            f"{ALLOW_REMOTE_TEST_DB}=1 if that database really is a disposable test database."
        )
    return None


def _drop_everything(conn: Connection) -> None:
    # Reflect rather than use Base.metadata so stale tables and alembic_version go too.
    metadata = MetaData()
    metadata.reflect(conn)
    metadata.drop_all(conn)


def _upgrade_head(url: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    config.attributes["skip_logging"] = True
    command.upgrade(config, "head")


# Services the suite must never reach: every model test uses fake keys and a fake
# transport, and no test looks up the real weather. A request to one of these from this
# process fails the test instead.
PROVIDER_HOSTS = frozenset(
    {"api.groq.com", "generativelanguage.googleapis.com", "api.open-meteo.com"}
)


class ProviderCallRefused(RuntimeError):
    pass


@pytest.fixture(autouse=True, scope="session")
def _no_model_provider_calls() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        for transport_cls in (httpx.AsyncHTTPTransport, httpx2.AsyncHTTPTransport):
            original = transport_cls.handle_async_request

            async def guarded(self: Any, request: Any, _original: Any = original) -> Any:
                if request.url.host in PROVIDER_HOSTS:
                    raise ProviderCallRefused(f"tests must not call {request.url.host}")
                return await _original(self, request)

            patch.setattr(transport_cls, "handle_async_request", guarded)
        yield


@pytest.fixture(autouse=True, scope="session")
def _no_weather_lookups() -> Iterator[None]:
    """WEATHER_ENABLED=false for the whole run: no in-process test reaches the weather service."""
    previous = os.environ.get("WEATHER_ENABLED")
    os.environ["WEATHER_ENABLED"] = "false"
    get_settings.cache_clear()
    yield
    if previous is None:
        os.environ.pop("WEATHER_ENABLED", None)
    else:
        os.environ["WEATHER_ENABLED"] = previous
    get_settings.cache_clear()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def sessionmaker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    settings = get_settings()
    url = settings.TEST_DATABASE_URL
    allow_remote = os.environ.get(ALLOW_REMOTE_TEST_DB) == "1"
    if reason := unsafe_test_database(url, settings.DATABASE_URL, allow_remote):
        pytest.exit(reason, returncode=pytest.ExitCode.USAGE_ERROR)
    engine = make_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(_drop_everything)
    # env.py drives its own event loop, so run Alembic off this one.
    await asyncio.to_thread(_upgrade_head, url)
    maker = make_sessionmaker(engine)
    async with maker() as session:
        await seed_catalog(session)
        await session.commit()
    yield maker
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _truncate_after_db_tests(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """After any test that touches the database (directly or via `db`), wipe user data.

    Autouse fixtures set up first and tear down last, so every session the test
    opened is closed by the time this runs. Tests without the database skip it.
    """
    yield
    if "sessionmaker" not in request.fixturenames:
        return
    # Already set up for this test; fetching it here does not create anything.
    sessionmaker: async_sessionmaker[AsyncSession] = request.getfixturevalue("sessionmaker")
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name not in KEEP_TABLES)
    async with sessionmaker() as session:
        await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        await session.commit()


@pytest_asyncio.fixture
async def db(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with sessionmaker() as session:
        yield session


@pytest.fixture
def clock() -> Clock:
    return Clock(datetime(2026, 12, 21, 10, 0, tzinfo=UTC))


MakeUser = Callable[..., Awaitable[Ctx]]


@pytest.fixture
def make_user(db: AsyncSession, clock: Clock) -> MakeUser:
    """Factory: `ctx = await make_user(diet="veg", allergens=["peanut"], ...)`.

    Creates a fresh eval user on the test session (uncommitted) and returns its Ctx.
    """

    async def _make(
        *,
        diet: str = "nonveg",
        allergens: list[str] | None = None,
        city: str = "Bengaluru",
        budget: int | None = None,
    ) -> Ctx:
        raw = {"diet": diet, "allergens": allergens or [], "city": city, "budget": budget}
        user = await create_eval_user(db, raw, clock.now())
        return Ctx(session=db, user_id=user.user_id, now=clock.now)

    return _make


@pytest_asyncio.fixture
async def veg(make_user: MakeUser) -> Ctx:
    return await make_user(diet="veg", allergens=["peanut"], city="Bengaluru")


@pytest_asyncio.fixture
async def previewed(veg: Ctx) -> PreviewResult:
    """`veg` with one D0001 (₹343, R001 Bengaluru) in the cart and a fresh preview."""
    await add_to_cart(veg, dish_id="D0001")
    return await preview_order(veg)


@dataclass(frozen=True)
class CommittedPreview:
    user_id: str
    confirmation_id: str


@pytest_asyncio.fixture
async def committed_preview(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> CommittedPreview:
    """Like `previewed`, but committed, so separate sessions can see it."""
    async with sessionmaker() as s:
        raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
        user_id = (await create_eval_user(s, raw, clock.now())).user_id
        ctx = Ctx(session=s, user_id=user_id, now=clock.now)
        await add_to_cart(ctx, dish_id="D0001")
        p = await preview_order(ctx)
        await s.commit()
    return CommittedPreview(user_id=user_id, confirmation_id=p.confirmation_id)


@pytest_asyncio.fixture
async def big_cart(make_user: MakeUser) -> tuple[Ctx, str, int]:
    """A user with no budget and a previewed cart above ₹2,000: (ctx, confirmation id, total)."""
    ctx = await make_user(diet="veg", allergens=["peanut"])
    await add_to_cart(ctx, dish_id="D0001", quantity=6)  # 6 × 343 = 2058
    p = await preview_order(ctx)
    assert p.acknowledgment_reasons == ["above_2000"]
    return ctx, p.confirmation_id, p.order_preview.bill.total


@pytest_asyncio.fixture
async def client(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> AsyncIterator[AsyncClient]:
    """HTTP client on the real app, wired to the test database and the test clock."""
    app = create_app(sessionmaker=sessionmaker)
    app.dependency_overrides[get_clock] = lambda: clock.now
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def internal_secret(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Configure INTERNAL_TOKEN_SECRET for one test."""
    secret = "test-internal-secret"
    monkeypatch.setenv("INTERNAL_TOKEN_SECRET", secret)
    get_settings.cache_clear()
    yield secret
    get_settings.cache_clear()


@pytest.fixture
def trusted_hops(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """Run one test as if behind a single reverse proxy (TRUSTED_PROXY_HOPS=1)."""
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    get_settings.cache_clear()
    yield 1
    get_settings.cache_clear()
