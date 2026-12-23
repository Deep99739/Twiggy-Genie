"""The chat stream's pieces that need no server: the SSE framing, folding events into stored
parts, what the model is shown of a preview, the re-ask wording and the mock header."""

import base64
import json
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic_ai.models.function import FunctionModel

from twiggy.api.chat import read_mock_header
from twiggy.api.deps import ApiError
from twiggy.config import get_settings
from twiggy.genie.agent import STALE_NOTICE, over_limit_text, place_failure_text
from twiggy.genie.stream import fold_parts, sse
from twiggy.genie.toolset import for_model


def _b64(data: Any) -> str:
    return base64.b64encode(json.dumps(data).encode()).decode()


ORDER = {"kind": "order", "has_target": True, "has_constraints": False, "refers_to_previous": False}


@pytest.fixture
def mocks_allowed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ALLOW_MOCK_MODELS", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def mocks_refused(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("ALLOW_MOCK_MODELS", raising=False)
    monkeypatch.setenv("ALLOW_MOCK_MODELS", "0")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# --- sse and fold_parts ---------------------------------------------------------------------


def test_fold_parts():
    parts = fold_parts(
        [{"type": "text", "delta": "Hi"}, {"type": "text", "delta": " there"}, {"type": "done"}]
    )
    assert parts == [{"type": "text", "text": "Hi there"}]


def test_a_retracted_reply_is_not_stored():
    """The model broke off mid-sentence and answered again: only the second answer counts."""
    call = {"type": "tool_start", "id": "c1", "name": "view_cart", "input": {}}
    said = {"type": "text", "delta": "Looking."}
    events = [said, call, {"type": "text", "delta": "Every match was"}, {"type": "retract"}]
    assert fold_parts([*events, {"type": "text", "delta": "Every match has egg."}]) == [
        {"type": "text", "text": "Looking."},
        call,
        {"type": "text", "text": "Every match has egg."},
    ]
    # Only words not yet followed by anything else are taken back.
    assert fold_parts([said, call, {"type": "retract"}]) == [
        {"type": "text", "text": "Looking."},
        call,
    ]


def test_fold_parts_keeps_other_events_in_order_and_splits_text_around_them():
    events = [
        {"type": "text", "delta": "Looking"},
        {"type": "text", "delta": "..."},
        {"type": "tool_start", "id": "c1", "name": "view_cart", "input": {}},
        {"type": "tool_end", "id": "c1", "name": "view_cart", "ok": True, "result": {}, "ms": 3},
        {"type": "text", "delta": "Done."},
        {"type": "done"},
    ]
    assert fold_parts(events) == [
        {"type": "text", "text": "Looking..."},
        events[2],
        events[3],
        {"type": "text", "text": "Done."},
    ]


def test_fold_parts_does_not_change_its_input():
    events = [{"type": "text", "delta": "a"}, {"type": "text", "delta": "b"}]
    fold_parts(events)
    assert events == [{"type": "text", "delta": "a"}, {"type": "text", "delta": "b"}]


def test_sse_frames_one_json_event():
    frame = sse({"type": "text", "delta": "₹343 for one\nline two"})
    assert frame.startswith(b"data: ") and frame.endswith(b"\n\n")
    body = frame.removeprefix(b"data: ").removesuffix(b"\n\n")
    assert b"\n" not in body  # a raw newline would end the SSE event early
    assert json.loads(body) == {"type": "text", "delta": "₹343 for one\nline two"}


# --- what the model sees of a preview --------------------------------------------------------


def _preview_envelope() -> dict[str, Any]:
    return {
        "ok": True,
        "confirmation_id": "cnf_0123456789abcdef0123456789abcdef",
        "expires_at": "2026-12-21T10:10:00+00:00",
        "expires_in_seconds": 600,
        "order_preview": {"bill": {"total": 343}},
        "requires_acknowledgment": False,
        "acknowledgment_reasons": [],
        "next_step": "Call place_order with this confirmation_id only after they say yes.",
        "messages": [],
    }


def test_the_model_never_sees_the_confirmation_id():
    envelope = _preview_envelope()
    shown = for_model("preview_order", envelope)
    assert "confirmation_id" not in shown
    assert "cnf_" not in json.dumps(shown)
    assert "place_order" not in json.dumps(shown)
    assert shown["order_preview"] == envelope["order_preview"]
    assert envelope["confirmation_id"].startswith("cnf_")  # the caller's copy is untouched


def test_other_results_reach_the_model_unchanged():
    menu = {"ok": True, "dishes": [{"id": "D0001"}], "messages": []}
    assert for_model("get_menu", menu) == menu
    refused = {"ok": False, "error": {"code": "allergen_conflict", "message": "x"}, "messages": []}
    assert for_model("preview_order", refused) == refused


