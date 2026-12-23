"""What one reply did, kept with its turn: enough to look into a failure from the reference
the user was shown, and no more.

A `Trace` holds the turn's reference (`tw_` and ten characters) and, as the turn runs, one
entry per model call and per tool call. It never holds what anybody said, a tool's arguments,
a key or a token: the words are in the chat row already. `python -m twiggy.trace` prints it.

The reference also goes to the MCP server with every request the turn makes (`TRACE_HEADER`)
and into every log line written during the turn (`TraceFilter`).
"""

import logging
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

TRACE_HEADER = "X-Twiggy-Trace"
TRACE_ID_PREFIX = "tw_"
UNKNOWN_TOOL = "unknown_tool"

_current: ContextVar[str | None] = ContextVar("genie_trace_id", default=None)


def new_trace_id() -> str:
    return TRACE_ID_PREFIX + secrets.token_urlsafe(8)[:10]


def ms_since(started: float) -> int:
    """Whole milliseconds since `started`, a `time.perf_counter()`."""
    return max(0, round((time.perf_counter() - started) * 1000))


class Trace:
    def __init__(self, trace_id: str) -> None:
        self.id = trace_id
        self.started = time.perf_counter()
        self.failure: str | None = None  # the kind only, never a message
        self.model_calls: list[dict[str, Any]] = []  # filled by twiggy.genie.models
        self.tool_calls: list[dict[str, Any]] = []
        self.tools: frozenset[str] = frozenset()  # every tool the server has

    def tool(self, name: str, ms: int, code: str) -> None:
        """One tool call: `code` is "ok", the tool's error code, or why it gave no answer. The
        name of a tool that does not exist is the model's own words, so it is not kept."""
        known = name if name in self.tools else UNKNOWN_TOOL
        self.tool_calls.append({"name": known, "ms": ms, "code": code})

    def as_json(self) -> dict[str, Any]:
        return {
            "ms": ms_since(self.started),
            "failure": self.failure,
            "model_calls": list(self.model_calls),
            "tool_calls": list(self.tool_calls),
        }


@contextmanager
def log_as(trace_id: str) -> Iterator[None]:
    """Every log line written in this block, tasks it starts included, carries `trace_id`."""
    token = _current.set(trace_id)
    try:
        yield
    finally:
        _current.reset(token)


class TraceFilter(logging.Filter):
    """Gives each log record `trace`: " [tw_…]" during a turn, else nothing."""

    def filter(self, record: logging.LogRecord) -> bool:
        trace_id = _current.get()
        record.trace = f" [{trace_id}]" if trace_id else ""
        return True
