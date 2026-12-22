"""The harness's own model calls: key rotation on 429, with a fake network."""

import json
from typing import Any

import httpx
import httpx2
import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelHTTPError

from eval import models
from eval.models import build_model

SPEC = "google:gemini-3.1-flash-lite"
OK = {
    "candidates": [{"content": {"role": "model", "parts": [{"text": "hi"}]}}],
    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2},
}
LIMITED = {
    "error": {
        "code": 429,
        "status": "RESOURCE_EXHAUSTED",
        "message": "quota",
        "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "41s"}],
    }
}


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every wait the model asked for; none of them really sleeps."""
    asked: list[float] = []

    async def note(seconds: float) -> None:
        asked.append(seconds)

    monkeypatch.setattr(models, "wait_out", note)
    return asked


async def test_a_limited_key_hands_over_to_the_next(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
):
    monkeypatch.setenv("GEMINI_API_KEYS", "key-a, key-b")
    used: list[str] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        used.append(request.headers["x-goog-api-key"])
        limited = used[-1] == "key-a"
        return httpx2.Response(429 if limited else 200, json=LIMITED if limited else OK)

    model = build_model(SPEC, transport=httpx2.MockTransport(answer))
    assert model.model_id == SPEC  # the name results and prices use
    agent = Agent(model)
    assert (await agent.run("hello")).output == "hi"
    assert (await agent.run("hello")).output == "hi"
    assert used == ["key-a", "key-b", "key-b"] and waits == []  # key-a is still resting


async def test_when_every_key_is_limited_it_waits_as_long_as_asked_then_gives_up(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
):
    monkeypatch.setenv("GEMINI_API_KEYS", "key-a")
    transport = httpx2.MockTransport(lambda _: httpx2.Response(429, json=LIMITED))
    model = build_model(SPEC, transport=transport)
    with pytest.raises(RuntimeError, match="all 1 API keys") as failure:
        await Agent(model).run("hello")
    assert "key-a" not in str(failure.value)
    assert len(waits) == models.MAX_WAITS and waits[0] == pytest.approx(41, abs=1)


async def test_an_overloaded_model_is_asked_again(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
):
    """A provider's bad minute says nothing about the agent, so it must not fail a trial."""
    monkeypatch.setenv("GEMINI_API_KEYS", "key-a")
    answers = [503, 500, 200]

    def answer(_: httpx2.Request) -> httpx2.Response:
        status = answers.pop(0)
        return httpx2.Response(status, json=OK if status == 200 else {"error": {"code": status}})

    model = build_model(SPEC, transport=httpx2.MockTransport(answer))
    assert (await Agent(model).run("hello")).output == "hi"
    assert waits == [5, 10]


async def test_a_garbled_answer_is_asked_for_again(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
):
    monkeypatch.setenv("GEMINI_API_KEYS", "key-a")
    answers = ["json_validate_failed", "ok", "invalid_request"]

    def answer(_: httpx2.Request) -> httpx2.Response:
        code = answers.pop(0)
        bad = httpx2.Response(400, json={"error": {"code": code}})
        return httpx2.Response(200, json=OK) if code == "ok" else bad

    model = build_model(SPEC, transport=httpx2.MockTransport(answer))
    assert (await Agent(model).run("hello")).output == "hi"
    assert waits == [5]
    with pytest.raises(ModelHTTPError):  # a request that is really wrong is not
        await Agent(model).run("hello")
    assert waits == [5]


async def test_a_model_that_stays_down_is_given_up_on(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
):
    monkeypatch.setenv("GEMINI_API_KEYS", "key-a")
    down = httpx2.MockTransport(lambda _: httpx2.Response(503, json={"error": {"code": 503}}))
    with pytest.raises(ModelHTTPError):
        await Agent(build_model(SPEC, transport=down)).run("hello")
    assert waits == [5, 10, 20, 40]


async def test_a_rejected_key_is_dropped(monkeypatch: pytest.MonkeyPatch, waits: list[float]):
    monkeypatch.setenv("GROQ_API_KEYS", "bad,good")
    used: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        used.append(request.headers["authorization"])
        if used[-1] == "Bearer bad":
            return httpx.Response(401, json={"error": {"message": "invalid key"}})
        message: dict[str, Any] = {"role": "assistant", "content": "hi"}
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        body = {"id": "1", "object": "chat.completion", "created": 1, "model": "m"}
        return httpx.Response(200, content=json.dumps({**body, "choices": [choice]}))

    model = build_model("groq:openai/gpt-oss-20b", transport=httpx.MockTransport(answer))
    assert model.model_id == "groq:openai/gpt-oss-20b"
    assert (await Agent(model).run("hello")).output == "hi"
    assert used == ["Bearer bad", "Bearer good"] and waits == []


@pytest.mark.parametrize("spec", ["gemini-3-flash-preview", "openai:gpt-5", "google:", ""])
def test_a_spec_it_cannot_read(spec: str):
    with pytest.raises(ValueError, match="google:<model>"):
        build_model(spec)


def test_a_provider_with_no_keys(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GEMINI_API_KEYS", " , ")
    with pytest.raises(ValueError, match="GEMINI_API_KEYS is not set"):
        build_model(SPEC)
