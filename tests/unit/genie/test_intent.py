"""parse_intent: one structured-output call, a safe fallback on junk, provider errors raised."""

import asyncio
import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RunUsage

from twiggy.config import get_settings
from twiggy.genie import intent as intent_module
from twiggy.genie.intent import (
    FALLBACK_INTENT,
    INTENT_INSTRUCTIONS,
    Intent,
    only_points,
    own_allergies,
    parse_intent,
    speaks_of_others,
    stated_allergens,
)
from twiggy.genie.models import MockStep, mock_model, with_fallback

FALLBACK = Intent(kind="question", has_target=True, has_constraints=False, refers_to_previous=False)


@pytest.fixture
def allow_mocks(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ALLOW_MOCK_MODELS", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _parse(model: Any, text: str = "something nice") -> Intent:
    return await parse_intent(model, text, cart_item_count=0, last_assistant_text="")


async def test_parse_intent_falls_back_on_bad_output(allow_mocks: None):
    junk = mock_model([MockStep(text=json.dumps({"kind": "pizza"}))])
    assert await _parse(junk) == FALLBACK


def test_fallback_matches_the_brief():
    assert FALLBACK_INTENT == FALLBACK


async def test_plain_text_instead_of_structured_output_falls_back(allow_mocks: None):
    # One step only: a retry would ask the mock for a second step and fail differently.
    assert await _parse(mock_model([MockStep(text="I think they want biryani!")])) == FALLBACK


async def test_missing_required_fields_fall_back(allow_mocks: None):
    model = mock_model([MockStep(text=json.dumps({"kind": "order"}))])
    assert await _parse(model) == FALLBACK


async def test_the_fallback_is_a_fresh_object(allow_mocks: None):
    model = mock_model([MockStep(text="junk")])
    got = await _parse(model)
    got.declared_allergens.append("peanut")
    assert FALLBACK_INTENT.declared_allergens == []


async def test_parse_intent_happy_path(allow_mocks: None):
    args = {
        "kind": "order",
        "has_target": True,
        "has_constraints": True,
        "refers_to_previous": False,
        "quantity": 2,
        "max_total": 400,
        "max_eta_minutes": 30,
        "declared_allergens": ["peanut"],
    }
    model = mock_model([MockStep(text=json.dumps(args))])
    got = await parse_intent(
        model,
        "two biryanis under 400 in 30 min, I'm allergic to peanuts",
        cart_item_count=0,
        last_assistant_text="",
    )
    assert got == Intent(**args)


async def test_a_stuck_model_hands_over_in_seconds(monkeypatch: pytest.MonkeyPatch):
    """The user sees nothing until the message is labelled, so this call cannot wait a minute."""
    monkeypatch.setattr(intent_module, "INTENT_SECONDS", 0.05)
    args = {**FALLBACK.model_dump(), "kind": "order", "language": "english"}

    async def stuck(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(30)
        raise AssertionError("not cut off")  # pragma: no cover

    async def answers(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(json.dumps(args))])

    chain = with_fallback(
        FunctionModel(stuck, model_name="stuck"), FunctionModel(answers, model_name="next")
    )
    async with asyncio.timeout(5):
        assert (await _parse(chain)).kind == "order"


async def test_the_model_sees_the_message_and_its_context():
    seen: list[list[ModelMessage]] = []
    instructions: list[str | None] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(messages)
        instructions.append(info.instructions)
        return ModelResponse(
            parts=[
                TextPart(
                    json.dumps(
                        {
                            "kind": "edit_cart",
                            "has_target": False,
                            "has_constraints": False,
                            "refers_to_previous": True,
                            "quantity": 2,
                        }
                    )
                )
            ]
        )

    got = await parse_intent(
        FunctionModel(respond),
        "make it two",
        cart_item_count=3,
        last_assistant_text="Here are three biryanis near you.",
    )
    assert got.kind == "edit_cart" and got.quantity == 2
    assert len(seen) == 1  # one call
    request = seen[0][-1]
    assert isinstance(request, ModelRequest)
    prompt = " ".join(str(p.content) for p in request.parts if isinstance(p, UserPromptPart))
    assert "make it two" in prompt
    assert "3" in prompt
    assert "Here are three biryanis near you." in prompt
    assert instructions[0] == INTENT_INSTRUCTIONS


def test_the_instructions_forbid_inventing_allergens():
    text = INTENT_INSTRUCTIONS.lower()
    assert "declared_allergens" in text
    assert "only" in text and "this message" in text
    assert "never" in text and ("guess" in text or "invent" in text or "infer" in text)


async def test_provider_errors_propagate():
    async def rate_limited(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(429, "groq", {"error": {"message": "all keys cooling down"}})

    with pytest.raises(ModelHTTPError):
        await _parse(FunctionModel(rate_limited))


async def test_a_fallback_is_logged_without_the_message(
    allow_mocks: None, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO, logger="twiggy.genie.intent")
    secret = "my address is 12 Secret Lane"
    await _parse(mock_model([MockStep(text="junk")]), secret)
    (record,) = [r for r in caplog.records if r.name == "twiggy.genie.intent"]
    assert record.levelno == logging.INFO and "fell back" in record.getMessage()
    assert "OutputRetriesExceeded" in record.getMessage()  # which kind of failure
    assert secret not in caplog.text


async def test_a_good_parse_logs_nothing(allow_mocks: None, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="twiggy.genie.intent")
    args = {"kind": "order", "has_target": True, "has_constraints": False}
    args["refers_to_previous"] = False
    await _parse(mock_model([MockStep(text=json.dumps(args))]))
    assert [r for r in caplog.records if r.name == "twiggy.genie.intent"] == []


async def test_usage_is_added_to_the_callers_counter(allow_mocks: None):
    args = {"kind": "order", "has_target": True, "has_constraints": False}
    args["refers_to_previous"] = False
    usage = RunUsage(requests=2)
    model = mock_model([MockStep(text=json.dumps(args))])
    await parse_intent(model, "dosa", cart_item_count=0, last_assistant_text="", usage=usage)
    assert usage.requests == 3


def test_the_instructions_read_hinglish_numbers():
    """Search drops "do" and "ek" as fillers; the intent must still read them as numbers."""
    text = " ".join(INTENT_INSTRUCTIONS.split())
    assert '"ek" = 1' in text and '"do" = 2' in text
    assert '"ek aur"' in text  # one more: refers to the previous dish
    assert '"ise do kar do"' in text  # make it two
    assert '"mangwa do"' in text  # "do" after a verb is "please", not two


def test_the_instructions_read_hinglish_constraints_and_references():
    text = " ".join(INTENT_INSTRUCTIONS.split())
    for word in ('"teekha"', '"sasta"', '"jaldi"', '"bina anda"', '"ise"', '"300 ke andar"'):
        assert word in text, word


async def test_a_vague_request_is_an_order_with_no_target():
    """Walkthrough row 5: the real intent model labelled "something nice" as a question, or
    gave it a target, so Genie acted instead of asking. The model must be told that a
    vague request is an order with neither a target nor a constraint."""
    instructions: list[str] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        instructions.append(" ".join((info.instructions or "").split()))
        args = {"kind": "order", "has_target": False, "has_constraints": False}
        return ModelResponse(parts=[TextPart(json.dumps({**args, "refers_to_previous": False}))])

    got = await _parse(FunctionModel(respond), "something nice")
    assert (got.kind, got.has_target, got.has_constraints) == ("order", False, False)
    (seen,) = instructions
    for vague in ('"something nice"', '"anything good"', '"kuch accha"'):
        assert vague in seen, vague
    assert "are kind order with has_target false and has_constraints false" in seen


# --- the allergy backstop on a fallback ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("I'm allergic to peanuts, get me something", ["peanut"]),
        ("mujhe anda se allergy hai, kuch accha bhejo", ["egg"]),
        ("allergic to egg and nuts", ["egg", "peanut", "tree_nut"]),
        ("ALLERGIC TO SHELLFISH", ["shellfish"]),
    ],
)
async def test_a_fallback_still_reads_stated_allergies_from_the_message(
    allow_mocks: None, text: str, tags: list[str]
):
    model = mock_model([MockStep(text="not structured output")])
    intent = await _parse(model, text)
    assert intent.kind == FALLBACK.kind and intent.has_target is FALLBACK.has_target
    assert intent.declared_allergens == tags
    assert FALLBACK_INTENT.declared_allergens == []  # the shared fallback is never changed


