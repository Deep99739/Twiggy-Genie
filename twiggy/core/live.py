"""Tells a user's open live streams (/api/events) that something of theirs changed.

`notify(user_id)` is called right after a change to that user's cart, orders, profile,
addresses or sign-ins is committed. It wakes each of their open streams, which then reads
the database once and sends what is new. A signal carries no data and does not queue up:
any number of them while a stream is busy means one more read.

The list of open streams lives in this process, so a change made by another process (a
second server, a script writing to the database) wakes nobody here; those streams catch up
when they next wake or reconnect. The app is deployed as one process, and Genie's own tool
calls come back to it through /mcp, so every change made in the app is seen.

Call it from the event loop, never from another thread. Nothing here touches the database.
"""

import asyncio

_open: dict[str, list["Subscription"]] = {}  # each user's, oldest first


class Subscription:
    """One open stream's place in the list, from creation until `close`."""

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self.ended = False  # told to stop: a newer stream needs its place
        self._changed = asyncio.Event()
        _open.setdefault(user_id, []).append(self)

    def clear(self) -> None:
        """Forget earlier signals. Call it before reading, never after: a change that lands
        during the read, or before `wait`, then still ends the wait."""
        self._changed.clear()

    async def wait(self, seconds: float) -> None:
        """Return at the first signal since `clear`, or after `seconds` without one. At once
        when the stream has been told to stop."""
        if self.ended:
            return
        try:
            async with asyncio.timeout(seconds):
                await self._changed.wait()
        except TimeoutError:
            pass

    def end(self) -> None:
        """Tell the stream to stop."""
        self.ended = True
        self._changed.set()

    def close(self) -> None:
        """Leave the list; harmless when called again."""
        streams = _open.get(self.user_id)
        if streams is None or self not in streams:
            return
        streams.remove(self)
        if not streams:
            del _open[self.user_id]


def open_streams(user_id: str) -> int:
    return len(_open.get(user_id, ()))


def make_room(user_id: str, most: int) -> None:
    """End the user's oldest streams until one more makes `most` at the most.

    The oldest, as they may well have nobody at the other end: not every host says when a
    browser has gone away.
    """
    streams = [stream for stream in _open.get(user_id, ()) if not stream.ended]
    for stream in streams[: max(0, len(streams) - most + 1)]:
        stream.end()


def notify(user_id: str) -> None:
    """Wake the user's open streams. Call it after the commit, or they read the old rows."""
    for stream in _open.get(user_id, ()):
        stream._changed.set()
