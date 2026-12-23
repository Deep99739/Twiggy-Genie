"""Which LLM Genie talks to, and with which API key.

A model is named `provider:model`, with provider `groq` or `google` (the Gemini API), as in
the GENIE_MODEL and GENIE_INTENT_MODEL settings. `resolve_model` builds one Pydantic AI
model per spec and keeps it, so a process holds one HTTP client per spec.

Each provider has a pool of API keys (GROQ_API_KEYS, GEMINI_API_KEYS, comma-separated).
The pool sits in the model's HTTP transport: every outgoing request is stamped with the
next key in turn, and a 429 from the provider puts that key on cooldown for that model
only (the provider's Retry-After, or Gemini's RetryInfo, else 60 s): Gemini's quotas are
per key and per model, so a fallback to another Gemini model still reaches Google. The
same request is then sent again with the next free key, once per key. A key the provider
rejects itself (Gemini's 400 API_KEY_INVALID, which is how it reports an expired key, or
a 401/403 naming the key or its project; Groq's 401) is retired for an hour for every
model; any other 401/403 cools the key for that model only. When every key is cooling
down for the model the transport answers 429 itself, with a message saying so,
`Retry-After` set to the shortest wait and `x-should-retry: false` so the SDK does not
loop on it. The provider SDK only ever
holds a placeholder key, and the pool logs keys by position, so a key cannot reach a log
line, an exception or a repr.

Each setting can name fallbacks, a comma-separated list of specs (GENIE_FALLBACK_MODEL,
GENIE_INTENT_FALLBACK_MODEL). `resolve_with_fallback` then returns a Pydantic AI
`FallbackModel`: the first model, then each fallback in order, each tried when the one
before it fails with provider trouble (`should_fall_back`). It works for
streamed requests too: a stream is handed to the agent only once it has produced its first
event, so a failure before then (an error status, a timeout, no first event within
FIRST_EVENT_TIMEOUT_SECONDS) moves on to the fallback before anything reaches the user. A
failure after the first event is not retried. `served_models` collects, per turn, the
names of the models that actually answered, and a `TracedModel` notes every request it
makes, the failed attempts of a chain included.

`mock_model` plays scripted steps instead of calling a provider. It refuses to exist
unless ALLOW_MOCK_MODELS is set, which production refuses at startup.
"""

import asyncio
import json
import logging
import math
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Iterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import httpx
import httpx2
from groq import AsyncGroq
from pydantic import BaseModel, Field, model_validator
from pydantic_ai import RunContext
from pydantic_ai.exceptions import (
    FallbackExceptionGroup,
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelHTTPError,
    ModelNotFoundError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestRejectedError,
    ModelRequestTimeout,
    ModelServerError,
    ModelUnavailableError,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequestAttempt,
    ModelResponse,
    ModelResponsePart,
    TextPart,
    ToolCallPart,
)
from pydantic_ai.models import (
    Model,
    ModelRequestParameters,
    StreamedResponse,
    create_async_httpx2_client,
)
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.groq import GroqModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.groq import GroqProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RequestUsage

from twiggy.config import get_settings, model_spec_list
from twiggy.genie.tracing import ms_since

logger = logging.getLogger(__name__)

Provider = Literal["groq", "google"]
KEY_SETTINGS: dict[Provider, str] = {"groq": "GROQ_API_KEYS", "google": "GEMINI_API_KEYS"}