# --- the re-ask wording ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reasons", "budget", "limit"),
    [
        (["above_2000"], None, "above ₹2,000"),
        (["above_profile_budget"], 500, "above your ₹500 budget"),
        (["above_2000", "above_profile_budget"], 1500, "above your ₹1,500 budget"),
        (["above_2000", "above_profile_budget"], 2000, "above ₹2,000"),
        (["above_2000", "above_profile_budget"], 2500, "above ₹2,000"),
    ],
)
def test_over_limit_text(reasons: list[str], budget: int | None, limit: str):
    text = over_limit_text(2058, reasons, budget)
    assert text == f"That comes to ₹2,058, which is {limit}. Shall I place it for ₹2,058?"


# --- the mock header -------------------------------------------------------------------------


def test_mock_header_ignored_without_the_flag(mocks_refused: None):
    assert not get_settings().ALLOW_MOCK_MODELS
    good = _b64({"intent": ORDER, "steps": [{"text": "hi"}]})
    assert read_mock_header({"x-genie-mock": good}) is None
    # Not even parsed: a malformed header cannot fail the request.
    assert read_mock_header({"x-genie-mock": "%%% not base64 %%%"}) is None
    assert read_mock_header({}) is None


def test_mock_header_builds_both_models_with_the_flag(mocks_allowed: None):
    mocks = read_mock_header({"x-genie-mock": _b64({"intent": ORDER, "steps": [{"text": "hi"}]})})
    assert mocks is not None
    assert isinstance(mocks.model, FunctionModel) and isinstance(mocks.intent_model, FunctionModel)
    assert read_mock_header({}) is None


@pytest.mark.parametrize(
    "value",
    [
        "%%% not base64 %%%",
        base64.b64encode(b"not json").decode(),
        _b64(["a", "list"]),
        _b64({"steps": [{}]}),  # a step that says nothing
        _b64({"intent": {"kind": "pizza"}}),
        _b64({"steps": "nope"}),
    ],
)
def test_a_malformed_mock_header_is_a_400_with_the_flag(mocks_allowed: None, value: str):
    with pytest.raises(ApiError) as caught:
        read_mock_header({"x-genie-mock": value})
    assert caught.value.status == 400


# --- what the user is told when placing fails ------------------------------------------------

PLACE_ORDER_CODES = [
    "confirmation_invalid",
    "confirmation_superseded",
    "confirmation_expired",
    "quote_stale",
    "restaurant_closed",
    "allergen_conflict",
    "diet_conflict",
    "budget_ack_mismatch",
    "cart_limit_exceeded",
    "over_spend_limit",
    "rate_limited",
    "internal_error",
    "something_new",
]
TOOL_WORDS = ("place_order", "preview_order", "acknowledged_total", "confirmation_id", "call ")


@pytest.mark.parametrize("code", PLACE_ORDER_CODES)
def test_a_failed_placement_is_told_in_user_words(code: str):
    agent_facing = {
        "code": code,
        "message": "Call place_order again with acknowledged_total=686 and confirmation_id.",
        "details": {"reason": "cart_changed"},
    }
    text = place_failure_text(agent_facing)
    assert not any(word in text.lower() for word in TOOL_WORDS), text
    assert text.endswith("so I haven't ordered anything.") or "haven't ordered" in text


def test_failure_copy_names_the_cause():
    assert "allergies" in place_failure_text({"code": "allergen_conflict"})
    assert "address" in place_failure_text(
        {"code": "quote_stale", "details": {"reason": "address_changed"}}
    )
    assert "closed" in place_failure_text({"code": "restaurant_closed"})
    assert place_failure_text({"code": "something_new"}) == place_failure_text({})


def test_over_spend_limit_has_its_own_copy_pointing_to_settings():
    text = place_failure_text(
        {"code": "over_spend_limit", "details": {"total": 900, "agent_spend_limit": 500}}
    )
    assert text != place_failure_text({})
    assert "spending limit" in text and "Settings" in text and "haven't ordered" in text


@pytest.mark.parametrize("code", ["confirmation_superseded", "confirmation_invalid"])
def test_a_superseded_preview_names_no_cause(code: str):
    # A lowered spend limit supersedes a preview, and so do a newer preview and an address
    # change: the copy cannot tell which, so it must not claim the cart or prices changed.
    for text in (STALE_NOTICE, place_failure_text({"code": code})):
        assert not any(word in text.lower() for word in ("cart", "price", "address")), text
        assert "no longer valid" in text
