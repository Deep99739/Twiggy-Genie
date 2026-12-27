"""The in-process notifier that wakes a user's open live streams."""

import asyncio
import time

from twiggy.core.live import Subscription, _open, make_room, notify, open_streams


async def _wakes(changes: Subscription, *, within: float = 0.05) -> bool:
    """Whether `wait` ends before `within` seconds are up."""
    started = time.monotonic()
    await changes.wait(within)
    return time.monotonic() - started < within


async def test_notify_wakes_every_stream_of_that_user_only() -> None:
    a, b, other = Subscription("usr_1"), Subscription("usr_1"), Subscription("usr_2")
    try:
        notify("usr_1")
        assert await _wakes(a) and await _wakes(b)
        assert not await _wakes(other)
    finally:
        for changes in (a, b, other):
            changes.close()


async def test_many_signals_are_one_wake() -> None:
    changes = Subscription("usr_1")
    try:
        for _ in range(100):
            notify("usr_1")
        assert await _wakes(changes)
        changes.clear()
        assert not await _wakes(changes)
    finally:
        changes.close()


async def test_a_signal_wakes_a_wait_already_under_way() -> None:
    changes = Subscription("usr_1")
    try:
        waiting = asyncio.create_task(_wakes(changes, within=5))
        await asyncio.sleep(0.01)
        notify("usr_1")
        assert await waiting
    finally:
        changes.close()


async def test_closing_leaves_nothing_behind() -> None:
    a, b = Subscription("usr_1"), Subscription("usr_1")
    assert open_streams("usr_1") == 2
    a.close()
    a.close()  # harmless
    assert open_streams("usr_1") == 1
    b.close()
    assert open_streams("usr_1") == 0 and "usr_1" not in _open
    notify("usr_1")  # nobody is listening
    assert "usr_1" not in _open


async def test_making_room_ends_the_oldest_and_only_as_many_as_needed() -> None:
    a, b, c = (Subscription("usr_1") for _ in range(3))
    other = Subscription("usr_2")
    try:
        make_room("usr_1", 4)
        assert not (a.ended or b.ended or c.ended)
        make_room("usr_1", 3)
        assert a.ended and not (b.ended or c.ended or other.ended)
        make_room("usr_1", 3)  # `a` is on its way out: it is not counted again
        assert not b.ended
        a.clear()
        assert await _wakes(a)  # an ended stream never waits
    finally:
        for changes in (a, b, c, other):
            changes.close()