DEFAULT_COOLDOWN_SECONDS = 60.0
MAX_COOLDOWN_SECONDS = 3600.0  # a bogus Retry-After must not retire a key for good
AUTH_COOLDOWN_SECONDS = 3600.0  # a key the provider rejected (expired, revoked) sits out
# With every key cooling, a request waits for one that is back within this long of its start,
# this many times at most, and never for less than the minimum: a provider may ask for 0 s.
SHORT_WAIT_SECONDS = 4.0
SHORT_WAITS = 2
MIN_SHORT_WAIT_SECONDS = 1.0
# A 503 ("overloaded") is often gone a moment later, and the next model is a slower one.
OVERLOADED_PAUSE_SECONDS = 0.5
PLACEHOLDER_KEY = "pooled"  # what the SDKs hold; the transport swaps in the real key
GROQ_BASE_URL = "https://api.groq.com"
HTTP_TIMEOUT_SECONDS = 600
CONNECT_TIMEOUT_SECONDS = 5
# A streamed request that has produced nothing after this long is given up on (and goes to
# the fallback, if there is one). Long answers are not cut: it stops at the first event.
# A model that answers at all starts within two or three seconds.
FIRST_EVENT_TIMEOUT_SECONDS = 10.0
# A model that ran out of that time is left out of its chain for this long: a turn makes
# several model calls, and waiting the full time again on each one is what a user feels.
SLOW_MODEL_REST_SECONDS = 120.0
# When every model of a chain has failed for a passing reason, the chain is asked again after
# each of these pauses, unless it has already taken this long.
ROUND_PAUSES = (2.0, 5.0)
ROUNDS_SECONDS = 30.0


# ---------------------------------------------------------------- the key pool


