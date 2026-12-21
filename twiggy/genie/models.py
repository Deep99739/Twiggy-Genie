"""Which LLM Genie talks to, and with which API key.

A model is named `provider:model`, with provider `groq` or `google` (the Gemini API), as in
the GENIE_MODEL and GENIE_INTENT_MODEL settings. `resolve_model` builds one Pydantic AI
model per spec and keeps it, so a process holds one HTTP client per spec.

Each provider has a pool of API keys (GROQ_API_KEYS, GEMINI_API_KEYS, comma-separated).
The pool sits in the model's HTTP transport: every outgoing request is stamped with the
next key in turn, and a 429 from the provider puts that key on cooldown (the provider's
Retry-After, or Gemini's RetryInfo, else 60 s) and sends the same request again with the
next free key, once per key. When every key is cooling down the transport answers 429
itself, with a message saying so, `Retry-After` set to the shortest wait and
`x-should-retry: false` so the SDK does not loop on it. The provider SDK only ever holds a
placeholder key, and the pool logs keys by position, so a key cannot reach a log line,
an exception or a repr.

`mock_model` plays scripted steps instead of calling a provider. It refuses to exist
unless ALLOW_MOCK_MODELS is set, which production refuses at startup.
"""

import json
import logging
import math
import time
from collections.abc import AsyncIterator, Callable, Collection, Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import httpx
import httpx2
from groq import AsyncGroq
from pydantic import BaseModel, Field, model_validator
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ModelResponsePart,
    TextPart,
    ToolCallPart,
)
from pydantic_ai.models import Model, create_async_httpx2_client
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.groq import GroqModel
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.groq import GroqProvider

from twiggy.config import get_settings

logger = logging.getLogger(__name__)

Provider = Literal["groq", "google"]
KEY_SETTINGS: dict[Provider, str] = {"groq": "GROQ_API_KEYS", "google": "GEMINI_API_KEYS"}

DEFAULT_COOLDOWN_SECONDS = 60.0
MAX_COOLDOWN_SECONDS = 3600.0  # a bogus Retry-After must not retire a key for good
PLACEHOLDER_KEY = "pooled"  # what the SDKs hold; the transport swaps in the real key
GROQ_BASE_URL = "https://api.groq.com"
HTTP_TIMEOUT_SECONDS = 600
CONNECT_TIMEOUT_SECONDS = 5


# ---------------------------------------------------------------- the key pool


