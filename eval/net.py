"""Talking to a rate-limited server: wait out a 429, and never blame the agent for it.

Free tiers and per-IP limits answer 429 with a Retry-After. `send_patiently` waits that
long and tries again, a few times, before the failure counts. Time spent waiting is noted
on the current `TimeLimit`, which moves its deadline by as much, and drivers leave it out
of a turn's latency: a trial is judged on the agent's time, not on the queue's.
"""

import asyncio
import contextlib
import os
import re
import time
from collections.abc import AsyncIterator
from contextvars import ContextVar
from typing import Any

import httpx

MAX_ATTEMPTS = 5
DEFAULT_WAIT_SECONDS = 10.0
MAX_WAIT_SECONDS = 120.0
MAX_ERROR_CHARS = 500
KEY_VARIABLES = ("GEMINI_API_KEYS", "GROQ_API_KEYS")
_SECRETS = re.compile(r"\b(?:tw[gi]_|AIza|gsk_)[\w.-]+")


class HttpFailure(Exception):
    """The server answered with an error status."""


class TimeLimit:
    """A deadline that waiting for a rate limit does not use up."""

    def __init__(self, timeout: asyncio.Timeout) -> None:
        self._timeout = timeout
        self._started = time.perf_counter()
        self.waited = 0.0  # seconds spent waiting for rate limits

    @property
    def expired(self) -> bool:
        return self._timeout.expired()

    def note_wait(self, seconds: float) -> None:
        self.waited += seconds
        when = self._timeout.when()
        if when is not None and not self.expired:
            self._timeout.reschedule(when + seconds)

    def elapsed_ms(self) -> int:
        """Time since the start, waits left out."""
        return max(0, round((time.perf_counter() - self._started - self.waited) * 1000))


_current: ContextVar[TimeLimit | None] = ContextVar("eval_time_limit", default=None)


@contextlib.asynccontextmanager
async def time_limit(seconds: float) -> AsyncIterator[TimeLimit]:
    """TimeoutError once `seconds` pass, not counting time in `wait_out`."""
    async with asyncio.timeout(seconds) as timeout:
        limit = TimeLimit(timeout)
        token = _current.set(limit)
        try:
            yield limit
        finally:
            _current.reset(token)


def waited() -> float:
    """Seconds the current trial has spent waiting for rate limits."""
    limit = _current.get()
    return limit.waited if limit is not None else 0.0


async def wait_out(seconds: float | None) -> None:
    """Sleep for what a 429 asked (bounded), outside the current time limit."""
    seconds = DEFAULT_WAIT_SECONDS if seconds is None else seconds
    seconds = min(max(seconds, 0.0), MAX_WAIT_SECONDS)
    limit = _current.get()
    if limit is not None:
        limit.note_wait(seconds)
    await asyncio.sleep(seconds)


def retry_after(headers: httpx.Headers) -> float | None:
    try:
        return float(headers["retry-after"])
    except (KeyError, ValueError):
        return None


async def send_patiently(
    http: httpx.AsyncClient, method: str, url: str, *, stream: bool = False, **kwargs: Any
) -> httpx.Response:
    """The first answer that is not a 429, or the last 429 after MAX_ATTEMPTS.

    With `stream`, the body is unread and the caller closes the response. The response's
    `eval_seconds` extension is how long this last request took to be answered.
    """
    for attempt in range(1, MAX_ATTEMPTS + 1):
        started = time.perf_counter()
        response = await http.send(http.build_request(method, url, **kwargs), stream=stream)
        response.extensions["eval_seconds"] = time.perf_counter() - started
        if response.status_code != 429 or attempt == MAX_ATTEMPTS:
            return response
        await response.aclose()
        await wait_out(retry_after(response.headers))
    raise AssertionError("unreachable")


async def get_json(http: httpx.AsyncClient, url: str, token: str) -> dict[str, Any]:
    r = await send_patiently(http, "GET", url, headers={"authorization": f"Bearer {token}"})
    return checked(r)


def checked(r: httpx.Response) -> dict[str, Any]:
    """The JSON body of a read response; HttpFailure if the status is an error."""
    if not r.is_success:
        raise HttpFailure(f"{r.request.method} {r.request.url.path}: HTTP {r.status_code}")
    return r.json()


def describe_error(error: BaseException) -> str:
    """`Type: message`, short, and with anything that looks like a key or token removed."""
    text = f"{type(error).__name__}: {error}"
    for name in KEY_VARIABLES:
        for key in os.environ.get(name, "").split(","):
            if key.strip():
                text = text.replace(key.strip(), "[key]")
    return _SECRETS.sub("[key]", text)[:MAX_ERROR_CHARS]