class KeyPool:
    """One provider's API keys, handed out round-robin, skipping keys that sit out.

    A key sits out in one of two ways. A rate limit cools it for one *scope*, the model
    the request was for (Gemini's quotas are per key and per model, so a key out of quota
    on one model still serves another). A rejection of the key itself (expired, revoked,
    suspended) retires it for every model. Keys are addressed by slot (their position)
    everywhere but the moment a request is stamped, and the repr shows only the count.
    """

    __slots__ = ("_clock", "_cursor", "_keys", "_retired", "_scoped", "provider", "sleep")

    def __init__(
        self,
        keys: Sequence[str],
        *,
        provider: str,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        cleaned = [key.strip() for key in keys if key.strip()]
        if not cleaned:
            raise ValueError(f"no keys for {provider}")
        self.provider = provider
        self._keys = cleaned
        self._retired = [0.0] * len(cleaned)  # clock time each key is back, for every model
        self._scoped: dict[tuple[int, str | None], float] = {}  # (slot, model) -> free again
        self._cursor = 0
        self._clock = clock
        self.sleep = sleep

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

    def _free_at(self, slot: int, scope: str | None) -> float:
        return max(self._retired[slot], self._scoped.get((slot, scope), 0.0))

    def available_slots(self, scope: str | None = None) -> list[int]:
        now = self._clock()
        return [slot for slot in range(len(self._keys)) if self._free_at(slot, scope) <= now]

    def next_slot(self, skip: Collection[int] = (), scope: str | None = None) -> int | None:
        """The next key free for `scope` after the last one handed out, or None."""
        now = self._clock()
        count = len(self._keys)
        for step in range(count):
            slot = (self._cursor + step) % count
            if slot in skip or self._free_at(slot, scope) > now:
                continue
            self._cursor = (slot + 1) % count
            return slot
        return None

    def cool(self, slot: int, seconds: float, scope: str | None = None) -> None:
        """Rest `slot` for `scope` (a model) only: a rate limit, or a refusal of the model."""
        key = (slot, scope)
        self._scoped[key] = max(self._scoped.get(key, 0.0), self._clock() + seconds)

    def retire(self, slot: int, seconds: float) -> None:
        """Rest `slot` for every model: the provider rejected the key itself."""
        self._retired[slot] = max(self._retired[slot], self._clock() + seconds)

    def now(self) -> float:
        return self._clock()

    def seconds_until_free(self, slot: int | None = None, scope: str | None = None) -> float:
        """How long until `slot` (or, without one, the first key) is free for `scope`; 0 if
        it is now."""
        now = self._clock()
        slots = [slot] if slot is not None else range(len(self._keys))
        return max(0.0, min(self._free_at(s, scope) for s in slots) - now)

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


def _gemini_error(body: bytes) -> tuple[str, set[str]]:
    """A Gemini error body's message (lowercased) and its `ErrorInfo` reasons."""
    try:
        error = json.loads(body)["error"]
        message = str(error.get("message") or "").lower()
        reasons = {
            str(detail.get("reason"))
            for detail in error.get("details") or []
            if str(detail.get("@type", "")).endswith("google.rpc.ErrorInfo")
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", set()
    return message, reasons


def _gemini_rejects_the_key(body: bytes) -> bool:
    """Whether a Gemini 400 says the key itself is bad: `ErrorInfo.reason` API_KEY_INVALID
    (Gemini answers an invalid or expired key with 400, not 401)."""
    return "API_KEY_INVALID" in _gemini_error(body)[1]


# ErrorInfo reasons that are about the key or its project, not the model asked for.
_GEMINI_KEY_REASONS = frozenset(
    {
        "API_KEY_INVALID",
        "API_KEY_SERVICE_BLOCKED",
        "API_KEY_HTTP_REFERRER_BLOCKED",
        "API_KEY_IP_ADDRESS_BLOCKED",
        "API_KEY_ANDROID_APP_BLOCKED",
        "API_KEY_IOS_APP_BLOCKED",
        "CONSUMER_SUSPENDED",
        "CONSUMER_INVALID",
        "SERVICE_DISABLED",
        "BILLING_DISABLED",
    }
)
_GEMINI_KEY_WORDS = ("api key", "api_key", "consumer", "project")


def _gemini_names_the_key(body: bytes) -> bool:
    """Whether a Gemini 401/403 is about the key or its project (PERMISSION_DENIED on the
    API key, a suspended consumer, the API disabled in the project), not about one model."""
    message, reasons = _gemini_error(body)
    return bool(reasons & _GEMINI_KEY_REASONS) or any(w in message for w in _GEMINI_KEY_WORDS)


def _rejects_the_key(provider: str, status: int, body: bytes) -> bool:
    """Whether a 400/401/403 is about the key itself, so it is retired for every model.

    Gemini: a 400 API_KEY_INVALID, or a 401/403 whose body names the key or the project.
    Groq: a 401. Any other 401/403 is about the model asked for, and cools only that.
    """
    if status == 400:
        return True  # only API_KEY_INVALID 400s get this far
    if provider == "google":
        return _gemini_names_the_key(body)
    return status == 401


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
    scope: str | None,
    request_cls: Any,
    response_cls: Any,
) -> Any:
    """Send `request` with the pool's next key free for `scope` (the model), moving on to
    the next key after each 429 and each refusal.

    A 429 cools the key for `scope` only. A refusal of the key itself (`_rejects_the_key`)
    retires it for every model; any other 401/403 cools it for `scope` only. Works the same
    for `httpx` and `httpx2` objects, which share this API. Each attempt is a copy of the
    request, so the caller's request (and the SDK error built from it) keeps the
    placeholder key.

    With every key cooling, it waits for one that is free in a moment (SHORT_WAIT_SECONDS)
    before it gives up: rate limits by the minute often ask for a second or two. A 503 is
    asked once more, after a shorter pause.
    """
    await request.aread()
    tried: set[int] = set()
    deadline = pool.now() + SHORT_WAIT_SECONDS
    waits = 0
    overloaded = False
    for_model = f" for {scope}" if scope else ""
    while True:
        slot = pool.next_slot(skip=tried, scope=scope)
        if slot is None:
            pause = max(pool.seconds_until_free(scope=scope) + 0.05, MIN_SHORT_WAIT_SECONDS)
            if waits == SHORT_WAITS or pool.now() + pause > deadline:
                break
            waits += 1
            await pool.sleep(pause)
            tried.clear()
            continue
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
        status = response.status_code
        if status == 503 and not overloaded:
            overloaded = True
            await response.aclose()
            await pool.sleep(OVERLOADED_PAUSE_SECONDS)
            tried.clear()
            continue
        if status not in (400, 401, 403, 429):
            return response
        body = await response.aread()  # the response keeps it for the SDK to read again
        if status == 400 and not _gemini_rejects_the_key(body):
            return response
        await response.aclose()
        if status == 429:
            seconds = cooldown_seconds(response.headers.get("retry-after"), body)
            pool.cool(slot, seconds, scope)
            logger.warning(
                "%s API key #%d of %d is rate-limited%s; cooling it for %.0f s",
                pool.provider,
                slot + 1,
                len(pool),
                for_model,
                seconds,
            )
        elif _rejects_the_key(pool.provider, status, body):
            pool.retire(slot, AUTH_COOLDOWN_SECONDS)
            logger.warning(
                "%s API key #%d of %d was rejected (HTTP %d); retiring it for %.0f min",
                pool.provider,
                slot + 1,
                len(pool),
                status,
                AUTH_COOLDOWN_SECONDS / 60,
            )
        else:
            pool.cool(slot, DEFAULT_COOLDOWN_SECONDS, scope)
            logger.warning(
                "%s API key #%d of %d was refused%s (HTTP %d); cooling it for that model "
                "for %.0f s",
                pool.provider,
                slot + 1,
                len(pool),
                for_model,
                status,
                DEFAULT_COOLDOWN_SECONDS,
            )
    wait = max(1, math.ceil(pool.seconds_until_free(scope=scope)))
    message = (
        f"All {len(pool)} {pool.provider} API keys are cooling down{for_model} after rate "
        f"limits or rejections; the first is free again in {wait} s."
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
    """An `httpx` transport that stamps each request with a key from `pool` (Groq's SDK).

    `scope` is the model the transport's requests are for: rate limits cool a key for it
    alone (see `KeyPool`)."""

    def __init__(
        self,
        pool: KeyPool,
        *,
        header: str,
        prefix: str = "",
        scope: str | None = None,
        wrapped: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.pool = pool
        self._header = header
        self._prefix = prefix
        self._scope = scope
        self._wrapped = wrapped if wrapped is not None else httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await _send_pooled(
            self.pool,
            self._wrapped,
            request,
            header=self._header,
            prefix=self._prefix,
            scope=self._scope,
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
        scope: str | None = None,
        wrapped: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.pool = pool
        self._header = header
        self._prefix = prefix
        self._scope = scope
        self._wrapped = wrapped if wrapped is not None else httpx2.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        return await _send_pooled(
            self.pool,
            self._wrapped,
            request,
            header=self._header,
            prefix=self._prefix,
            scope=self._scope,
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
                pool, header="authorization", prefix="Bearer ", scope=name, wrapped=transport
            ),
            timeout=httpx.Timeout(HTTP_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
        )
        groq = AsyncGroq(api_key=PLACEHOLDER_KEY, base_url=GROQ_BASE_URL, http_client=client)
        return GroqModel(name, provider=GroqProvider(groq_client=groq), settings=_model_settings())
    assert transport is None or isinstance(transport, httpx2.AsyncBaseTransport)
    client2 = create_async_httpx2_client(
        timeout=httpx2.Timeout(HTTP_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
        transport=PooledTransport2(pool, header="x-goog-api-key", scope=name, wrapped=transport),
    )
    return GoogleModel(
        name,
        provider=GoogleProvider(api_key=PLACEHOLDER_KEY, http_client=client2),
        settings=_model_settings(),
    )


def _model_settings() -> ModelSettings:
    return ModelSettings(first_event_timeout=FIRST_EVENT_TIMEOUT_SECONDS)


_pools: dict[Provider, KeyPool] = {}
_models: dict[str, Model] = {}
_chains: dict[tuple[str, tuple[str, ...]], Model] = {}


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


def resolve_with_fallback(spec: str, fallback_specs: str | Sequence[str] | None) -> Model:
    """`spec`'s model, backed by each of `fallback_specs` in order (built once per process).

    `fallback_specs` is a list of specs, or a fallback setting's comma-separated string. A
    fallback whose provider has no keys is left out, with a warning, rather than failing
    turns the models before it could serve. A spec named twice (or the same as `spec`) is
    tried once.
    """
    if fallback_specs is None or isinstance(fallback_specs, str):
        fallback_specs = model_spec_list(fallback_specs)
    names = tuple(dict.fromkeys(f for f in fallback_specs if f != spec))
    primary = resolve_model(spec)
    if not names:
        return primary
    chain = _chains.get((spec, names))
    if chain is None:
        fallbacks: list[Model] = []
        for fallback_spec in names:
            try:
                fallbacks.append(resolve_model(fallback_spec))
            except RuntimeError as error:  # the fallback's provider has no keys
                logger.warning("%s runs without its fallback %s: %s", spec, fallback_spec, error)
        chain = with_fallback(primary, *fallbacks)
        _chains[(spec, names)] = chain
    return chain


def genie_model() -> Model:
    """Genie's main model: GENIE_MODEL, backed by each GENIE_FALLBACK_MODEL spec in turn."""
    settings = get_settings()
    return resolve_with_fallback(settings.GENIE_MODEL, settings.GENIE_FALLBACK_MODEL)


def genie_intent_model() -> Model:
    """The intent model: GENIE_INTENT_MODEL, backed by each GENIE_INTENT_FALLBACK_MODEL spec."""
    settings = get_settings()
    return resolve_with_fallback(settings.GENIE_INTENT_MODEL, settings.GENIE_INTENT_FALLBACK_MODEL)


def clear_model_cache() -> None:
    """Forget built models and key pools (tests, or after the settings change)."""
    _chains.clear()
    _models.clear()
    _pools.clear()


# ---------------------------------------------------------------- fallback

# Provider trouble another model can get past. A request the provider refuses as invalid
# (400, 422) would be refused by the fallback too, so it is not here.
_FALLBACK_ERRORS = (
    ModelRateLimitError,
    ModelQuotaExceededError,
    ModelUnavailableError,
    ModelServerError,
    ModelConnectionError,  # and ModelTimeoutError
    ModelRequestTimeout,  # no first event within FIRST_EVENT_TIMEOUT_SECONDS
    ModelAuthenticationError,
    ModelNotFoundError,
)
# 401/403: this provider's keys; 404: the model is not served for them; 408: a timeout;
# 413: Groq's answer to a request above the model's tokens per minute; 429: every key is
# cooling down.
_FALLBACK_STATUSES = frozenset({401, 403, 404, 408, 413, 429})
# Groq answers 400 when its own model writes something it cannot parse. The request was fine.
_GARBLED_OUTPUT_CODES = frozenset(
    {"output_parse_failed", "tool_use_failed", "json_validate_failed"}
)


def _is_garbled_output(error: ModelAPIError) -> bool:
    body = error.body if isinstance(error, ModelHTTPError) else None
    details = body.get("error") if isinstance(body, dict) else None
    code = details.get("code") if isinstance(details, dict) else None
    return isinstance(code, str) and code in _GARBLED_OUTPUT_CODES


def should_fall_back(error: Exception) -> bool:
    """Whether a model's failure should move the request on to the next model in the chain.

    Falls back on provider trouble: the errors in `_FALLBACK_ERRORS`, HTTP 5xx and the
    statuses in `_FALLBACK_STATUSES`, and any other `ModelAPIError` that is not a rejected
    request. That includes `ModelEmptyResponseError` and `ModelInvalidResponseError` (a
    response with nothing in it, or one that does not fit the API), which another model may
    well answer, and Groq's 400 for output of its own it cannot parse. Does not fall back on
    a request the provider refuses as invalid (400, 422, `ModelRequestRejectedError`), nor on
    anything that is not a `ModelAPIError`: a bug, or a plain `UnexpectedModelBehavior` from
    the model's output.
    """
    if not isinstance(error, ModelAPIError):
        return False  # a bug, or the model's output: not the provider's trouble
    if isinstance(error, _FALLBACK_ERRORS) or _is_garbled_output(error):
        falls_back = True
    elif isinstance(error, ModelHTTPError):
        falls_back = error.status_code >= 500 or error.status_code in _FALLBACK_STATUSES
    else:
        falls_back = not isinstance(error, ModelRequestRejectedError)
    if falls_back:
        # The class and status only: a provider's message or body is never logged.
        status = error.status_code if isinstance(error, ModelHTTPError) else None
        logger.warning(
            "model %s failed (%s%s); trying the next fallback model",
            error.model_name,
            type(error).__name__,
            f", HTTP {status}" if status is not None else "",
        )
    return falls_back


_served: ContextVar[list[str] | None] = ContextVar("genie_served_models", default=None)


@contextmanager
def served_models(into: list[str] | None = None) -> Iterator[list[str]]:
    """`with served_models() as served:` the names of the models that answered each request
    a fallback chain made in this block, in order (as the provider reported them).

    Tasks started in the block share the list. Do not hold it open across the yields of an
    async generator, whose context may differ between them.
    """
    served: list[str] = into if into is not None else []
    token = _served.set(served)
    try:
        yield served
    finally:
        _served.reset(token)


def _note_served(name: str | None) -> None:
    served = _served.get()
    if served is not None and name:
        served.append(name)


async def _pause(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _may_pass(group: FallbackExceptionGroup) -> bool:
    """Whether any model of the chain failed for a reason that may be gone in seconds."""
    return any(
        isinstance(error, ModelRequestTimeout | ModelConnectionError)
        or (
            isinstance(error, ModelHTTPError)
            and (error.status_code >= 500 or error.status_code in (408, 429))
        )
        for error in group.exceptions
    )


async def _in_rounds[T](ask: Callable[[], Awaitable[T]]) -> T:
    """`ask()` a whole chain, again after each of ROUND_PAUSES while all of it fails. The
    failures of a round that is followed by another are noted here (see `TracedModel`)."""
    started = time.monotonic()
    for pause in ROUND_PAUSES:
        try:
            return await ask()
        except FallbackExceptionGroup as group:
            if not _may_pass(group) or time.monotonic() - started > ROUNDS_SECONDS:
                raise
            _note_attempts(group.attempts)
        logger.warning("every model failed; asking them again in %.0f s", pause)
        await _pause(pause)
    return await ask()


class ServedFallbackModel(FallbackModel):
    """A `FallbackModel` that notes which of its models answered (see `served_models`), and
    moves a model to the end of the chain for SLOW_MODEL_REST_SECONDS after it gave no answer
    in time: not waited for again at once, but still there if every other model fails. A chain
    that fails as a whole is asked again a moment later (`_in_rounds`)."""

    def __init__(self, *models: Model) -> None:
        self._rests_until: dict[str, float] = {}
        super().__init__(*models, fallback_on=self._falls_back)

    def _falls_back(self, error: Exception) -> bool:
        if isinstance(error, ModelRequestTimeout):
            self._rests_until[error.model_name] = time.monotonic() + SLOW_MODEL_REST_SECONDS
        return should_fall_back(error)

    def _resting_last(self) -> FallbackModel | None:
        """The chain with the models that are resting at its end; None when none is."""
        now = time.monotonic()
        resting = [m for m in self.models if self._rests_until.get(m.model_name, 0.0) > now]
        if not resting:
            return None
        ready = [m for m in self.models if m not in resting]
        return FallbackModel(*ready, *resting, fallback_on=self._falls_back)

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        first = super().request

        async def ask() -> ModelResponse:
            reordered = self._resting_last()
            request = reordered.request if reordered is not None else first
            return await request(messages, model_settings, model_request_parameters)

        response = await _in_rounds(ask)
        _note_served(response.model_name)
        return response

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        first = super().request_stream
        async with AsyncExitStack() as opened:

            async def ask() -> StreamedResponse:
                reordered = self._resting_last()
                request = reordered.request_stream if reordered is not None else first
                return await opened.enter_async_context(
                    request(messages, model_settings, model_request_parameters, run_context)
                )

            # Only opening the stream is tried again: from its first event on, the user has
            # seen part of an answer.
            stream = await _in_rounds(ask)
            _note_served(stream.model_name)
            yield stream


def with_fallback(primary: Model, *fallbacks: Model | None) -> Model:
    """`primary`, falling back to each of `fallbacks` in order on provider trouble
    (`should_fall_back`). With no fallbacks (None, or `primary` itself), `primary` as is."""
    chain = [primary]
    for fallback in fallbacks:
        if fallback is not None and all(fallback is not model for model in chain):
            chain.append(fallback)
    if len(chain) == 1:
        return primary
    return ServedFallbackModel(*chain)


# ---------------------------------------------------------------- what a turn's trace notes

_calls: ContextVar[list[dict[str, Any]] | None] = ContextVar("genie_model_calls", default=None)
_STATUS = re.compile(r"status_code: (\d{3})")


def failure_kind(error: BaseException) -> str:
    """An error as a trace names it: its class, and the HTTP status if there is one. Never its
    message, which may quote the conversation."""
    if isinstance(error, ModelHTTPError):
        return f"{type(error).__name__} {error.status_code}"
    return type(error).__name__


def _attempt_kind(attempt: ModelRequestAttempt) -> str:
    """`failure_kind`, read from the `ExceptionType: message` a chain records."""
    if attempt.error is None:
        return attempt.outcome
    status = _STATUS.search(attempt.error)
    name = attempt.error.partition(":")[0]
    return f"{name} {status.group(1)}" if status else name


def _note_call(model: str | None, ms: int, usage: RequestUsage | None, failure: str | None) -> None:
    calls = _calls.get()
    if calls is None:
        return
    usage = usage or RequestUsage()
    calls.append(
        {
            "model": model,
            "ms": ms,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cached_input_tokens": usage.cache_read_tokens,
            "failure": failure,
        }
    )


def _note_attempts(attempts: Sequence[ModelRequestAttempt] | None) -> int:
    """Note a chain's failed attempts; the milliseconds they took."""
    took = 0
    for attempt in attempts or ():
        ms = round(attempt.duration.total_seconds() * 1000)
        _note_call(attempt.model_name, ms, attempt.usage, _attempt_kind(attempt))
        took += ms
    return took


class TracedModel(WrapperModel):
    """Notes each request of the model it wraps, with every attempt a chain made for it."""

    def _note_failure(self, error: BaseException, started: float) -> None:
        if isinstance(error, FallbackExceptionGroup):
            _note_attempts(error.attempts)
        else:
            _note_call(self.model_name, ms_since(started), None, failure_kind(error))

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        started = time.perf_counter()
        try:
            response = await super().request(messages, model_settings, model_request_parameters)
        except BaseException as error:
            self._note_failure(error, started)
            raise
        before = _note_attempts(response.failed_attempts)
        name = response.model_name or self.model_name
        _note_call(name, max(0, ms_since(started) - before), response.usage, None)
        return response

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        started = time.perf_counter()
        stream: StreamedResponse | None = None
        failure: str | None = None
        try:
            async with super().request_stream(
                messages, model_settings, model_request_parameters, run_context
            ) as stream:
                yield stream
        except BaseException as error:
            if stream is None:
                self._note_failure(error, started)
                raise
            failure = failure_kind(error)
            raise
        finally:
            if stream is not None:
                before = _note_attempts(stream.failed_attempts)
                name = stream.model_name or self.model_name
                _note_call(name, max(0, ms_since(started) - before), stream.usage, failure)


@contextmanager
def model_calls_into(calls: list[dict[str, Any]]) -> Iterator[None]:
    """`with model_calls_into(trace.model_calls):` one entry per request a `TracedModel`
    makes in this block, tasks it starts included."""
    token = _calls.set(calls)
    try:
        yield
    finally:
        _calls.reset(token)


# ---------------------------------------------------------------- mock models


class MockToolCall(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class MockStep(BaseModel):
    """What the mock model answers to one model call: text, tool calls, or both.

    With `primary_fails_with`, the mock is a fallback chain whose first model fails this
    call with that HTTP status; the fallback mock answers it (if the status falls back).
    With `breaks_off`, a streamed answer fails with a 503 after its text. With `pause_seconds`,
    the answer takes that long to come, after its text if it has any.
    """

    text: str | None = None
    tool_calls: list[MockToolCall] = Field(default_factory=list)
    primary_fails_with: int | None = Field(default=None, ge=400, le=599)
    breaks_off: bool = False
    pause_seconds: float = Field(default=0, ge=0, le=600)

    @model_validator(mode="after")
    def _says_something(self) -> "MockStep":
        if self.text is None and not self.tool_calls:
            raise ValueError("a mock step needs text, tool calls or both")
        return self


class _Script:
    def __init__(self, steps: Sequence[MockStep]) -> None:
        self._steps = list(steps)
        self._played = 0

    def fail_if_scripted(self, model_name: str) -> None:
        """Raise the HTTP error the next step scripts for the primary, without playing it."""
        if self._played < len(self._steps):
            status = self._steps[self._played].primary_fails_with
            if status is not None:
                raise ModelHTTPError(
                    status, model_name, body={"error": {"message": "scripted mock failure"}}
                )

    def _next(self) -> tuple[int, MockStep]:
        number = self._played + 1
        if self._played >= len(self._steps):
            raise RuntimeError(
                f"mock model has no step {number}: it was given {len(self._steps)} steps"
            )
        self._played = number
        return number, self._steps[number - 1]

    def model(self, name: str, *, primary: bool) -> FunctionModel:
        """A model playing this script; a `primary` one fails the steps scripted to fail."""

        async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            if primary:
                self.fail_if_scripted(name)
            return await self.respond(name)

        async def stream(
            messages: list[ModelMessage], info: AgentInfo
        ) -> AsyncIterator[str | DeltaToolCalls]:
            if primary:
                self.fail_if_scripted(name)
            async for chunk in self.stream():
                yield chunk

        return FunctionModel(respond, stream_function=stream, model_name=name)

    async def respond(self, name: str) -> ModelResponse:
        number, step = self._next()
        await asyncio.sleep(step.pause_seconds)
        parts: list[ModelResponsePart] = []
        if step.text is not None:
            parts.append(TextPart(step.text))
        parts.extend(
            ToolCallPart(call.name, dict(call.args), tool_call_id=f"mock_{number}_{i}")
            for i, call in enumerate(step.tool_calls)
        )
        return ModelResponse(parts=parts, model_name=name)

    async def stream(self) -> AsyncIterator[str | DeltaToolCalls]:
        number, step = self._next()
        if step.text is not None:
            yield step.text
        await asyncio.sleep(step.pause_seconds)
        if step.breaks_off:
            raise ModelHTTPError(503, "mock", body={"error": {"message": "scripted break"}})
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

    It is named "mock". If a step sets `primary_fails_with`, it is a fallback chain like
    `resolve_with_fallback` builds: "mock" fails those steps and "mock-fallback" plays them.
    Raises RuntimeError unless ALLOW_MOCK_MODELS is set, and when a call finds no step left.
    """
    if not get_settings().ALLOW_MOCK_MODELS:
        raise RuntimeError("mock models need ALLOW_MOCK_MODELS=1 (tests only, never production)")
    script = _Script(steps)
    if not any(step.primary_fails_with is not None for step in steps):
        return script.model("mock", primary=False)
    return with_fallback(
        script.model("mock", primary=True), script.model("mock-fallback", primary=False)
    )