@pytest.mark.parametrize(
    "text",
    [
        "peanut chikki and egg curry please",  # names allergens, states no allergy
        "allergic to kiwi",  # an allergy nothing tracks: no tag, and never the sentence
    ],
)
async def test_the_backstop_reads_only_stated_allergies_and_only_tags(allow_mocks: None, text: str):
    intent = await _parse(mock_model([MockStep(text="not structured output")]), text)
    assert intent.declared_allergens == []


async def test_a_good_parse_is_not_second_guessed_by_the_backstop(allow_mocks: None):
    args = {
        "kind": "order",
        "has_target": True,
        "has_constraints": False,
        "refers_to_previous": False,
        "declared_allergens": ["sesame"],
    }
    model = mock_model([MockStep(text=json.dumps(args))])
    intent = await _parse(model, "I'm allergic to sesame, a dosa please")
    assert intent.declared_allergens == ["sesame"]


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("I'm allergic to eggs. noodles without tree nuts please", ["egg"]),
        ("My daughter has an allergy. Peanuts. A dosa for her", ["peanut"]),
        ("prawns give me an allergy, a curry", ["shellfish"]),
        ("peanut chikki please", []),
        ("I have an allergy", []),
    ],
)
def test_allergies_read_without_a_model(text: str, tags: list[str]):
    assert stated_allergens(text) == tags


