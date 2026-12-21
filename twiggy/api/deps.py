"""Request-scoped dependencies: the database session, the clock and the client address."""

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.config import get_settings
from twiggy.db.session import get_sessionmaker


def _sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    maker: async_sessionmaker[AsyncSession] | None = request.app.state.sessionmaker
    return maker if maker is not None else get_sessionmaker()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session and one transaction per request: commit on success, roll back on error."""
    async with _sessionmaker(request)() as session:
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise
        await session.commit()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def get_clock() -> Callable[[], datetime]:
    """The clock routes read the time from; tests override it."""
    return _utcnow


def client_ip(request: Request) -> str:
    """The caller's address, as seen by our outermost trusted proxy.

    Clients can put anything in `x-forwarded-for`, so only the entries our own proxies
    appended are trusted: with N trusted hops, the N-th entry from the right. With no
    trusted proxies (the default) the header is ignored and the socket address is used.
    """
    peer = request.client.host if request.client else "unknown"
    hops = get_settings().TRUSTED_PROXY_HOPS
    if hops <= 0:
        return peer
    header = request.headers.get("x-forwarded-for", "")
    entries = [e.strip() for e in header.split(",") if e.strip()]
    return entries[-hops] if len(entries) >= hops else peer


# "function" scope ends the dependency, and so commits, before the response is sent.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]
ClockDep = Annotated[Callable[[], datetime], Depends(get_clock)]
ClientIpDep = Annotated[str, Depends(client_ip)]
