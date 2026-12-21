"""GET /api/events: the caller's cart and recent orders, live, as server-sent events.

On connect the stream sends `event: cart` with the full `CartView` and `event: order`
with the `OrderView` of each order placed in the last six hours. Then, once a second,
it takes a snapshot (twiggy.core.events) and sends `cart` when the cart's version
changes and `order` when an order's status changes. A `: ping` comment goes out every
15 seconds so proxies keep the connection open, and as often the stream checks again who
is calling (the same session cookie or bearer token check as on connect, one indexed
lookup): a revoked token or a logged-out session ends it. After 280 seconds the stream
ends and the browser reconnects.

The route is long-lived, so it never holds a database session between checks: each
check opens a fresh, short session and closes it before anything is sent. A user may
have MAX_STREAMS_PER_USER streams open (a few tabs); one more is a 429. The count is
kept in this process, and a stream's slot is freed as soon as it ends, the client goes
away included.
"""

import asyncio
import json
import logging
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime

from fastapi import APIRouter, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sse_starlette import EventSourceResponse, ServerSentEvent
from starlette.background import BackgroundTask

from twiggy.api.deps import ApiError, ClockDep, UserDep, current_user, request_sessionmaker
from twiggy.core.events import LiveSnapshot, live_events
from twiggy.core.types import Ctx

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)

POLL_SECONDS = 1.0
STREAM_SECONDS = 280
PING_SECONDS = 15
MAX_STREAMS_PER_USER = 3
RETRY_AFTER_SECONDS = 5
STREAM_HEADERS = {"cache-control": "no-cache", "x-accel-buffering": "no"}

_open_streams: Counter[str] = Counter()


class _Slot:
    """One of a user's stream slots; `release` frees it once, however often it is called."""

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self.held = True
        _open_streams[user_id] += 1

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        _open_streams[self.user_id] -= 1
        if _open_streams[self.user_id] <= 0:
            del _open_streams[self.user_id]


def frame(name: str, data: object) -> bytes:
    """One named server-sent event; JSON escapes newlines, so the data is one line."""
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {name}\ndata: {body}\n\n".encode()


async def stream_events(
    maker: async_sessionmaker[AsyncSession],
    user_id: str,
    clock: Callable[[], datetime],
    *,
    poll_seconds: float = POLL_SECONDS,
    lifetime: float = STREAM_SECONDS,
    allowed: Callable[[], Awaitable[bool]] | None = None,
    recheck_seconds: float = PING_SECONDS,
) -> AsyncIterator[bytes]:
    """The stream's frames until `lifetime` seconds pass, `allowed` (asked every
    `recheck_seconds`) says no, or the client goes away (which cancels this at its next
    await)."""
    started = time.monotonic()
    deadline = started + lifetime
    next_check = started + recheck_seconds
    before: LiveSnapshot | None = None
    while True:
        if allowed is not None and time.monotonic() >= next_check:
            next_check = time.monotonic() + recheck_seconds
            try:
                still = await allowed()
            except Exception:
                logger.exception("live events auth check failed; ending the stream")
                return
            if not still:
                return
        now = clock()  # one instant per check, so the snapshot and the views agree
        try:
            async with maker() as session:
                ctx = Ctx(session=session, user_id=user_id, now=lambda at=now: at)
                before, events = await live_events(ctx, before)
        except Exception:
            # The client reconnects and starts over; the reason goes to the log.
            logger.exception("live events check failed; ending the stream")
            return
        for name, data in events:  # the session is closed before anything is sent
            yield frame(name, data)
        if time.monotonic() + poll_seconds >= deadline:
            return
        await asyncio.sleep(poll_seconds)


@router.get("/events")
async def events(request: Request, user_id: UserDep, clock: ClockDep) -> EventSourceResponse:
    if _open_streams[user_id] >= MAX_STREAMS_PER_USER:
        raise ApiError(
            429,
            "too_many_streams",
            f"At most {MAX_STREAMS_PER_USER} live connections at once. Close a tab and try again.",
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )
    slot = _Slot(user_id)

    async def still_allowed() -> bool:
        # The connect-time check again, on the same cookie or Authorization header.
        try:
            return await current_user(request, clock) == user_id
        except ApiError:
            return False

    async def body() -> AsyncIterator[bytes]:
        try:
            async for chunk in stream_events(
                request_sessionmaker(request), user_id, clock, allowed=still_allowed
            ):
                yield chunk
        finally:
            slot.release()

    # The generator's `finally` frees the slot when the stream ends or the client leaves;
    # the background task covers a response whose body never started (a HEAD request).
    return EventSourceResponse(
        body(),
        headers=STREAM_HEADERS,
        ping=PING_SECONDS,
        sep="\n",
        ping_message_factory=lambda: ServerSentEvent(comment="ping", sep="\n"),
        background=BackgroundTask(slot.release),
    )