class KeyPool:
    """One provider's API keys, handed out round-robin, skipping keys on cooldown.

    Keys are addressed by slot (their position) everywhere but the moment a request is
    stamped, and the repr shows only the count.
    """

    __slots__ = ("_clock", "_cursor", "_keys", "_until", "provider")

    def __init__(
        self,
        keys: Sequence[str],
        *,
        provider: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        cleaned = [key.strip() for key in keys if key.strip()]
        if not cleaned:
            raise ValueError(f"no keys for {provider}")
        self.provider = provider
        self._keys = cleaned
        self._until = [0.0] * len(cleaned)  # clock time each key is free again
        self._cursor = 0
        self._clock = clock

    @classmethod
    def from_csv(
        cls, raw: str, *, provider: str, clock: Callable[[], float] = time.monotonic
    ) -> "KeyPool":
        return cls(raw.split(","), provider=provider, clock=clock)

    def __len__(self) -> int:
        return len(self._keys)

    def __repr__(self) -> str:
        return f"KeyPool(provider={self.provider!r}, keys={len(self._keys)})"

    __str__ = __repr__

    def available_slots(self) -> list[int]:
        now = self._clock()
        return [slot for slot, until in enumerate(self._until) if until <= now]

    def next_slot(self, skip: Collection[int] = ()) -> int | None:
        """The next free key's slot after the last one handed out, or None if none is."""
        now = self._clock()
        count = len(self._keys)
        for step in range(count):
            slot = (self._cursor + step) % count
            if slot in skip or self._until[slot] > now:
                continue
            self._cursor = (slot + 1) % count
            return slot
        return None

    def cool(self, slot: int, seconds: float) -> None:
        self._until[slot] = max(self._until[slot], self._clock() + seconds)

    def seconds_until_free(self, slot: int | None = None) -> float:
        """How long until `slot` (or, without one, the first key) is free; 0 if it is now."""
        now = self._clock()
        if slot is not None:
            return max(0.0, self._until[slot] - now)
        return max(0.0, min(self._until) - now)

    def _key(self, slot: int) -> str:
        return self._keys[slot]


def _seconds_from_header(value: str | None) -> float | None:
    if value is None:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
        if when.tzinfo is None:
            return None
        seconds = (when - datetime.now(UTC)).total_seconds()
    return seconds if math.isfinite(seconds) else None


def _seconds_from_gemini_body(body: bytes) -> float | None:
    """Gemini's `google.rpc.RetryInfo.retryDelay` (such as "41s") from a 429 body."""
    try:
        details = json.loads(body)["error"]["details"]
        for detail in details:
            if str(detail.get("@type", "")).endswith("google.rpc.RetryInfo"):
                seconds = float(str(detail["retryDelay"]).removesuffix("s"))
                return seconds if math.isfinite(seconds) else None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return None


def cooldown_seconds(retry_after: str | None, body: bytes) -> float:
    """How long a rate-limited key sits out: the provider's word, else 60 s."""
    seconds = _seconds_from_header(retry_after)
    if seconds is None:
        seconds = _seconds_from_gemini_body(body)
    if seconds is None:
        seconds = DEFAULT_COOLDOWN_SECONDS
    return min(max(seconds, 0.0), MAX_COOLDOWN_SECONDS)


async def _send_pooled(
    pool: KeyPool,
    wrapped: Any,
    request: Any,
    *,
    header: str,
    prefix: str,
    request_cls: Any,
    response_cls: Any,
) -> Any:
    """Send `request` with the pool's next key, moving on to the next key after each 429.

    Works the same for `httpx` and `httpx2` objects, which share this API. Each attempt is
    a copy of the request, so the caller's request (and the SDK error built from it) keeps
    the placeholder key.
    """
    await request.aread()
    tried: set[int] = set()
    while (slot := pool.next_slot(skip=tried)) is not None:
        tried.add(slot)
        headers = request.headers.copy()
        headers[header] = prefix + pool._key(slot)  # pyright: ignore[reportPrivateUsage]
        attempt = request_cls(
            request.method,
            request.url,
            headers=headers,
            content=request.content,
            extensions=request.extensions,
        )
        response = await wrapped.handle_async_request(attempt)
        if response.status_code != 429:
            return response
        body = await response.aread()
        await response.aclose()
        seconds = cooldown_seconds(response.headers.get("retry-after"), body)
        pool.cool(slot, seconds)
        logger.warning(
            "%s API key #%d of %d is rate-limited; cooling it for %.0f s",
            pool.provider,
            slot + 1,
            len(pool),
            seconds,
        )
    wait = max(1, math.ceil(pool.seconds_until_free()))
    message = (
        f"All {len(pool)} {pool.provider} API keys are cooling down after rate limits; "
        f"the first is free again in {wait} s."
    )
    logger.warning(message)
    return response_cls(
        429,
        headers={"retry-after": str(wait), "x-should-retry": "false"},
        json={
            "error": {
                "message": message,
                "type": "rate_limit_exceeded",
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
            }
        },
        request=request,
    )


class PooledTransport(httpx.AsyncBaseTransport):
    """An `httpx` transport that stamps each request with a key from `pool` (Groq's SDK)."""

    def __init__(
        self,
        pool: KeyPool,
        *,
        header: str,
        prefix: str = "",
        wrapped: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.pool = pool
        self._header = header
        self._prefix = prefix
        self._wrapped = wrapped if wrapped is not None else httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await _send_pooled(
            self.pool,
            self._wrapped,
            request,
            header=self._header,
            prefix=self._prefix,
            request_cls=httpx.Request,
            response_cls=httpx.Response,
        )

    async def aclose(self) -> None:
        await self._wrapped.aclose()


class PooledTransport2(httpx2.AsyncBaseTransport):
    """The same for `httpx2`, which the Google provider uses."""

    def __init__(
        self,
        pool: KeyPool,
        *,
        header: str,
        prefix: str = "",
        wrapped: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.pool = pool
        self._header = header
        self._prefix = prefix
        self._wrapped = wrapped if wrapped is not None else httpx2.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        return await _send_pooled(
            self.pool,
            self._wrapped,
            request,
            header=self._header,
            prefix=self._prefix,
            request_cls=httpx2.Request,
            response_cls=httpx2.Response,
        )

    async def aclose(self) -> None:
        await self._wrapped.aclose()


# ---------------------------------------------------------------- the registry


def parse_spec(spec: str) -> tuple[Provider, str]:
    """`groq:openai/gpt-oss-20b` -> ("groq", "openai/gpt-oss-20b"). ValueError otherwise."""
    provider, sep, name = spec.partition(":")
    if not sep or provider not in KEY_SETTINGS:
        raise ValueError(
            f"unknown provider in model spec {spec!r}: use groq:<model> or google:<model>"
        )
    if not name.strip():
        raise ValueError(f"model spec {spec!r} has no model name after the provider")
    return provider, name.strip()  # pyright: ignore[reportReturnType]


def build_model(
    spec: str,
    *,
    pool: KeyPool,
    transport: httpx.AsyncBaseTransport | httpx2.AsyncBaseTransport | None = None,
) -> Model:
    """A fresh model for `spec` whose requests take their keys from `pool`.

    `transport` replaces the network below the pool (tests pass a fake one).
    """
    provider, name = parse_spec(spec)
    if provider == "groq":
        assert transport is None or isinstance(transport, httpx.AsyncBaseTransport)
        client = httpx.AsyncClient(
            transport=PooledTransport(
                pool, header="authorization", prefix="Bearer ", wrapped=transport
            ),
            timeout=httpx.Timeout(HTTP_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
        )
        groq = AsyncGroq(api_key=PLACEHOLDER_KEY, base_url=GROQ_BASE_URL, http_client=client)
        return GroqModel(name, provider=GroqProvider(groq_client=groq))
    assert transport is None or isinstance(transport, httpx2.AsyncBaseTransport)
    client2 = create_async_httpx2_client(
        timeout=httpx2.Timeout(HTTP_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
        transport=PooledTransport2(pool, header="x-goog-api-key", wrapped=transport),
    )
    return GoogleModel(name, provider=GoogleProvider(api_key=PLACEHOLDER_KEY, http_client=client2))


_pools: dict[Provider, KeyPool] = {}
_models: dict[str, Model] = {}


def pool_for(provider: Provider) -> KeyPool:
    """The process-wide key pool for `provider`, read from its setting on first use."""
    pool = _pools.get(provider)
    if pool is None:
        setting = KEY_SETTINGS[provider]
        secret = getattr(get_settings(), setting)
        raw = secret.get_secret_value() if secret is not None else ""
        try:
            pool = KeyPool.from_csv(raw, provider=provider)
        except ValueError:
            raise RuntimeError(
                f"{setting} is not set: give it one or more comma-separated {provider} API "
                f"keys to use {provider} models."
            ) from None
        _pools[provider] = pool
    return pool


def resolve_model(spec: str | None = None) -> Model:
    """The model for `spec` (default: the GENIE_MODEL setting), built once per process."""
    spec = spec if spec is not None else get_settings().GENIE_MODEL
    model = _models.get(spec)
    if model is None:
        provider, _ = parse_spec(spec)
        model = build_model(spec, pool=pool_for(provider))
        _models[spec] = model
    return model


def clear_model_cache() -> None:
    """Forget built models and key pools (tests, or after the settings change)."""
    _models.clear()
    _pools.clear()


# ---------------------------------------------------------------- mock models


class MockToolCall(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class MockStep(BaseModel):
    """What the mock model answers to one model call: text, tool calls, or both."""

    text: str | None = None
    tool_calls: list[MockToolCall] = Field(default_factory=list)

    @model_validator(mode="after")
    def _says_something(self) -> "MockStep":
        if self.text is None and not self.tool_calls:
            raise ValueError("a mock step needs text, tool calls or both")
        return self


class _Script:
    def __init__(self, steps: Sequence[MockStep]) -> None:
        self._steps = list(steps)
        self._played = 0

    def _next(self) -> tuple[int, MockStep]:
        number = self._played + 1
        if self._played >= len(self._steps):
            raise RuntimeError(
                f"mock model has no step {number}: it was given {len(self._steps)} steps"
            )
        self._played = number
        return number, self._steps[number - 1]

    async def respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        number, step = self._next()
        parts: list[ModelResponsePart] = []
        if step.text is not None:
            parts.append(TextPart(step.text))
        parts.extend(
            ToolCallPart(call.name, dict(call.args), tool_call_id=f"mock_{number}_{i}")
            for i, call in enumerate(step.tool_calls)
        )
        return ModelResponse(parts=parts, model_name="mock")

    async def stream(
        self, messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        number, step = self._next()
        if step.text is not None:
            yield step.text
        if step.tool_calls:
            yield {
                i: DeltaToolCall(
                    name=call.name,
                    json_args=json.dumps(call.args),
                    tool_call_id=f"mock_{number}_{i}",
                )
                for i, call in enumerate(step.tool_calls)
            }


def mock_model(steps: Sequence[MockStep]) -> Model:
    """A model that answers each call with the next step, in order (tests and demos only).

    Raises RuntimeError unless ALLOW_MOCK_MODELS is set, and when a call finds no step left.
    """
    if not get_settings().ALLOW_MOCK_MODELS:
        raise RuntimeError("mock models need ALLOW_MOCK_MODELS=1 (tests only, never production)")
    script = _Script(steps)
    return FunctionModel(script.respond, stream_function=script.stream, model_name="mock")
