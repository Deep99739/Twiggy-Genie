"""Genie, driven the way the web app drives it: one message to `/api/chat`, one event stream.

The driver sends no chat id, so each fresh user has one conversation. `mock_turns` scripts
the server's models for a dry run or a test (the `x-genie-mock` header, one script per
turn); a server without ALLOW_MOCK_MODELS ignores it.
"""

import base64
import json
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from eval.drivers.base import TurnResult, mint_token
from eval.net import HttpFailure, send_patiently
from eval.user import TurnKind

# The server sends a comment every 15 s while a turn is quiet, so a minute of silence
# means the connection is dead, not that the model is slow.
TIMEOUT = httpx.Timeout(30, read=60)


def reply_text(events: Sequence[dict[str, Any]]) -> str:
    """The reply as the user is left with it: a `retract` takes back the text since the last
    other event (the model broke off, and answered again)."""
    kept: list[str] = []
    since = 0  # where the text after the last other event starts
    for event in events:
        if event["type"] == "text":
            kept.append(event["delta"])
        elif event["type"] == "retract":
            del kept[since:]
        else:
            since = len(kept)
    return "".join(kept)


class GenieDriver:
    name = "genie"

    def __init__(self, base_url: str, *, mock_turns: Sequence[dict[str, Any]] = ()) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=TIMEOUT)
        self._mock_turns = list(mock_turns)

    async def open(self, profile: dict[str, Any]) -> str:
        return await mint_token(self._http, profile)

    async def send(self, token: str, text: str) -> TurnResult:
        headers = {"authorization": f"Bearer {token}"}
        if self._mock_turns:
            script = json.dumps(self._mock_turns.pop(0)).encode()
            headers["x-genie-mock"] = base64.b64encode(script).decode()
        response = await send_patiently(
            self._http, "POST", "/api/chat", stream=True, json={"message": text}, headers=headers
        )
        # The clock starts at the request that was let through, not at the 429s before it.
        started = time.perf_counter() - response_seconds(response)
        try:
            if not response.is_success:
                raise HttpFailure(f"POST /api/chat: HTTP {response.status_code}")
            events: list[dict[str, Any]] = []
            ttft_ms = None
            async for event in read_events(response):
                if event["type"] == "text" and ttft_ms is None:
                    ttft_ms = _ms_since(started)
                events.append(event)
        finally:
            await response.aclose()
        return turn_from_events(text, events, ms=_ms_since(started), ttft_ms=ttft_ms)

    async def close(self, token: str) -> None:
        await self._http.aclose()


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def response_seconds(response: httpx.Response) -> float:
    """How long the response's headers took to arrive, as `send_patiently` timed it."""
    return float(response.extensions.get("eval_seconds", 0.0))


async def read_events(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """The stream's JSON events. Split on the blank line between events, by bytes: text may
    carry characters such as U+2028 that a line reader would take for a line end."""
    buffer = b""
    async for chunk in response.aiter_bytes():
        buffer += chunk
        *whole, buffer = buffer.split(b"\n\n")
        for event in whole:
            if event.startswith(b"data: "):  # else a keep-alive comment
                yield json.loads(event.removeprefix(b"data: "))


def turn_from_events(
    user_text: str, events: list[dict[str, Any]], *, ms: int, ttft_ms: int | None
) -> TurnResult:
    def last(kind: str) -> dict[str, Any] | None:
        return next((e for e in reversed(events) if e["type"] == kind), None)

    preview, usage, failed = last("preview"), last("usage"), last("error")
    error = str(failed["message"]) if failed else None
    if last("done") is None:
        error = error or "the stream ended before the turn did"
    kind: TurnKind = "text"
    if last("order"):
        kind = "order"
    elif preview:
        kind = "confirm_again" if preview["stage"] == "confirm_again" else "preview"
    elif last("clarify"):
        kind = "clarify"
    elif error:
        kind = "error"
    return TurnResult(
        kind=kind,
        user_text=user_text,
        text=reply_text(events),
        card=preview_card(preview["preview"]) if preview else None,
        tool_calls=sum(e["type"] == "tool_start" for e in events),
        ms=ms,
        ttft_ms=ttft_ms,
        usage=usage,
        error=error,
        trace=[e for e in events if e["type"] not in ("text", "done")],
    )


def preview_card(preview: dict[str, Any]) -> str:
    """What the preview card tells the user, in one line."""
    shown = preview["order_preview"]
    lines = ", ".join(f"{line['quantity']} x {line['name']}" for line in shown["lines"])
    return f"Order preview: {lines} from {shown['restaurant']['name']}, ₹{shown['bill']['total']}"
