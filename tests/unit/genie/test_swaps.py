"""A dish that is not what the user asked for is never shown without a word about it."""

from typing import Any

import pytest

from twiggy.genie import stream as ev
from twiggy.genie.swaps import swap_note

Events = list[dict[str, Any]]
PREVIEW = ev.preview("confirm", {"confirmation_id": "cnf_1", "lines": []})


def search(args: dict[str, Any], *codes: str, call: str = "c1") -> Events:
    result = {"ok": True, "messages": [{"code": c, "content": ""} for c in codes]}
    return [
        ev.tool_start(call, "search_restaurants", args),
        ev.tool_end(call, "search_restaurants", result, 5),
    ]


def test_a_dish_the_city_lacks_is_named():
    turn = [*search({"query": "paneer biryani"}, "no_match_in_city"), PREVIEW]
    note = swap_note([*turn, ev.text("The order total is ₹3410.")], city="Pune")
    assert note == "I couldn't find “paneer biryani” in Pune, so this is the closest match."


def test_a_dish_the_profile_rules_out_is_named():
    turn = [*search({"query": "egg fried rice"}, "all_matches_blocked"), PREVIEW]
    note = swap_note([*turn, ev.text("Your total is ₹286.")], city="Delhi")
    assert note == (
        "Nothing for “egg fried rice” fits your diet and allergies, so I picked something else."
    )


def test_a_replacement_is_not_called_safe():
    """An allergen Twiggy cannot track may still be in it; only the card can say so."""
    turn = [*search({"query": "kung pao"}, "all_matches_blocked", "allergen_untracked"), PREVIEW]
    note = swap_note(turn, city="Pune") or ""
    assert note.endswith("so I picked something else.")
    assert "safe" not in note


def test_a_cuisine_or_nothing_nameable():
    by_cuisine = search({"query": None, "cuisine": "Chinese"}, "all_matches_blocked")
    assert "“Chinese”" in (swap_note([*by_cuisine, PREVIEW], city="Pune") or "")
    unnamed = search({"veg_only": True}, "no_match_in_city")
    assert "what you asked for" in (swap_note([*unnamed, PREVIEW], city="Pune") or "")


def test_the_first_search_is_what_the_user_asked_for():
    """The searches after it look for the replacement."""
    turn = [
        *search({"query": "egg fried rice"}, "all_matches_blocked"),
        *search({"query": "schezwan fried rice"}, call="c2"),
        PREVIEW,
    ]
    assert "egg fried rice" in (swap_note(turn, city="Pune") or "")
    found = [*search({"query": "dosa"}), *search({"query": "x"}, "no_match_in_city", call="c2")]
    assert swap_note([*found, PREVIEW], city="Pune") is None


@pytest.mark.parametrize(
    "said",
    [
        "Paneer biryani isn't available in Pune, so I added Chilli Paneer.",
        "I've added Chilli Paneer instead.",
        "I can’t add that because of your egg allergy. Here is a Schezwan Fried Rice.",
        "Paneer biryani Pune mein nahi hai, toh Chilli Paneer add kiya hai.",
    ],
)
def test_nothing_is_added_when_genie_already_said_it(said: str):
    turn = [*search({"query": "paneer biryani"}, "no_match_in_city"), PREVIEW, ev.text(said)]
    assert swap_note(turn, city="Pune") is None


def test_only_an_order_shown_needs_it():
    turn = search({"query": "paneer biryani"}, "no_match_in_city")
    assert swap_note([*turn, ev.text("Shall I look for something else?")], city="Pune") is None
    assert swap_note([PREVIEW, ev.text("Your total is ₹286.")], city="Pune") is None


def test_a_long_or_untidy_query_is_kept_short():
    turn = [*search({"query": "biryani\n\n" + "very " * 60}, "no_match_in_city"), PREVIEW]
    note = swap_note(turn, city="Pune") or ""
    assert "\n" not in note and len(note) < 160
