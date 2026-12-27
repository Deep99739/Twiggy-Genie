"""GET /api/events: the caller's cart and recent orders, live, as server-sent events.

On connect the stream sends `event: user` with the caller's `user_id`, so a page opened by
one account never takes in another's events after the browser's sign-in changed. Then
`event: cart` with the full `CartView` and `event: order` with the `OrderView` of each order
placed in the last six hours. After that it sleeps, reading nothing, until there is a reason
to look:

- `twiggy.core.live.notify`, called after every committed change to the user's cart, orders,
  profile or addresses, and after a logout or a revoked token;
- the time an order on the stream is due to change status, known from its stored schedule.

Each time it checks again who is calling (the same session cookie or bearer token check as
on connect), and ends if they are no longer allowed. Then it takes a snapshot
(twiggy.core.events) and sends `cart` when the cart's version changed and `order` when an
order's status did. With nothing happening an open stream makes no database queries, so the
database can go to sleep: the `: ping` comment that keeps proxies from closing the
connection, every 15 seconds, never touches it.

Where the app runs as several copies (LIVE_RECHECK_SECONDS), a stream also looks every few
seconds, as a change made in another copy does not wake it.

After LIVE_STREAM_SECONDS (15 minutes) the stream ends and the browser reconnects. A session
or token that expires while a stream is open is noticed there, or sooner if the stream wakes.

The route is long-lived, so it never holds a database session between checks: each
check opens a fresh, short session and closes it before anything is sent. A user may
have MAX_STREAMS_PER_USER streams open (a few tabs); one more ends the oldest, which may be a
page that is long gone, as not every host tells us so. The count is kept in this process.
"""

import json
import logging
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sse_starlette import EventSourceResponse, ServerSentEvent
from starlette.types import Receive, Scope, Send

from twiggy.api.deps import ApiError, ClockDep, UserDep, current_user, request_sessionmaker
from twiggy.config import get_settings
from twiggy.core.events import LiveSnapshot, live_events
from twiggy.core.live import Subscription, make_room, open_streams
from twiggy.core.types import Ctx

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)

PING_SECONDS = 15
STATUS_MARGIN_SECONDS = 0.05  # look just after a status is due, never a hair before
MAX_STREAMS_PER_USER = 3
# Those told to end count until they have: a client that reads nothing can hold one open.
MOST_STREAMS_UNCLOSED = 4 * MAX_STREAMS_PER_USER
SEND_TIMEOUT_SECONDS = 30
RETRY_AFTER_SECONDS = 5
USER_EVENT = "user"
STREAM_HEADERS = {"cache-control": "no-cache", "x-accel-buffering": "no"}


def frame(name: str, data: object) -> bytes:
    """One named server-sent event; JSON escapes newlines, so the data is one line."""
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {name}\ndata: {body}\n\n".encode()


def _seconds_until(at: datetime | None, now: datetime) -> float:
    """How long to sleep for a status due `at`; for ever if there is none."""
    if at is None:
        return math.inf
    return max((at - now).total_seconds(), 0) + STATUS_MARGIN_SECONDS


async def stream_events(
    maker: async_sessionmaker[AsyncSession],
    changes: Subscription,
    clock: Callable[[], datetime],
    *,
    lifetime: float,
    recheck: float = math.inf,
    allowed: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[bytes]:
    """What to send the user `changes` belongs to, one or more frames at a time, until
    `lifetime` seconds pass, `allowed` (asked before every read) says no, or the client
    goes away (which cancels this at its next await). It looks again after `recheck` seconds
    at the latest."""
    deadline = time.monotonic() + lifetime
    before: LiveSnapshot | None = None
    while True:
        first = before is None
        changes.clear()  # before the reads, so a change during them is not missed
        try:
            if allowed is not None and not await allowed():
                return
            now = clock()  # one instant per check, so the snapshot and the views agree
            async with maker() as session:
                ctx = Ctx(session=session, user_id=changes.user_id, now=lambda at=now: at)
                before, events = await live_events(ctx, before)
        except Exception:
            # The client reconnects and starts over; the reason goes to the log.
            logger.exception("live events check failed; ending the stream")
            return
        frames = [frame(name, data) for name, data in events]
        if first:
            frames.insert(0, frame(USER_EVENT, {"user_id": changes.user_id}))
        if frames:  # the session is closed before anything is sent
            # In one piece, so a page that starts over is never briefly without its orders.
            yield b"".join(frames)
        left = deadline - time.monotonic()
        await changes.wait(min(left, recheck, _seconds_until(before.next_change, clock())))
        if changes.ended or time.monotonic() >= deadline:
            return


class LiveResponse(EventSourceResponse):
    """A stream that gives up its place when the response is over, however it ends: finished,
    the client gone, or a client that stopped reading."""

    def __init__(self, body: AsyncIterator[bytes], changes: Subscription, **kwargs: Any) -> None:
        super().__init__(body, **kwargs)
        self._changes = changes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._changes.close()


@router.get("/events")
async def events(request: Request, user_id: UserDep, clock: ClockDep) -> EventSourceResponse:
    if open_streams(user_id) >= MOST_STREAMS_UNCLOSED:
        raise ApiError(
            429,
            "too_many_streams",
            "Too many live connections at once. Try again in a few seconds.",
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )
    make_room(user_id, MAX_STREAMS_PER_USER)
    changes = Subscription(user_id)  # also this stream's place, until it is closed

    async def still_allowed() -> bool:
        # The connect-time check again, on the same cookie or Authorization header.
        try:
            return await current_user(request, clock) == user_id
        except ApiError:
            return False

    settings = get_settings()

    body = stream_events(
        request_sessionmaker(request),
        changes,
        clock,
        lifetime=settings.LIVE_STREAM_SECONDS,
        recheck=settings.LIVE_RECHECK_SECONDS or math.inf,
        allowed=still_allowed,
    )
    return LiveResponse(
        body,
        changes,
        headers=STREAM_HEADERS,
        ping=PING_SECONDS,
        send_timeout=SEND_TIMEOUT_SECONDS,
        sep="\n",
        ping_message_factory=lambda: ServerSentEvent(comment="ping", sep="\n"),
    )
