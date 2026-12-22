"""The models the harness itself calls: the foreign agent's and the judge's.

A model is named `provider:model` with provider `google` or `groq`, as in the server's own
settings. Keys come from the environment only (GEMINI_API_KEYS, GROQ_API_KEYS, each a
comma-separated pool). A key that answers 429 rests for as long as the provider asks while
the others carry on; when all of them are resting the call waits, a few times, before it
fails. A key the provider rejects is dropped. Keys never appear in a message or a repr.
"""

import math
import os
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx
import httpx2
from groq import AsyncGroq
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.groq import GroqModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.groq import GroqProvider
from pydantic_ai.settings import ModelSettings

from eval.net import MAX_WAIT_SECONDS, wait_out

KEY_VARIABLES = {"google": "GEMINI_API_KEYS", "groq": "GROQ_API_KEYS"}
DEFAULT_REST_SECONDS = 60.0
MAX_WAITS = 4  # per model call, each at most MAX_WAIT_SECONDS
OUTAGE_WAIT_SECONDS = 5  # after an HTTP 5xx or a garbled answer; doubles each time
GARBLED_CODES = ("json_validate_failed", "output_parse_failed", "tool_use_failed")


class RotatingModel(WrapperModel):
    """One model behind several API keys: the same request, on the next key that is free."""

    def __init__(
        self, models: Sequence[Model], *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        super().__init__(models[0])
        self._models = list(models)
        self._free_at = [0.0] * len(models)
        self._next = 0
        self._clock = clock

    def _take(self) -> int | None:
        """The next free key in turn, or None if every key is resting."""
        now = self._clock()
        for step in range(len(self._models)):
            slot = (self._next + step) % len(self._models)
            if self._free_at[slot] <= now:
                self._next = (slot + 1) % len(self._models)
                return slot
        return None

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        waits = outages = 0
        while True:
            slot = self._take()
            if slot is None:
                seconds = min(self._free_at) - self._clock()
                if waits == MAX_WAITS or seconds > MAX_WAIT_SECONDS:
                    raise RuntimeError(
                        f"all {len(self._models)} API keys for {self.model_name} are "
                        "rate-limited or rejected"
                    )
                waits += 1
                await wait_out(seconds)
                continue
            try:
                return await self._models[slot].request(
                    messages, model_settings, model_request_parameters
                )
            except ModelHTTPError as error:
                passing = error.status_code >= 500 or _is_garbled(error)
                if passing and outages < MAX_WAITS:
                    outages += 1
                    await wait_out(OUTAGE_WAIT_SECONDS * 2 ** (outages - 1))
                    continue
                rest = _rest_seconds(error)
                if rest is None:
                    raise
                self._free_at[slot] = self._clock() + rest


def _is_garbled(error: ModelHTTPError) -> bool:
    """Groq's 400 for an answer of its own model's that it cannot parse."""
    details: Any = error.body.get("error") if isinstance(error.body, dict) else None
    code = details.get("code") if isinstance(details, dict) else None
    return error.status_code == 400 and code in GARBLED_CODES


def _rest_seconds(error: ModelHTTPError) -> float | None:
    """How long the key sits out after `error`; None if the error is not about the key."""
    if error.status_code == 429:
        asked = error.retry_after
        if asked is None:
            asked = _gemini_retry_delay(error.body)
        return DEFAULT_REST_SECONDS if asked is None else max(asked, 1.0)
    if error.status_code in (401, 403) or "API_KEY_INVALID" in str(error.body):
        return math.inf
    return None


def _gemini_retry_delay(body: object) -> float | None:
    """Gemini's `RetryInfo.retryDelay` ("41s"), which it sends in the body, not a header."""
    try:
        details: Any = body["error"]["details"]  # pyright: ignore[reportIndexIssue]
        return next(float(d["retryDelay"].removesuffix("s")) for d in details if "retryDelay" in d)
    except (KeyError, TypeError, ValueError, StopIteration):
        return None


def build_model(
    spec: str, *, transport: httpx.AsyncBaseTransport | httpx2.AsyncBaseTransport | None = None
) -> Model:
    """The model `spec` names, on every key its provider has in the environment.

    ValueError for a spec it cannot read or a provider with no keys, so a run stops before
    its first trial. `transport` replaces the network (tests).
    """
    provider, _, name = spec.partition(":")
    if provider not in KEY_VARIABLES or not name:
        raise ValueError(f"model {spec!r} is not google:<model> or groq:<model>")
    variable = KEY_VARIABLES[provider]
    keys = [key.strip() for key in os.environ.get(variable, "").split(",") if key.strip()]
    if not keys:
        raise ValueError(f"{variable} is not set: {spec} needs at least one key")
    return RotatingModel([_one_key(provider, name, key, transport) for key in keys])


def _one_key(provider: str, name: str, key: str, transport: Any) -> Model:
    if provider == "groq":
        http = httpx.AsyncClient(transport=transport, timeout=60) if transport is not None else None
        # No retries inside the SDK: a rate-limited key should hand over to the next one.
        client = AsyncGroq(
            api_key=key, base_url="https://api.groq.com", max_retries=0, http_client=http
        )
        return GroqModel(name, provider=GroqProvider(groq_client=client))
    http2 = httpx2.AsyncClient(transport=transport, timeout=60) if transport is not None else None
    return GoogleModel(name, provider=GoogleProvider(api_key=key, http_client=http2))
