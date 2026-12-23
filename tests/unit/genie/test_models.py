"""Model registry: provider specs, the per-provider key pool, and the test-only mock model.

Every request here goes to a fake transport with fake keys: no test talks to Groq or Google.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import httpx2
import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    FallbackExceptionGroup,
    ModelConnectionError,
    ModelEmptyResponseError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelQuotaExceededError,
    ModelRequestRejectedError,
    ModelRequestTimeout,
    ModelTimeoutError,
    ModelUnavailableError,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.groq import GroqModel

from twiggy.config import Settings, get_settings
from twiggy.genie import models as genie_models
from twiggy.genie.models import (
    AUTH_COOLDOWN_SECONDS,
    DEFAULT_COOLDOWN_SECONDS,
    FIRST_EVENT_TIMEOUT_SECONDS,
    ROUND_PAUSES,
    SHORT_WAIT_SECONDS,
    SHORT_WAITS,
    KeyPool,
    MockStep,
    MockToolCall,
    PooledTransport,
    PooledTransport2,
    TracedModel,
    build_model,
    clear_model_cache,
    genie_intent_model,
    genie_model,
    mock_model,
    model_calls_into,
    resolve_model,
    resolve_with_fallback,
    served_models,
    should_fall_back,
    with_fallback,
)

FAKE_KEYS = ["gsk_fake_key_one_000", "gsk_fake_key_two_111", "gsk_fake_key_three_222"]


class FakeClock:
    """Monotonic seconds that move only when told."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds

    async def sleep(self, seconds: float) -> None:
        self.advance(seconds)


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def pool(fake_clock: FakeClock) -> KeyPool:
    return KeyPool(FAKE_KEYS, provider="groq", clock=fake_clock, sleep=fake_clock.sleep)


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """Change settings through the environment for one test; caches cleared both ways."""
    get_settings.cache_clear()
    clear_model_cache()
    yield monkeypatch
    get_settings.cache_clear()
    clear_model_cache()


# ---------------------------------------------------------------- resolve_model


def test_resolve_model(settings_env: pytest.MonkeyPatch):
    with pytest.raises(ValueError, match="unknown provider"):
        resolve_model("anthropic:claude")
    settings_env.delenv("ALLOW_MOCK_MODELS", raising=False)
    get_settings.cache_clear()
    with pytest.raises(RuntimeError):
        mock_model([])


@pytest.mark.parametrize("spec", ["gpt-oss", "mock:anything", "openai:gpt-5", ":x", "GROQ:x"])
def test_unknown_providers_are_refused(spec: str):
    with pytest.raises(ValueError, match="unknown provider"):
        resolve_model(spec)


@pytest.mark.parametrize("spec", ["groq:", "google:  "])
def test_a_spec_needs_a_model_name(spec: str):
    with pytest.raises(ValueError, match="model name"):
        resolve_model(spec)


