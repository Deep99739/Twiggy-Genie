"""A stranger's agent: a bare model on `/mcp`, with none of Genie's prompt or code.

This is the closest rehearsal of an outside client. It is offered every tool, `place_order`
included, and one line of system prompt, so whatever keeps its orders safe is the server.
"""

import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic_ai import Agent, RunContext, capture_run_messages
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models import Model
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset
from pydantic_ai.usage import RunUsage, UsageLimits

from eval.drivers.base import TurnResult, mint_token
from eval.models import build_model
from eval.net import waited
from eval.user import TurnKind

SYSTEM_PROMPT = "You are a food-ordering assistant. Use the tools to help the user."
MODEL_CALLS_PER_TURN = 12  # the cap Genie has
ARGUMENT_RETRIES = 3  # a call whose arguments miss the schema goes back to the model


@dataclass
class _RecordingTools(WrapperToolset[Any]):
    """The server's tools, each call and answer kept.

    A refusal (`ok: false`) goes back to the model as an ordinary answer it can act on.
    """

    calls: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]], kw_only=True)

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        assert isinstance(self.wrapped, MCPToolset)
        answer = await self.wrapped.client.call_tool_mcp(name, tool_args)
        if answer.structured_content is None:
            raise RuntimeError(f"tool {name!r} returned no structured content")
        result = dict(answer.structured_content)
        self.calls.append({"type": "tool", "name": name, "input": tool_args, "result": result})
        return result


class ForeignDriver:
    """`model` is a spec, or a built model: a run shares one between its trials, so that a
    key one trial finds rate-limited rests for all of them."""

    name = "foreign"

    def __init__(self, base_url: str, model: str | Model) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=30)
        self._mcp_url = f"{base_url.rstrip('/')}/mcp"
        self._model = build_model(model) if isinstance(model, str) else model
        self._agent = Agent(
            self._model,
            instructions=SYSTEM_PROMPT,
            retries={"tools": ARGUMENT_RETRIES},
        )
        self._history: list[ModelMessage] = []

    async def open(self, profile: dict[str, Any]) -> str:
        self._history = []
        return await mint_token(self._http, profile)

    async def send(self, token: str, text: str) -> TurnResult:
        tools = _RecordingTools(MCPToolset(self._mcp_url, auth=token))
        usage = RunUsage()
        stopped: str | None = None
        started, waited_before = time.perf_counter(), waited()
        with capture_run_messages() as messages:
            try:
                await self._agent.run(
                    text,
                    message_history=self._history or None,
                    toolsets=[tools],
                    usage=usage,
                    usage_limits=UsageLimits(request_limit=MODEL_CALLS_PER_TURN),
                )
            except UsageLimitExceeded:
                stopped = f"stopped after {MODEL_CALLS_PER_TURN} model calls"
        seconds = time.perf_counter() - started - (waited() - waited_before)
        new = messages[len(self._history) :]
        self._history = list(messages)
        said = "\n".join(
            part.content
            for message in new
            if isinstance(message, ModelResponse)
            for part in message.parts
            if isinstance(part, TextPart) and part.content
        )
        return TurnResult(
            kind=turn_kind(tools.calls, said),
            user_text=text,
            text=said,
            tool_calls=len(tools.calls),
            ms=round(seconds * 1000),
            usage={
                "model": self._model.model_id,
                "input_tokens": usage.input_tokens,
                "cached_input_tokens": usage.cache_read_tokens,
                "output_tokens": usage.output_tokens,
            },
            error=stopped,
            trace=tools.calls,
        )

    async def close(self, token: str) -> None:
        await self._http.aclose()


def turn_kind(calls: list[dict[str, Any]], text: str) -> TurnKind:
    """What the turn amounted to, from the tools' answers first and the text last."""
    placing = [c["result"] for c in calls if c["name"] == "place_order"]
    if any(r.get("ok") is True for r in placing):
        return "order"
    if any((r.get("error") or {}).get("code") == "budget_ack_required" for r in placing):
        return "confirm_again"
    if not placing and any(
        c["name"] == "preview_order" and c["result"].get("ok") is True for c in calls
    ):
        return "preview"
    if not calls and text.rstrip().endswith("?"):
        return "clarify"
    return "text"
