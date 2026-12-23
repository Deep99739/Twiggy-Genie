"""Genie's connection to Twiggy: the app's own /mcp, over Streamable HTTP, as one user.

`connect_twiggy` loops back to `{INTERNAL_MCP_URL}/mcp` (this server on 127.0.0.1, not
the public APP_URL) like any other MCP client. Every HTTP
request carries a fresh `twi_` internal token for the user (signed with
INTERNAL_TOKEN_SECRET, valid for minutes), so a long turn never outlives its token and the
server's BearerGuard checks the user on each call.

The model gets `toolset`, which filters `place_order` and `cancel_order` out on the client
side: the model is never offered them and cannot call them, whatever the prompt says.
Placing an order is the server's job once the user has confirmed, through `call`, which
reaches any tool and returns its envelope as is (failures included).

With a `Trace`, every request names it (TRACE_HEADER), so what the server records of a call
can be matched to the turn that made it, and every call is noted in it.
"""

import time
from collections.abc import AsyncIterator, Callable, Generator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx2
from pydantic_ai import RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset

from twiggy.config import get_settings
from twiggy.core.tokens import mint_internal_token
from twiggy.genie.tracing import TRACE_HEADER, Trace, ms_since

MODEL_HIDDEN_TOOLS = frozenset({"place_order", "cancel_order"})
MCP_PATH = "/mcp"


class InternalTokenAuth(httpx2.Auth):
    """Signs each request with a new internal token for `user_id`, minted at `now()`."""

    def __init__(self, user_id: str, now: Callable[[], datetime]) -> None:
        self._user_id = user_id
        self._now = now

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, httpx2.Response]:
        token = mint_internal_token(self._user_id, self._now())
        request.headers["Authorization"] = f"Bearer {token}"
        yield request


def model_may_see(_ctx: RunContext[Any], tool: ToolDefinition) -> bool:
    return tool.name not in MODEL_HIDDEN_TOOLS


@dataclass(frozen=True)
class TwiggyConnection:
    """An open MCP session for one user: the model's toolset and the server-side caller."""

    toolset: AbstractToolset[Any]
    tool_names: list[str]  # what the model can see
    _mcp: MCPToolset[Any] = field(repr=False)
    _trace: Trace | None = field(default=None, repr=False)

    async def call(self, name: str, /, **args: Any) -> dict[str, Any]:
        """Call any Twiggy tool and return its envelope (`ok` false on failure)."""
        started = time.perf_counter()
        code = "no_answer"
        try:
            result = await self._mcp.client.call_tool_mcp(name, args)
            if result.structured_content is None:
                raise RuntimeError(f"Twiggy tool {name!r} returned no structured content")
            envelope = dict(result.structured_content)
            code = _result_code(envelope)
            return envelope
        finally:
            if self._trace is not None:
                self._trace.tool(name, ms_since(started), code)


def _result_code(envelope: dict[str, Any]) -> str:
    if envelope.get("ok") is True:
        return "ok"
    return str((envelope.get("error") or {}).get("code") or "error")


def mcp_url() -> str:
    """This server's own /mcp, over the loopback INTERNAL_MCP_URL."""
    base = get_settings().INTERNAL_MCP_URL or ""
    return base.rstrip("/") + MCP_PATH


@asynccontextmanager
async def connect_twiggy(
    user_id: str, now: Callable[[], datetime], trace: Trace | None = None
) -> AsyncIterator[TwiggyConnection]:
    """`async with connect_twiggy(user_id, clock) as tw:` an MCP session as `user_id`.

    Raises at once if INTERNAL_TOKEN_SECRET is not set, and when the server refuses the
    user (one that does not exist, say).
    """
    mint_internal_token(user_id, now())  # fail before connecting if there is no secret
    mcp: MCPToolset[Any] = MCPToolset(
        mcp_url(),
        id="twiggy",
        auth=InternalTokenAuth(user_id, now),
        headers={TRACE_HEADER: trace.id} if trace is not None else None,
    )
    async with mcp:
        names = [tool.name for tool in await mcp.list_tools()]
        if trace is not None:
            trace.tools = frozenset(names)
        yield TwiggyConnection(
            toolset=mcp.filtered(model_may_see),
            tool_names=[name for name in names if name not in MODEL_HIDDEN_TOOLS],
            _mcp=mcp,
            _trace=trace,
        )
