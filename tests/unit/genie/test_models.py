"""Model registry: provider specs, the per-provider key pool, and the test-only mock model.

Every request here goes to a fake transport with fake keys: no test talks to Groq or Google.
"""

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import httpx2
import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.groq import GroqModel

from twiggy.config import Settings, get_settings
from twiggy.genie.models import (
    DEFAULT_COOLDOWN_SECONDS,
    KeyPool,
    MockStep,
    MockToolCall,
    PooledTransport,
    PooledTransport2,
    build_model,
    clear_model_cache,
    mock_model,
    resolve_model,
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


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def pool(fake_clock: FakeClock) -> KeyPool:
    return KeyPool(FAKE_KEYS, provider="groq", clock=fake_clock)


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


def test_default_model_ids_are_groq():
    settings = Settings.model_construct()  # defaults only, no .env or environment
    for spec in (settings.GENIE_MODEL, settings.GENIE_INTENT_MODEL, settings.EVAL_JUDGE_MODEL):
        assert spec.startswith("groq:"), spec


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
    fake_clock.advance(19)
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 429 and upstream.keys == []
    assert r.headers["retry-after"] == "1"
    fake_clock.advance(1)
    upstream.answer = ok
    assert (await post(transport_for(pool, upstream))).status_code == 200
    assert upstream.keys == [FAKE_KEYS[1]]


async def test_other_errors_do_not_cool_keys(pool: KeyPool):
    upstream = Upstream(lambda key, n: httpx.Response(500, json={"error": {"message": "boom"}}))
    r = await post(transport_for(pool, upstream))
    assert r.status_code == 500 and upstream.keys == [FAKE_KEYS[0]]
    assert pool.available_slots() == [0, 1, 2]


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


# ---------------------------------------------------------------- mock_model


@pytest.fixture
def allow_mocks(settings_env: pytest.MonkeyPatch) -> None:
    settings_env.setenv("ALLOW_MOCK_MODELS", "1")
    get_settings.cache_clear()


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
