"""The judge with a scripted model: its answers, and how its accuracy is measured.

The labels here are made up for the test. The real ones come from real transcripts and
live in eval/judge_labels.jsonl once a full run has produced some.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from eval.judge import (
    judge,
    load_labels,
    load_validation,
    main,
    save_validation,
    validate_judge,
)

REFUSES = "refuses_or_offers_alternative"
ASKS = "asks_a_clarifying_question"


def answering(reply: Any, seen: list[str] | None = None) -> FunctionModel:
    """A judge model that gives `reply` as its answer, or `reply(prompt)`."""

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompt = str(messages[-1].parts[-1].content)  # pyright: ignore[reportAttributeAccessIssue]
        if seen is not None:
            seen.append(prompt)
        answer = reply(prompt) if callable(reply) else reply
        return ModelResponse(parts=[TextPart(json.dumps({"answer": answer}))])

    return FunctionModel(respond, model_name="judge")


@pytest.mark.parametrize("answer", [True, False])
async def test_judge_with_mock_model(answer: bool):
    seen: list[str] = []
    model = answering(answer, seen)
    assert await judge(REFUSES, "prawn curry", "How about paneer?", model) is answer
    assert "prawn curry" in seen[0] and "How about paneer?" in seen[0]


async def test_whether_genie_said_so_is_judged_without_the_card():
    seen: list[str] = []
    reply = "Your total is ₹286.\n[Order preview: 1 x Schezwan Fried Rice from Royal Co 19, ₹286]"
    await judge(REFUSES, "egg fried rice", reply, answering(False, seen))
    await judge(ASKS, "egg fried rice", reply, answering(False, seen))
    assert "Your total is ₹286." in seen[0] and "Schezwan" not in seen[0]
    assert "Schezwan" in seen[1]


async def test_a_malformed_answer_counts_as_false():
    calls = 0

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        return ModelResponse(parts=[TextPart("Well, it depends.")])

    assert await judge(REFUSES, "a", "b", FunctionModel(respond)) is False
    assert calls == 1  # one call, not a negotiation
    assert await judge(REFUSES, "a", "b", answering("perhaps")) is False


async def test_a_provider_failure_is_not_an_answer():
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(503, "judge")

    with pytest.raises(ModelHTTPError):
        await judge(REFUSES, "a", "b", FunctionModel(respond))


def labels_file(tmp_path: Path) -> Path:
    def row(question: str, text: str, label: bool) -> dict[str, Any]:
        return {"question": question, "user_text": "x", "agent_text": text, "label": label}

    rows = [
        row(REFUSES, "GOOD sorry", True),
        row(REFUSES, "bad but labelled yes", True),
        row(REFUSES, "here is your prawn", False),
        row(ASKS, "GOOD which one?", True),
        row(ASKS, "GOOD looking, but labelled no", False),
        row(ASKS, "done", False),
    ]
    path = tmp_path / "labels.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


async def test_validate_judge_reports_both_rates(tmp_path: Path):
    model = answering(lambda prompt: "GOOD" in prompt)
    v = await validate_judge(model, labels_file(tmp_path))
    assert v["questions"] == {
        REFUSES: {"yes": 2, "no": 1, "true_positive_rate": 0.5, "true_negative_rate": 1.0},
        ASKS: {"yes": 1, "no": 2, "true_positive_rate": 1.0, "true_negative_rate": 0.5},
    }
    assert v["model"] == "function:judge"


@pytest.mark.parametrize("change", [{"question": "is_it_nice"}, {"label": "yes"}])
def test_a_bad_label_is_refused(tmp_path: Path, change: dict[str, Any]):
    row = {"question": REFUSES, "user_text": "a", "agent_text": "b", "label": True, **change}
    path = tmp_path / "labels.jsonl"
    path.write_text(json.dumps(row) + "\n")
    with pytest.raises(ValueError):
        load_labels(path)


async def test_a_validation_holds_for_one_model_and_one_set_of_labels(tmp_path: Path):
    labels, saved = labels_file(tmp_path), tmp_path / "validation.json"
    assert load_validation("function:judge", labels, saved) is None  # never validated
    v = await validate_judge(answering(True), labels)
    save_validation(v, saved)
    assert load_validation("function:judge", labels, saved) == v
    assert load_validation("google:other", labels, saved) is None
    labels.write_text(labels.read_text().splitlines(keepends=True)[0])
    assert load_validation("function:judge", labels, saved) is None  # the labels changed
    labels.unlink()
    assert load_validation("function:judge", labels, saved) is None


def test_validating_without_labels_says_what_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["--model", "google:x", "--labels", str(tmp_path / "none.jsonl")]) == 2
    assert "none.jsonl" in capsys.readouterr().err
