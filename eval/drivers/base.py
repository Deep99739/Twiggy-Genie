"""What the trial loop needs from an agent, whichever agent it is."""

from typing import Any, Protocol

import httpx
from pydantic import BaseModel

from eval.net import checked, send_patiently
from eval.user import TurnKind


class TurnResult(BaseModel):
    kind: TurnKind
    user_text: str
    text: str = ""  # what the agent said
    card: str | None = None  # what the app showed beside the text (an order preview)
    tool_calls: int = 0
    ms: int = 0  # as the user waited; time spent waiting out rate limits left out
    ttft_ms: int | None = None  # to the first piece of text
    # model, input_tokens (cached ones included), cached_input_tokens, output_tokens
    usage: dict[str, Any] | None = None
    error: str | None = None
    trace: list[dict[str, Any]] = []  # what happened, for the transcript only


class Driver(Protocol):
    name: str

    async def open(self, profile: dict[str, Any]) -> str:
        """A bearer token for a fresh user with this profile."""
        ...

    async def send(self, token: str, text: str) -> TurnResult:
        """One user message and everything the agent did about it."""
        ...

    async def close(self, token: str) -> None: ...


async def mint_token(http: httpx.AsyncClient, profile: dict[str, Any]) -> str:
    """A fresh eval user, waiting out the endpoint's per-IP limit."""
    r = await send_patiently(http, "POST", "/api/eval/token", json=profile)
    return checked(r)["token"]