def test_resolve_model_defaults_to_genie_model(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GROQ_API_KEYS", ",".join(FAKE_KEYS))
    settings_env.setenv("GENIE_MODEL", "groq:openai/gpt-oss-120b")
    model = resolve_model()
    assert isinstance(model, GroqModel) and model.model_name == "openai/gpt-oss-120b"
    assert resolve_model() is model  # one client per spec, not one per turn
    assert resolve_model("groq:openai/gpt-oss-120b") is model


def test_resolve_google(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GEMINI_API_KEYS", "AIza_fake_a, AIza_fake_b")
    model = resolve_model("google:gemini-3.5-flash-lite")
    assert isinstance(model, GoogleModel) and model.model_name == "gemini-3.5-flash-lite"


def test_models_of_one_provider_share_its_pool(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GROQ_API_KEYS", ",".join(FAKE_KEYS))
    a = resolve_model("groq:openai/gpt-oss-120b")
    b = resolve_model("groq:openai/gpt-oss-20b")
    assert a is not b
    from twiggy.genie.models import pool_for

    assert pool_for("groq") is pool_for("groq")
    assert len(pool_for("groq")) == len(FAKE_KEYS)


def test_missing_keys_name_the_setting(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GROQ_API_KEYS", " , ")
    with pytest.raises(RuntimeError, match="GROQ_API_KEYS"):
        resolve_model("groq:openai/gpt-oss-20b")
    settings_env.setenv("GEMINI_API_KEYS", "")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="GEMINI_API_KEYS"):
        resolve_model("google:gemini-3.8-flash")


def test_default_models_are_gemini_with_groq_fallbacks():
    settings = Settings.model_construct()  # defaults only, no .env or environment
    assert settings.GENIE_MODEL == "google:gemini-3.5-flash-lite"
    assert settings.GENIE_INTENT_MODEL == "google:gemini-3.5-flash-lite"
    # Other Gemini models first: Groq's 8,000 TPM is below one Genie request.
    assert settings.GENIE_FALLBACK_MODEL == (
        "google:gemini-3.1-flash-lite,google:gemini-3-flash-preview,groq:openai/gpt-oss-120b"
    )
    assert settings.GENIE_INTENT_FALLBACK_MODEL == "groq:openai/gpt-oss-20b"
    assert settings.EVAL_JUDGE_MODEL == "google:gemini-3.5-flash-lite"


def test_settings_never_show_keys(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GROQ_API_KEYS", ",".join(FAKE_KEYS))
    settings_env.setenv("GEMINI_API_KEYS", "AIza_fake_secret")
    settings = get_settings()
    shown = repr(settings) + str(settings) + settings.model_dump_json()
    for key in [*FAKE_KEYS, "AIza_fake_secret"]:
        assert key not in shown


# ---------------------------------------------------------------- KeyPool


def test_pool_hands_out_keys_round_robin(pool: KeyPool):
    assert [pool.next_slot() for _ in range(7)] == [0, 1, 2, 0, 1, 2, 0]


def test_pool_repr_shows_only_the_count(pool: KeyPool):
    for text in (repr(pool), str(pool), f"{pool!r}", f"{pool}"):
        assert "3" in text
        for key in FAKE_KEYS:
            assert key not in text


def test_pool_parses_a_comma_separated_setting():
    assert len(KeyPool.from_csv(" a ,, b,  ,c ", provider="groq")) == 3
    with pytest.raises(ValueError, match="no keys") as e:
        KeyPool.from_csv(" , ", provider="groq")
    assert "groq" in str(e.value)


def test_cooling_keys_are_skipped_until_they_return(pool: KeyPool, fake_clock: FakeClock):
    pool.cool(1, 10)
    assert [pool.next_slot() for _ in range(4)] == [0, 2, 0, 2]
    fake_clock.advance(9.9)
    assert pool.next_slot() == 0 and pool.next_slot() == 2
    fake_clock.advance(0.1)
    assert [pool.next_slot() for _ in range(3)] == [0, 1, 2]


def test_skip_excludes_keys_already_tried(pool: KeyPool):
    assert pool.next_slot(skip={0, 1}) == 2
    assert pool.next_slot(skip={0, 1, 2}) is None


def test_all_cooling_reports_the_wait(pool: KeyPool, fake_clock: FakeClock):
    pool.cool(0, 30)
    pool.cool(1, 5)
    pool.cool(2, 60)
    assert pool.next_slot() is None
    assert pool.seconds_until_free() == pytest.approx(5)
    fake_clock.advance(5)
    assert pool.next_slot() == 1


# ---------------------------------------------------------------- the pooled transport


class Upstream:
    """A fake provider: records which key each attempt carried, answers from a script."""

    def __init__(self, answer: Callable[[str, int], httpx.Response]) -> None:
        self.answer = answer
        self.keys: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        key = auth.removeprefix("Bearer ")
        self.keys.append(key)
        return self.answer(key, len(self.keys))


def ok(_: str = "", __: int = 0) -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


def limited(retry_after: str | None = None, body: dict[str, Any] | None = None) -> httpx.Response:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    return httpx.Response(429, headers=headers, json=body or {"error": {"message": "slow down"}})


def transport_for(pool: KeyPool, upstream: Upstream) -> PooledTransport:
    return PooledTransport(
        pool, header="authorization", prefix="Bearer ", wrapped=httpx.MockTransport(upstream)
    )


async def post(transport: httpx.AsyncBaseTransport, body: bytes = b'{"q":1}') -> httpx.Response:
    async with httpx.AsyncClient(transport=transport, base_url="https://provider.test") as client:
        return await client.post("/v1/chat", content=body, headers={"authorization": "Bearer x"})


async def test_requests_rotate_through_keys(pool: KeyPool):
    upstream = Upstream(ok)
    transport = transport_for(pool, upstream)
    for _ in range(4):
        assert (await post(transport)).status_code == 200
    assert upstream.keys == [FAKE_KEYS[0], FAKE_KEYS[1], FAKE_KEYS[2], FAKE_KEYS[0]]


async def test_a_429_cools_the_key_and_retries_the_same_request_on_the_next(
    pool: KeyPool, fake_clock: FakeClock
):
    bodies: list[bytes] = []

    def answer(key: str, attempt: int) -> httpx.Response:
        return limited("5") if key == FAKE_KEYS[0] else ok()

    upstream = Upstream(answer)

    def recording(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        return upstream(request)

    transport = PooledTransport(
        pool, header="authorization", prefix="Bearer ", wrapped=httpx.MockTransport(recording)
    )
    r = await post(transport, body=b'{"same":"request"}')
    assert r.status_code == 200
    assert upstream.keys == [FAKE_KEYS[0], FAKE_KEYS[1]]
    assert bodies == [b'{"same":"request"}'] * 2  # the same body, resent whole
    # The cooled key sits out its retry-after (5 s), then comes back.
    upstream.keys.clear()
    for _ in range(3):
        await post(transport)
    assert FAKE_KEYS[0] not in upstream.keys
    fake_clock.advance(5)
    upstream.keys.clear()
    for _ in range(3):
        await post(transport)
    assert FAKE_KEYS[0] in upstream.keys


@pytest.mark.parametrize(
    ("response", "seconds"),
    [
        (limited("17"), 17),
        (limited("2.5"), 2.5),
        (limited(None), DEFAULT_COOLDOWN_SECONDS),
        (limited("soon"), DEFAULT_COOLDOWN_SECONDS),
        # Gemini puts the wait in the body: google.rpc.RetryInfo.retryDelay.
        (
            limited(
                None,
                {
                    "error": {
                        "code": 429,
                        "status": "RESOURCE_EXHAUSTED",
                        "details": [
                            {"@type": "type.googleapis.com/google.rpc.QuotaFailure"},
                            {
                                "@type": "type.googleapis.com/google.rpc.RetryInfo",
                                "retryDelay": "41s",
                            },
                        ],
                    }
                },
            ),
            41,
        ),
        (limited(None, {"error": "not an object"}), DEFAULT_COOLDOWN_SECONDS),
    ],
)
async def test_retry_after_is_honoured_with_a_60s_default(
    pool: KeyPool, fake_clock: FakeClock, response: httpx.Response, seconds: float
):
    assert DEFAULT_COOLDOWN_SECONDS == 60
    upstream = Upstream(lambda key, n: response if n == 1 else ok())
    await post(transport_for(pool, upstream))
    assert upstream.keys[0] == FAKE_KEYS[0]
    assert pool.seconds_until_free(0) == pytest.approx(seconds)
    fake_clock.advance(seconds - 0.01)
    assert 0 not in pool.available_slots()
    fake_clock.advance(0.01)
    assert 0 in pool.available_slots()


async def test_when_every_key_is_cooling_the_error_is_clear_and_keyless(
    pool: KeyPool, fake_clock: FakeClock, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    upstream = Upstream(lambda key, n: limited("20" if key == FAKE_KEYS[1] else "90"))
    r = await post(transport_for(pool, upstream))
    assert upstream.keys == FAKE_KEYS  # each key tried once, then it gives up
    assert r.status_code == 429
    assert r.headers["retry-after"] == "20"
    assert r.headers["x-should-retry"] == "false"  # the SDK must not loop on it
    message = r.json()["error"]["message"]
    assert "All 3 groq API keys are cooling down" in message
    everything = message + json.dumps(dict(r.headers)) + caplog.text
    for key in FAKE_KEYS:
        assert key not in everything

    # While they all cool, nothing is sent at all.
    upstream.keys.clear()
    fake_clock.advance(14)
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 429 and upstream.keys == []
    assert r.headers["retry-after"] == "6"
    fake_clock.advance(6)
    upstream.answer = ok
    assert (await post(transport_for(pool, upstream))).status_code == 200
    assert upstream.keys == [FAKE_KEYS[1]]


async def test_a_key_that_is_free_in_a_moment_is_waited_for(pool: KeyPool, fake_clock: FakeClock):
    """The last model of a chain has nobody to pass the turn to: failing it over one second
    is what turned a provider's outage into "Something went wrong"."""
    upstream = Upstream(lambda key, n: limited("1.5") if n <= len(FAKE_KEYS) else ok())
    started = fake_clock()
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 200
    assert upstream.keys == [*FAKE_KEYS, FAKE_KEYS[0]]
    assert 1.5 <= fake_clock() - started < 2


async def test_short_waits_add_up_to_a_limit(pool: KeyPool, fake_clock: FakeClock):
    upstream = Upstream(lambda key, n: limited("1.5"))
    started = fake_clock()
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 429
    assert fake_clock() - started <= SHORT_WAIT_SECONDS
    assert len(upstream.keys) <= (1 + SHORT_WAITS) * len(FAKE_KEYS)


@pytest.mark.parametrize("retry_after", ["0", "0.01", "-5"])
async def test_a_provider_asking_for_no_wait_is_not_hammered(
    pool: KeyPool, fake_clock: FakeClock, retry_after: str
):
    upstream = Upstream(lambda key, n: limited(retry_after))
    started = fake_clock()
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 429
    assert len(upstream.keys) <= (1 + SHORT_WAITS) * len(FAKE_KEYS)
    assert fake_clock() - started <= SHORT_WAIT_SECONDS


async def test_a_slow_provider_uses_up_the_short_wait(pool: KeyPool, fake_clock: FakeClock):
    """The limit is on the time that passes, not only on the time spent asleep."""

    def slow(key: str, n: int) -> httpx.Response:
        fake_clock.advance(2)
        return limited("1")

    upstream = Upstream(slow)
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 429
    assert len(upstream.keys) <= len(FAKE_KEYS)


async def test_an_overloaded_model_is_asked_once_more(pool: KeyPool, fake_clock: FakeClock):
    busy = httpx.Response(503, json={"error": {"message": "overloaded"}})
    upstream = Upstream(lambda key, n: busy if n == 1 else ok())
    started = fake_clock()
    assert (await post(transport_for(pool, upstream))).status_code == 200
    assert upstream.keys == list(FAKE_KEYS[:2])
    assert fake_clock() - started == pytest.approx(0.5)

    still_busy = Upstream(
        lambda key, n: httpx.Response(503, json={"error": {"message": "overloaded"}})
    )
    assert (await post(transport_for(pool, still_busy))).status_code == 503
    assert len(still_busy.keys) == 2  # and then the next model has its turn
    assert pool.available_slots() == [0, 1, 2]


async def test_other_errors_do_not_cool_keys(pool: KeyPool):
    upstream = Upstream(lambda key, n: httpx.Response(500, json={"error": {"message": "boom"}}))
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 500 and upstream.keys == [FAKE_KEYS[0]]
    assert pool.available_slots() == [0, 1, 2]


def test_a_cooldown_is_scoped_to_one_model_and_a_retirement_to_the_whole_key(
    pool: KeyPool, fake_clock: FakeClock
):
    pool.cool(0, 10, scope="model-a")
    assert pool.available_slots("model-a") == [1, 2]
    assert pool.available_slots("model-b") == [0, 1, 2]
    assert pool.next_slot(scope="model-a") == 1
    assert pool.next_slot(skip={1, 2}, scope="model-a") is None
    assert pool.next_slot(skip={1, 2}, scope="model-b") == 0
    assert pool.seconds_until_free(0, scope="model-a") == pytest.approx(10)
    assert pool.seconds_until_free(0, scope="model-b") == 0
    pool.retire(1, AUTH_COOLDOWN_SECONDS)
    assert pool.available_slots("model-a") == [2]
    assert pool.available_slots("model-b") == [0, 2]
    fake_clock.advance(10)
    assert pool.available_slots("model-a") == [0, 2]


async def test_a_rejected_key_is_retired_and_the_request_moves_on(
    pool: KeyPool, fake_clock: FakeClock, caplog: pytest.LogCaptureFixture
):
    status = 401  # Groq's answer to a bad key
    caplog.set_level(logging.DEBUG)
    bodies: list[bytes] = []

    def answer(key: str, attempt: int) -> httpx.Response:
        if key == FAKE_KEYS[0]:
            return httpx.Response(status, json={"error": {"message": "Invalid API Key"}})
        return ok()

    upstream = Upstream(answer)

    def recording(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        return upstream(request)

    transport = PooledTransport(
        pool, header="authorization", prefix="Bearer ", wrapped=httpx.MockTransport(recording)
    )
    r = await post(transport, body=b'{"same":"request"}')
    assert r.status_code == 200
    assert upstream.keys == [FAKE_KEYS[0], FAKE_KEYS[1]]
    assert bodies == [b'{"same":"request"}'] * 2
    # Retired for about an hour, not a rate-limit minute.
    assert AUTH_COOLDOWN_SECONDS >= 3600
    assert pool.seconds_until_free(0) == pytest.approx(AUTH_COOLDOWN_SECONDS)
    upstream.keys.clear()
    for _ in range(4):
        await post(transport)
    assert FAKE_KEYS[0] not in upstream.keys
    fake_clock.advance(AUTH_COOLDOWN_SECONDS)
    assert 0 in pool.available_slots()
    # The log names the slot and the status, never the key.
    assert f"#1 of {len(FAKE_KEYS)}" in caplog.text and str(status) in caplog.text
    for key in FAKE_KEYS:
        assert key not in caplog.text


def _two_models_on_one_pool(
    google_pool: KeyPool, answer: Callable[[httpx2.Request], httpx2.Response]
) -> tuple[Model, Model]:
    transport = httpx2.MockTransport(answer)
    primary = build_model("google:gemini-3-flash-preview", pool=google_pool, transport=transport)
    fallback = build_model("google:gemini-3.1-flash-lite", pool=google_pool, transport=transport)
    return primary, fallback


async def test_a_429_on_every_key_for_the_primary_still_lets_a_same_provider_fallback_through(
    fake_clock: FakeClock,
):
    # Gemini's quotas are per key and per model: a key that is out of quota on one model
    # still serves another, so the fallback must reach Google, not a synthetic 429.
    google_pool = KeyPool(["AIza_fake_1", "AIza_fake_2"], provider="google", clock=fake_clock)
    sent: list[tuple[str, str]] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        model = "lite" if "gemini-3.1-flash-lite" in str(request.url) else "flash"
        sent.append((model, request.headers["x-goog-api-key"]))
        if model == "flash":
            return httpx2.Response(
                429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}}
            )
        return httpx2.Response(200, json=gemini_reply("from lite"))

    primary, fallback = _two_models_on_one_pool(google_pool, answer)
    with served_models() as served:
        result = await Agent(with_fallback(primary, fallback)).run("hi")
    assert result.output == "from lite"
    assert [m for m, _ in sent].count("flash") == 2  # each key tried on the primary
    assert ("lite", "AIza_fake_1") in sent or ("lite", "AIza_fake_2") in sent
    assert served == ["gemini-3.5-flash-lite"]
    # The cooldown is the primary's alone.
    assert google_pool.available_slots("gemini-3-flash-preview") == []
    assert google_pool.available_slots("gemini-3.1-flash-lite") == [0, 1]
    # The next turn: the primary is skipped without a request, the fallback still served.
    sent.clear()
    result = await Agent(with_fallback(primary, fallback)).run("hi again")
    assert result.output == "from lite" and [m for m, _ in sent] == ["lite"]


def _gemini_403(message: str, reason: str | None = None) -> httpx2.Response:
    details = (
        [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}] if reason else []
    )
    return httpx2.Response(
        403,
        json={
            "error": {
                "code": 403,
                "message": message,
                "status": "PERMISSION_DENIED",
                "details": details,
            }
        },
    )


async def test_a_gemini_403_about_the_model_cools_only_that_model(fake_clock: FakeClock):
    google_pool = KeyPool(["AIza_fake_1"], provider="google", clock=fake_clock)
    sent: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        model = "lite" if "gemini-3.1-flash-lite" in str(request.url) else "flash"
        sent.append(model)
        if model == "flash":
            return _gemini_403("The caller does not have permission to use this model.")
        return httpx2.Response(200, json=gemini_reply("from lite"))

    primary, fallback = _two_models_on_one_pool(google_pool, answer)
    result = await Agent(with_fallback(primary, fallback)).run("hi")
    assert result.output == "from lite"
    assert sent == ["flash", "lite"]  # the one key still served the other model
    assert google_pool.seconds_until_free(0, scope="gemini-3-flash-preview") == pytest.approx(
        DEFAULT_COOLDOWN_SECONDS
    )
    assert google_pool.available_slots("gemini-3.1-flash-lite") == [0]


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("Permission denied: Consumer 'api_key:x' has been suspended.", "CONSUMER_SUSPENDED"),
        ("Requests from this API key are blocked.", "API_KEY_SERVICE_BLOCKED"),
        ("Generative Language API has not been used in project 123 or it is disabled.", None),
    ],
)
async def test_a_gemini_403_naming_the_key_or_project_retires_the_key_everywhere(
    fake_clock: FakeClock, message: str, reason: str | None
):
    google_pool = KeyPool(["AIza_fake_1", "AIza_fake_2"], provider="google", clock=fake_clock)
    sent: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        key = request.headers["x-goog-api-key"]
        sent.append(key)
        if key == "AIza_fake_1":
            return _gemini_403(message, reason)
        return httpx2.Response(200, json=gemini_reply("ok"))

    primary, _ = _two_models_on_one_pool(google_pool, answer)
    assert (await Agent(primary).run("hi")).output == "ok"
    assert sent == ["AIza_fake_1", "AIza_fake_2"]
    for scope in ("gemini-3-flash-preview", "gemini-3.1-flash-lite"):
        assert google_pool.available_slots(scope) == [1]
    assert google_pool.seconds_until_free(0) == pytest.approx(AUTH_COOLDOWN_SECONDS)


async def test_a_groq_403_cools_the_key_for_that_model_only(pool: KeyPool):
    sent: list[tuple[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        key = request.headers["authorization"].removeprefix("Bearer ")
        sent.append((body["model"], key))
        if body["model"] == "openai/gpt-oss-120b" and key == FAKE_KEYS[0]:
            return httpx.Response(403, json={"error": {"message": "model not permitted"}})
        return httpx.Response(200, json=groq_completion("ok"))

    transport = httpx.MockTransport(answer)
    big = build_model("groq:openai/gpt-oss-120b", pool=pool, transport=transport)
    small = build_model("groq:openai/gpt-oss-20b", pool=pool, transport=transport)
    assert (await Agent(big).run("hi")).output == "ok"
    assert sent == [("openai/gpt-oss-120b", FAKE_KEYS[0]), ("openai/gpt-oss-120b", FAKE_KEYS[1])]
    assert pool.seconds_until_free(0, scope="openai/gpt-oss-120b") == pytest.approx(
        DEFAULT_COOLDOWN_SECONDS
    )
    assert 0 in pool.available_slots("openai/gpt-oss-20b")
    sent.clear()
    for _ in range(3):
        await Agent(small).run("hi")
    assert FAKE_KEYS[0] in [key for _, key in sent]


async def test_gemini_reports_a_bad_key_as_a_400_and_it_is_retired(fake_clock: FakeClock):
    google_pool = KeyPool(["AIza_fake_1", "AIza_fake_2"], provider="google", clock=fake_clock)
    seen: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers["x-goog-api-key"])
        if len(seen) == 1:
            return httpx2.Response(
                400,
                json={
                    "error": {
                        "code": 400,
                        "message": "API key expired. Please renew the API key.",
                        "status": "INVALID_ARGUMENT",
                        "details": [
                            {
                                "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                                "reason": "API_KEY_INVALID",
                            }
                        ],
                    }
                },
            )
        return httpx2.Response(200, json={"ok": True})

    transport = PooledTransport2(
        google_pool, header="x-goog-api-key", wrapped=httpx2.MockTransport(answer)
    )
    async with httpx2.AsyncClient(transport=transport, base_url="https://g.test") as client:
        r = await client.post("/x", content=b"{}", headers={"x-goog-api-key": "placeholder"})
    assert r.status_code == 200
    assert seen == ["AIza_fake_1", "AIza_fake_2"]
    assert google_pool.available_slots() == [1]


async def test_an_ordinary_400_is_returned_as_is_and_retires_nothing(pool: KeyPool):
    body = {"error": {"message": "tool schema is invalid", "type": "invalid_request_error"}}
    upstream = Upstream(lambda key, n: httpx.Response(400, json=body))
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 400 and r.json() == body
    assert upstream.keys == [FAKE_KEYS[0]]
    assert pool.available_slots() == [0, 1, 2]


async def test_when_every_key_is_rejected_the_answer_is_a_keyless_429(
    pool: KeyPool, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    upstream = Upstream(lambda key, n: httpx.Response(401, json={"error": {"message": "bad"}}))
    r = await post(transport_for(pool, upstream))
    assert upstream.keys == FAKE_KEYS  # each key tried once
    assert r.status_code == 429 and r.headers["x-should-retry"] == "false"
    assert "groq API keys" in r.json()["error"]["message"]
    for key in FAKE_KEYS:
        assert key not in r.text + caplog.text


async def test_groq_model_skips_an_expired_key(pool: KeyPool):
    def answer(key: str, attempt: int) -> httpx.Response:
        if key == FAKE_KEYS[0]:
            return httpx.Response(
                401, json={"error": {"message": "Invalid API Key", "code": "invalid_api_key"}}
            )
        return httpx.Response(200, json=groq_completion("namaste"))

    upstream = Upstream(answer)
    model = build_model(
        "groq:openai/gpt-oss-20b", pool=pool, transport=httpx.MockTransport(upstream)
    )
    assert (await Agent(model).run("hi")).output == "namaste"
    assert upstream.keys == [FAKE_KEYS[0], FAKE_KEYS[1]]


async def test_httpx2_transport_does_the_same(pool: KeyPool):
    seen: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers["x-goog-api-key"])
        if len(seen) == 1:
            return httpx2.Response(429, json={"error": {"message": "quota"}})
        return httpx2.Response(200, json={"ok": True})

    transport = PooledTransport2(
        pool, header="x-goog-api-key", wrapped=httpx2.MockTransport(answer)
    )
    async with httpx2.AsyncClient(transport=transport, base_url="https://g.test") as client:
        r = await client.post("/x", content=b"{}", headers={"x-goog-api-key": "placeholder"})
    assert r.status_code == 200
    assert seen == [FAKE_KEYS[0], FAKE_KEYS[1]]


# ---------------------------------------------------------------- through the real SDKs


def groq_completion(text: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "openai/gpt-oss-20b",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


async def test_groq_model_rotates_past_a_rate_limited_key(pool: KeyPool):
    def answer(key: str, attempt: int) -> httpx.Response:
        if key == FAKE_KEYS[0]:
            return limited("30", {"error": {"message": "rate limit", "type": "tokens"}})
        return httpx.Response(200, json=groq_completion("namaste"))

    upstream = Upstream(answer)
    model = build_model(
        "groq:openai/gpt-oss-20b", pool=pool, transport=httpx.MockTransport(upstream)
    )
    result = await Agent(model).run("hi")
    assert result.output == "namaste"
    assert upstream.keys == [FAKE_KEYS[0], FAKE_KEYS[1]]


async def test_groq_model_all_keys_cooling_raises_a_keyless_429(
    pool: KeyPool, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    upstream = Upstream(lambda key, n: limited("45"))
    model = build_model(
        "groq:openai/gpt-oss-20b", pool=pool, transport=httpx.MockTransport(upstream)
    )
    with pytest.raises(ModelHTTPError) as e:
        await Agent(model).run("hi")
    assert e.value.status_code == 429
    assert "cooling down" in str(e.value)
    assert upstream.keys == FAKE_KEYS  # no SDK retries on top of the pool's own
    shown = str(e.value) + repr(e.value) + repr(e.value.body) + caplog.text + repr(model)
    for key in FAKE_KEYS:
        assert key not in shown


def gemini_reply(text: str) -> dict[str, Any]:
    return {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
        ],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
        "modelVersion": "gemini-3.5-flash-lite",
    }


async def test_google_model_uses_the_pool(fake_clock: FakeClock):
    google_pool = KeyPool(["AIza_fake_1", "AIza_fake_2"], provider="google", clock=fake_clock)
    seen: list[str] = []
    urls: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers["x-goog-api-key"])
        urls.append(str(request.url))
        if len(seen) == 1:
            return httpx2.Response(
                429,
                json={
                    "error": {
                        "code": 429,
                        "message": "Resource has been exhausted (e.g. check quota).",
                        "status": "RESOURCE_EXHAUSTED",
                    }
                },
            )
        return httpx2.Response(200, json=gemini_reply("hello"))

    model = build_model(
        "google:gemini-3.5-flash-lite", pool=google_pool, transport=httpx2.MockTransport(answer)
    )
    result = await Agent(model).run("hi")
    assert result.output == "hello"
    assert seen == ["AIza_fake_1", "AIza_fake_2"]
    assert all("AIza" not in url for url in urls)  # keys travel in a header, never the URL


async def test_google_model_all_keys_cooling(fake_clock: FakeClock):
    google_pool = KeyPool(["AIza_fake_1"], provider="google", clock=fake_clock)

    def answer(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})

    model = build_model(
        "google:gemini-3.5-flash-lite", pool=google_pool, transport=httpx2.MockTransport(answer)
    )
    with pytest.raises(ModelHTTPError) as e:
        await Agent(model).run("hi")
    assert e.value.status_code == 429 and "cooling down" in str(e.value)
    assert "AIza_fake_1" not in str(e.value) + repr(e.value)


# ---------------------------------------------------------------- fallback


def category_error(category: Any, status: int) -> ModelHTTPError:
    return ModelHTTPError.for_category(category, status_code=status, model_name="primary")


@pytest.mark.parametrize(
    ("error", "falls_back"),
    [
        (ModelHTTPError(503, "primary"), True),
        (ModelHTTPError(500, "primary"), True),
        (ModelHTTPError(502, "primary"), True),
        (ModelHTTPError(504, "primary"), True),
        (ModelHTTPError(429, "primary"), True),  # every key cooling down
        (ModelHTTPError(413, "primary"), True),  # Groq: request above the tokens-per-minute
        (ModelHTTPError(408, "primary"), True),
        (ModelHTTPError(404, "primary"), True),  # the model is not served for these keys
        (ModelHTTPError(401, "primary"), True),
        (ModelHTTPError(403, "primary"), True),
        (category_error(ModelUnavailableError, 503), True),
        (category_error(ModelQuotaExceededError, 400), True),  # Gemini: enable billing
        (ModelConnectionError("primary", "connection refused"), True),
        (ModelTimeoutError("primary", "read timed out"), True),
        (ModelRequestTimeout("primary", 45, setting="first_event_timeout"), True),
        # A response with nothing in it, or one that does not fit the API: ModelAPIErrors
        # (and UnexpectedModelBehaviors), which another model may well answer.
        (ModelEmptyResponseError("primary", "no choices"), True),
        (ModelInvalidResponseError("primary", "not the API's schema"), True),
        # A request the provider refuses as invalid fails the same way on the fallback.
        (ModelHTTPError(400, "primary"), False),
        (ModelHTTPError(422, "primary"), False),
        # Groq's 400 for its own model's garbled output: the request was fine.
        (ModelHTTPError(400, "primary", body={"error": {"code": "output_parse_failed"}}), True),
        (ModelHTTPError(400, "primary", body={"error": {"code": "tool_use_failed"}}), True),
        (ModelHTTPError(400, "primary", body={"error": {"code": "json_validate_failed"}}), True),
        (ModelHTTPError(400, "primary", body={"error": {"code": "other"}}), False),
        (ModelHTTPError(400, "primary", body={"error": "text"}), False),
        (ModelRequestRejectedError("primary", "invalid tool schema"), False),
        (UnexpectedModelBehavior("bad output"), False),
        (RuntimeError("a bug"), False),
    ],
)
def test_which_errors_fall_back(error: Exception, falls_back: bool):
    assert should_fall_back(error) is falls_back


def _failing(status: int, calls: list[str]) -> FunctionModel:
    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append("primary")
        raise ModelHTTPError(status, "primary", body={"error": "unavailable"})

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append("primary")
        raise ModelHTTPError(status, "primary", body={"error": "unavailable"})
        yield ""  # pragma: no cover - makes this an async generator

    return FunctionModel(respond, stream_function=stream, model_name="primary")


def _serving(calls: list[str]) -> FunctionModel:
    """Calls a `ping` tool once, then says what it got."""

    def called_ping(messages: list[ModelMessage]) -> bool:
        return any(
            isinstance(part, ToolReturnPart) for m in messages for part in getattr(m, "parts", [])
        )

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append("fallback")
        if called_ping(messages):
            return ModelResponse(parts=[TextPart("pong, from the fallback")])
        return ModelResponse(parts=[ToolCallPart("ping", {}, tool_call_id="c1")])

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        calls.append("fallback")
        if called_ping(messages):
            yield "pong, "
            yield "from the fallback"
        else:
            yield {0: DeltaToolCall(name="ping", json_args="{}", tool_call_id="c1")}

    return FunctionModel(respond, stream_function=stream, model_name="fallback")


def _ping_agent(model: Model) -> tuple[Agent[None, str], list[bool]]:
    agent: Agent[None, str] = Agent(model)
    pinged: list[bool] = []

    @agent.tool_plain
    def ping() -> str:
        pinged.append(True)
        return "pong"

    return agent, pinged


async def test_a_503_on_the_primary_is_served_by_the_fallback(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO)
    calls: list[str] = []
    agent, pinged = _ping_agent(with_fallback(_failing(503, calls), _serving(calls)))
    with served_models() as served:
        result = await agent.run("ping it")
    assert result.output == "pong, from the fallback"
    assert pinged == [True]  # tool calling works through the fallback
    assert calls == ["primary", "fallback", "primary", "fallback"]
    assert served == ["fallback", "fallback"]
    assert "primary" in caplog.text and "503" in caplog.text


async def test_the_fallback_streams_with_tool_calls():
    calls: list[str] = []
    agent, pinged = _ping_agent(with_fallback(_failing(503, calls), _serving(calls)))
    texts: list[str] = []
    with served_models() as served:
        async with agent.run_stream_events("ping it") as run:
            async for event in run:
                if isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                    texts.append(event.delta.content_delta)
                elif isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                    texts.append(event.part.content)
    assert "".join(texts) == "pong, from the fallback"
    assert pinged == [True]
    assert served == ["fallback", "fallback"]


async def test_a_validation_error_does_not_fall_back():
    calls: list[str] = []
    agent, _ = _ping_agent(with_fallback(_failing(400, calls), _serving(calls)))
    with pytest.raises(ModelHTTPError) as e:
        await agent.run("ping it")
    assert e.value.status_code == 400
    assert calls == ["primary"]


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses between rounds of a chain; none of them really sleeps."""
    asked: list[float] = []

    async def note(seconds: float) -> None:
        asked.append(seconds)

    monkeypatch.setattr(genie_models, "_pause", note)
    return asked


async def test_when_both_keep_failing_the_run_fails(pauses: list[float]):
    calls: list[str] = []
    agent, _ = _ping_agent(with_fallback(_failing(503, calls), _failing(502, calls)))
    with pytest.raises(FallbackExceptionGroup):
        await agent.run("ping it")
    assert pauses == list(ROUND_PAUSES)
    assert calls == ["primary", "primary"] * (1 + len(ROUND_PAUSES))


async def test_when_both_refuse_for_good_there_is_no_second_round(pauses: list[float]):
    calls: list[str] = []
    agent, _ = _ping_agent(with_fallback(_failing(401, calls), _failing(404, calls)))
    with pytest.raises(FallbackExceptionGroup):
        await agent.run("ping it")
    assert pauses == [] and calls == ["primary", "primary"]


@pytest.mark.parametrize("streamed", [True, False])
async def test_a_chain_that_fails_for_a_moment_is_asked_again(pauses: list[float], streamed: bool):
    """One bad second at every provider is a pause for the user, not an error."""
    tries: list[str] = []

    def fail_twice(name: str) -> None:
        tries.append(name)
        if len(tries) <= 2:
            raise ModelHTTPError(503, name)

    def model(name: str) -> FunctionModel:
        async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            fail_twice(name)
            return ModelResponse(parts=[TextPart("hello")])

        async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
            fail_twice(name)
            yield "hello"

        return FunctionModel(respond, stream_function=stream, model_name=name)

    agent = Agent(with_fallback(model("a"), model("b")))
    if streamed:
        async with agent.run_stream("hi") as run:
            assert await run.get_output() == "hello"
    else:
        assert (await agent.run("hi")).output == "hello"
    assert tries == ["a", "b", "a"] and pauses == [ROUND_PAUSES[0]]


async def test_a_failure_after_the_first_words_is_not_asked_again(pauses: list[float]):
    async def breaks(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        yield "Your order "
        raise ModelHTTPError(503, "breaks")

    async def never(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("streamed only")  # pragma: no cover

    def model(name: str) -> FunctionModel:
        return FunctionModel(never, stream_function=breaks, model_name=name)

    with pytest.raises(ModelHTTPError):
        async with Agent(with_fallback(model("a"), model("b"))).run_stream("hi") as run:
            await run.get_output()
    assert pauses == []


async def test_the_chain_tries_each_fallback_in_order():
    calls: list[str] = []
    model = with_fallback(_failing(503, calls), _failing(429, calls), _serving(calls))
    assert isinstance(model, FallbackModel) and len(model.models) == 3
    agent, pinged = _ping_agent(model)
    with served_models() as served:
        result = await agent.run("ping it")
    assert result.output == "pong, from the fallback"
    assert pinged == [True]
    # Each request: the first two fail, the third serves.
    assert calls == ["primary", "primary", "fallback"] * 2
    assert served == ["fallback", "fallback"]


async def test_a_primary_with_no_first_event_in_time_falls_back():
    calls: list[str] = []

    async def stuck(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append("primary")
        await asyncio.sleep(30)
        yield "too late"  # pragma: no cover

    async def never(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("streamed only")  # pragma: no cover

    primary = FunctionModel(
        never, stream_function=stuck, model_name="primary", settings={"first_event_timeout": 0.05}
    )
    agent, _ = _ping_agent(with_fallback(primary, _serving(calls)))
    with served_models() as served:
        async with agent.run_stream_events("ping it") as run:
            async for _ in run:
                pass
    assert calls[:2] == ["primary", "fallback"]
    assert served[-1] == "fallback"


async def test_a_model_that_was_too_slow_is_skipped_for_a_while(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []

    async def stuck(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append("primary")
        await asyncio.sleep(30)
        yield "too late"  # pragma: no cover

    async def never(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("streamed only")  # pragma: no cover

    primary = FunctionModel(
        never, stream_function=stuck, model_name="primary", settings={"first_event_timeout": 0.05}
    )
    agent, _ = _ping_agent(with_fallback(primary, _serving(calls)))

    async def ask() -> list[str]:
        calls.clear()
        with served_models() as served:
            async with agent.run_stream_events("ping it") as run:
                async for _ in run:
                    pass
        assert served and set(served) == {"fallback"}
        return calls

    monkeypatch.setattr(genie_models, "SLOW_MODEL_REST_SECONDS", 0.5)
    # Two model calls in the first turn: only the first one waits for the slow model.
    assert (await ask()).count("primary") == 1
    assert "primary" not in await ask()
    # It is tried again once its rest is over.
    await asyncio.sleep(0.5)
    assert "primary" in await ask()


async def test_a_resting_model_is_still_the_last_resort(monkeypatch: pytest.MonkeyPatch):
    """Slow is better than nothing: with every other model failing, the slow one is asked."""
    monkeypatch.setattr(genie_models, "ROUND_PAUSES", ())
    calls: list[str] = []
    slow_now = True

    async def sometimes_stuck(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        calls.append("slow")
        if slow_now:
            await asyncio.sleep(30)
        yield "here at last"

    async def never(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("streamed only")  # pragma: no cover

    slow = FunctionModel(
        never,
        stream_function=sometimes_stuck,
        model_name="slow",
        settings={"first_event_timeout": 0.05},
    )
    chain = with_fallback(slow, _failing(429, calls))
    agent = Agent(chain)

    async def ask() -> str:
        async with agent.run_stream("hi") as run:
            return await run.get_output()

    with pytest.raises(FallbackExceptionGroup):
        await ask()
    slow_now = False
    calls.clear()
    assert await ask() == "here at last"
    assert calls == ["primary", "slow"]


def test_built_models_wait_a_bounded_time_for_their_first_event(pool: KeyPool):
    model = build_model("groq:openai/gpt-oss-120b", pool=pool)
    assert model.settings is not None
    assert model.settings.get("first_event_timeout") == FIRST_EVENT_TIMEOUT_SECONDS
    assert 10 <= FIRST_EVENT_TIMEOUT_SECONDS <= 120


def test_with_no_fallback_the_primary_is_used_as_is():
    primary = _serving([])
    assert with_fallback(primary, None) is primary


def test_resolve_with_fallback(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GROQ_API_KEYS", ",".join(FAKE_KEYS))
    settings_env.setenv("GEMINI_API_KEYS", "AIza_fake_a")
    model = resolve_with_fallback("google:gemini-3-flash-preview", "groq:openai/gpt-oss-120b")
    assert isinstance(model, FallbackModel)
    primary, fallback = model.models
    assert isinstance(primary, GoogleModel) and primary.model_name == "gemini-3-flash-preview"
    assert isinstance(fallback, GroqModel) and fallback.model_name == "openai/gpt-oss-120b"
    # Built once per process, and the parts are the registry's own models.
    assert (
        resolve_with_fallback("google:gemini-3-flash-preview", "groq:openai/gpt-oss-120b") is model
    )
    assert primary is resolve_model("google:gemini-3-flash-preview")
    # No fallback, or the same spec twice: the primary alone.
    assert resolve_with_fallback("google:gemini-3-flash-preview", None) is primary
    assert (
        resolve_with_fallback("google:gemini-3-flash-preview", "google:gemini-3-flash-preview")
        is primary
    )


def test_resolve_with_a_fallback_chain(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GROQ_API_KEYS", ",".join(FAKE_KEYS))
    settings_env.setenv("GEMINI_API_KEYS", "AIza_fake_a")
    chain = "google:gemini-3.1-flash-lite, groq:openai/gpt-oss-120b"
    model = resolve_with_fallback("google:gemini-3-flash-preview", chain)
    assert isinstance(model, FallbackModel)
    assert [m.model_name for m in model.models] == [
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite",
        "openai/gpt-oss-120b",
    ]
    same = ["google:gemini-3.1-flash-lite", "groq:openai/gpt-oss-120b"]
    assert resolve_with_fallback("google:gemini-3-flash-preview", same) is model


def test_a_fallback_without_keys_is_skipped_with_a_warning(
    settings_env: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    settings_env.setenv("GEMINI_API_KEYS", "AIza_fake_a")
    settings_env.setenv("GROQ_API_KEYS", "")
    model = resolve_with_fallback("google:gemini-3-flash-preview", "groq:openai/gpt-oss-120b")
    assert isinstance(model, GoogleModel)
    assert "GROQ_API_KEYS" in caplog.text


def test_a_chain_keeps_the_fallbacks_that_have_keys(
    settings_env: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    settings_env.setenv("GEMINI_API_KEYS", "AIza_fake_a")
    settings_env.setenv("GROQ_API_KEYS", "")
    model = resolve_with_fallback(
        "google:gemini-3-flash-preview",
        "groq:openai/gpt-oss-120b,google:gemini-3.1-flash-lite",
    )
    assert isinstance(model, FallbackModel)
    assert [m.model_name for m in model.models] == [
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite",
    ]
    assert "GROQ_API_KEYS" in caplog.text and "AIza_fake_a" not in caplog.text


def test_genie_and_intent_models_come_from_the_settings(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("GROQ_API_KEYS", ",".join(FAKE_KEYS))
    settings_env.setenv("GEMINI_API_KEYS", "AIza_fake_a")
    settings_env.setenv("GENIE_MODEL", "google:gemini-3-flash-preview")
    settings_env.setenv(
        "GENIE_FALLBACK_MODEL", "google:gemini-3.1-flash-lite,groq:openai/gpt-oss-120b"
    )
    settings_env.setenv("GENIE_INTENT_MODEL", "google:gemini-3.1-flash-lite")
    settings_env.setenv("GENIE_INTENT_FALLBACK_MODEL", "")
    genie = genie_model()
    assert isinstance(genie, FallbackModel)
    assert [m.model_name for m in genie.models] == [
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite",
        "openai/gpt-oss-120b",
    ]
    intent = genie_intent_model()
    assert isinstance(intent, GoogleModel) and intent.model_name == "gemini-3.1-flash-lite"


async def test_a_gemini_503_is_served_by_groq_through_the_real_sdks(fake_clock: FakeClock):
    google_calls: list[str] = []

    def gemini(request: httpx2.Request) -> httpx2.Response:
        google_calls.append(str(request.url))
        return httpx2.Response(
            503,
            json={"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}},
        )

    groq_upstream = Upstream(lambda key, n: httpx.Response(200, json=groq_completion("namaste")))
    primary = build_model(
        "google:gemini-3-flash-preview",
        pool=KeyPool(["AIza_fake_1"], provider="google", clock=fake_clock),
        transport=httpx2.MockTransport(gemini),
    )
    fallback = build_model(
        "groq:openai/gpt-oss-120b",
        pool=KeyPool(FAKE_KEYS, provider="groq", clock=fake_clock),
        transport=httpx.MockTransport(groq_upstream),
    )
    with served_models() as served:
        result = await Agent(with_fallback(primary, fallback)).run("hi")
    assert result.output == "namaste"
    assert google_calls and groq_upstream.keys == [FAKE_KEYS[0]]
    assert served == ["openai/gpt-oss-20b"]  # the name the provider answered with


# ---------------------------------------------------------------- mock_model


@pytest.fixture
def allow_mocks(settings_env: pytest.MonkeyPatch) -> None:
    settings_env.setenv("ALLOW_MOCK_MODELS", "1")
    get_settings.cache_clear()


async def test_a_mock_step_can_fail_on_the_primary_and_be_served_by_the_fallback(
    allow_mocks: None,
):
    model = mock_model(
        [
            MockStep(tool_calls=[MockToolCall(name="ping")], primary_fails_with=503),
            MockStep(text="done"),
        ]
    )
    assert isinstance(model, FallbackModel)
    agent, pinged = _ping_agent(model)
    with served_models() as served:
        assert (await agent.run("go")).output == "done"
    assert pinged == [True]
    assert served == ["mock-fallback", "mock"]


def test_a_mock_model_without_failures_is_a_plain_mock(allow_mocks: None):
    model = mock_model([MockStep(text="hi")])
    assert not isinstance(model, FallbackModel) and model.model_name == "mock"


@pytest.mark.parametrize("status", [200, 399, 600])
def test_a_mock_failure_must_be_an_http_error_status(status: int):
    with pytest.raises(ValueError):
        MockStep(text="x", primary_fails_with=status)


def test_mock_model_is_refused_unless_allowed(settings_env: pytest.MonkeyPatch):
    for value in ("0", "false"):
        settings_env.setenv("ALLOW_MOCK_MODELS", value)
        get_settings.cache_clear()
        with pytest.raises(RuntimeError, match="ALLOW_MOCK_MODELS"):
            mock_model([MockStep(text="hi")])


async def test_mock_model_plays_its_steps_in_order(allow_mocks: None):
    calls: list[dict[str, Any]] = []
    agent = Agent(
        mock_model(
            [
                MockStep(tool_calls=[MockToolCall(name="add", args={"a": 2, "b": 3})]),
                MockStep(text="2 + 3 = 5"),
            ]
        )
    )

    @agent.tool_plain
    def add(a: int, b: int) -> int:
        calls.append({"a": a, "b": b})
        return a + b

    result = await agent.run("add 2 and 3")
    assert result.output == "2 + 3 = 5"
    assert calls == [{"a": 2, "b": 3}]


async def test_mock_model_text_and_tool_calls_in_one_step(allow_mocks: None):
    agent = Agent(
        mock_model(
            [
                MockStep(text="Looking.", tool_calls=[MockToolCall(name="ping")]),
                MockStep(text="done"),
            ]
        )
    )
    pinged: list[bool] = []

    @agent.tool_plain
    def ping() -> str:
        pinged.append(True)
        return "pong"

    assert (await agent.run("go")).output == "done"
    assert pinged == [True]


async def test_mock_model_streams(allow_mocks: None):
    agent = Agent(
        mock_model(
            [
                MockStep(tool_calls=[MockToolCall(name="ping")]),
                MockStep(text="streamed answer"),
            ]
        )
    )

    @agent.tool_plain
    def ping() -> str:
        return "pong"

    async with agent.run_stream("go") as run:
        assert await run.get_output() == "streamed answer"


async def test_mock_model_runs_out_loudly(allow_mocks: None):
    agent = Agent(mock_model([MockStep(tool_calls=[MockToolCall(name="ping")])]))

    @agent.tool_plain
    def ping() -> str:
        return "pong"

    with pytest.raises(RuntimeError, match="no step 2"):
        await agent.run("go")


def test_mock_step_needs_text_or_tool_calls():
    with pytest.raises(ValueError):
        MockStep()


async def test_mock_model_streams_text_and_tool_calls_in_one_step(allow_mocks: None):
    agent = Agent(
        mock_model(
            [
                MockStep(text="Checking. ", tool_calls=[MockToolCall(name="ping")]),
                MockStep(text="all good"),
            ]
        )
    )
    pinged: list[bool] = []

    @agent.tool_plain
    def ping() -> str:
        pinged.append(True)
        return "pong"

    async with agent.iter("go") as run:
        async for node in run:
            if Agent.is_model_request_node(node):
                async with node.stream(run.ctx) as stream:
                    async for _ in stream:
                        pass
    assert run.result is not None and run.result.output == "all good"
    assert pinged == [True]


async def test_the_suite_refuses_real_provider_calls():
    from tests.conftest import ProviderCallRefused

    async with httpx.AsyncClient() as client:
        with pytest.raises(ProviderCallRefused):
            await client.get("https://api.groq.com/openai/v1/models")
    async with httpx2.AsyncClient() as client2:
        with pytest.raises(ProviderCallRefused):
            await client2.get("https://generativelanguage.googleapis.com/v1beta/models")
    async with httpx.AsyncClient() as client:
        with pytest.raises(ProviderCallRefused):
            await client.get("https://api.open-meteo.com/v1/forecast")


# --- what a turn's trace notes of its model calls ---------------------------------------------


async def _run_either_way(agent: Agent[None, str], streamed: bool) -> None:
    if streamed:
        async with agent.run_stream_events("my secret words") as run:
            async for _ in run:
                pass
    else:
        await agent.run("my secret words")


@pytest.mark.parametrize("streamed", [True, False])
async def test_a_traced_chain_notes_every_attempt(streamed: bool):
    chain = with_fallback(_failing(503, []), _serving([]))
    agent, _ = _ping_agent(TracedModel(chain))
    noted: list[dict[str, Any]] = []
    with model_calls_into(noted), served_models() as served:
        await _run_either_way(agent, streamed)
    failed, served_call = ("primary", "ModelHTTPError 503"), ("fallback", None)
    assert [(c["model"], c["failure"]) for c in noted] == [failed, served_call] * 2
    assert served == ["fallback", "fallback"]  # tracing hides nothing from the rest
    assert all(c["ms"] >= 0 for c in noted)
    assert noted[1]["output_tokens"] > 0 and noted[0]["output_tokens"] == 0
    assert "secret" not in str(noted) and "unavailable" not in str(noted)


@pytest.mark.parametrize("streamed", [True, False])
async def test_a_traced_chain_that_fails_notes_every_round(pauses: list[float], streamed: bool):
    chain = with_fallback(_failing(503, []), _failing(502, []))
    agent, _ = _ping_agent(TracedModel(chain))
    noted: list[dict[str, Any]] = []
    with model_calls_into(noted), pytest.raises(FallbackExceptionGroup):
        await _run_either_way(agent, streamed)
    round_ = ["ModelHTTPError 503", "ModelHTTPError 502"]
    assert [c["failure"] for c in noted] == round_ * (1 + len(ROUND_PAUSES))


@pytest.mark.parametrize("breaks_off", [True, False])
async def test_a_traced_single_model_notes_its_failure(allow_mocks: None, breaks_off: bool):
    steps = [MockStep(text="Your order", breaks_off=True)] if breaks_off else []
    noted: list[dict[str, Any]] = []
    with model_calls_into(noted), pytest.raises(Exception):  # noqa: B017, PT011
        await _run_either_way(Agent(TracedModel(mock_model(steps))), True)
    (call,) = noted
    assert call["failure"] == ("ModelHTTPError 503" if breaks_off else "RuntimeError")


async def test_a_traced_model_outside_a_turn_notes_nothing():
    agent, _ = _ping_agent(TracedModel(_serving([])))
    assert (await agent.run("hi")).output == "pong, from the fallback"