# --- whose allergy it is -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "declared", "own", "others"),
    [
        ("I'm allergic to soy, get me something light", ["soy"], ["soy"], []),
        ("im allergic to nuts", ["nuts"], ["nuts"], []),
        ("mujhe anda se allergy hai", ["egg"], ["egg"], []),
        ("मुझे मूंगफली से एलर्जी है", ["peanut"], ["peanut"], []),
        ("we are allergic to prawns", ["prawns"], ["prawns"], []),
        ("my wife and I are both allergic to peanuts", ["peanut"], ["peanut"], []),
        ("I have a peanut and dairy allergy", ["peanut", "dairy"], ["peanut", "dairy"], []),
        ("I'm allergic to sesame, a dosa please", ["sesame"], ["sesame"], []),
        # Someone else's.
        (
            "rasmalai for a guest with severe dairy and tree nut allergies",
            ["dairy", "tree nut"],
            [],
            ["dairy", "tree nut"],
        ),
        ("I need dinner for my friend, he's allergic to peanuts", ["peanut"], [], ["peanut"]),
        ("my son is allergic to egg", ["egg"], [], ["egg"]),
        ("meri behen ko doodh se allergy hai", ["milk"], [], ["milk"]),
        ("one of us is allergic to gluten", ["gluten"], [], ["gluten"]),
        ("4 people, no nuts, someone has an allergy to nuts", ["nuts"], [], ["nuts"]),
        # Both, in one message.
        (
            "I'm allergic to peanuts and my friend is allergic to dairy",
            ["peanut", "dairy"],
            ["peanut"],
            ["dairy"],
        ),
        # Nobody is named, so nobody's profile is changed.
        ("dosa please. peanut allergy", ["peanut"], [], ["peanut"]),
    ],
)
def test_whose_allergy_it_is(text: str, declared: list[str], own: list[str], others: list[str]):
    assert own_allergies(text, declared) == own
    assert [d for d in declared if d not in own] == others


@pytest.mark.parametrize(
    ("text", "someone"),
    [("for my guest, no dairy, allergy", True), ("dosa please. peanut allergy", False)],
)
def test_whether_somebody_else_is_named(text: str, someone: bool):
    assert speaks_of_others(text) is someone


@pytest.mark.parametrize(
    "text",
    [
        "I'll take two of those.",
        "ill have that one please",
        "give me 2 of them",
        "order it",
        "the same",
        "wahi de do",
        "woh wala dena bhai",
        "do aur wahi chahiye",
    ],
)
def test_words_that_only_point_name_no_dish(text: str):
    assert only_points(text)


@pytest.mark.parametrize(
    "text",
    [
        "I'll take two of those dosas",
        "two",
        "give me two",
        "yes",
        "is it spicy",
        "cancel it",
        "that place from yesterday",
        "wahi biryani de do",
        "same as last time",
        "",
    ],
)
def test_other_words_are_left_to_the_model(text: str):
    assert not only_points(text)
