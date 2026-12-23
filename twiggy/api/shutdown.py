"""Stopping without cutting replies off: what happens between SIGTERM and the server's exit.

uvicorn answers SIGTERM by closing its port at once, and a Genie turn calls this server's own
/mcp, so every running turn would fail there. `let_turns_finish` therefore takes the signal
first: new messages are refused, running turns get up to SHUTDOWN_SECONDS while the server
still answers, and then uvicorn gets the signal and stops as usual. Turns that are still
running after that are stored as interrupted. A second SIGTERM skips the wait, and Ctrl-C
(SIGINT) never waits.

SHUTDOWN_SECONDS is longer than placing an order may take, and shorter than the 30 seconds
hosts usually allow between SIGTERM and killing the process.
"""

import asyncio
import logging
import signal
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from types import FrameType
from typing import Any

from twiggy.genie.agent import finish_running

logger = logging.getLogger(__name__)

SHUTDOWN_SECONDS = 24.0


class Shutdown:
    def __init__(self) -> None:
        self.stopping = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server_handler: Callable[[int, FrameType | None], Any] | None = None
        self._waiting: asyncio.Task[None] | None = None

    @property
    def should_exit(self) -> bool:
        """Whether uvicorn is stopping. sse-starlette ends open streams when it is, and looks
        for this on whatever SIGTERM's handler belongs to: `_on_sigterm`, once installed."""
        server = getattr(self._server_handler, "__self__", None)
        return bool(getattr(server, "should_exit", False))

    @asynccontextmanager
    async def let_turns_finish(self) -> AsyncIterator[None]:
        """Around the app's life. Does nothing about signals outside a server's main thread."""
        handler = signal.getsignal(signal.SIGTERM)
        if threading.current_thread() is threading.main_thread() and callable(handler):
            self._loop = asyncio.get_running_loop()
            self._server_handler = handler
            signal.signal(signal.SIGTERM, self._on_sigterm)
        try:
            yield
        finally:
            self.stopping = True
            await finish_running(0)

    def _on_sigterm(self, _signal: int, _frame: FrameType | None) -> None:
        if self.stopping:
            self._stop_server()
            return
        self.stopping = True
        assert self._loop is not None
        self._loop.call_soon_threadsafe(self._start_waiting)

    def _start_waiting(self) -> None:
        self._waiting = asyncio.create_task(self._wait_then_stop())

    async def _wait_then_stop(self) -> None:
        logger.info("stopping: running turns have %.0f s to finish", SHUTDOWN_SECONDS)
        try:
            await finish_running(SHUTDOWN_SECONDS)
        finally:
            self._stop_server()

    def _stop_server(self) -> None:
        """Hand the signal to uvicorn, as if it had just come in. Once only."""
        handler, self._server_handler = self._server_handler, None
        if handler is not None:
            signal.signal(signal.SIGTERM, handler)
            signal.raise_signal(signal.SIGTERM)
