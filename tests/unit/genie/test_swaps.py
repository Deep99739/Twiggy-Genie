"""A dish that is not what the user asked for is never shown without a word about it."""

from typing import Any

import pytest

from twiggy.genie.swaps import swap_note

PRICE = "The order total is ₹3410."


def search(args: dict[str, Any], *codes: str) -> tuple[dict[str, Any], dict[str, Any]]:
    return args, {"ok": True, "messages": [{"code": c, "content": ""} for c in codes]}


def test_a_dish_the_city_lacks_is_named():
    note = swap_note(search({"query": "paneer biryani"}, "no_match_in_city"), PRICE, city="Pune")
    assert note == "I couldn't find “paneer biryani” in Pune, so this is the closest match."


def test_a_dish_the_profile_rules_out_is_named():
    found = search({"query": "egg fried rice"}, "all_matches_blocked")
    assert swap_note(found, PRICE, city="Delhi") == (
        "Nothing for “egg fried rice” fits your diet and allergies, so I picked something else."
    )


def test_a_replacement_is_not_called_safe():
    """An allergen Twiggy cannot track may still be in it; only the card can say so."""
    found = search({"query": "kung pao"}, "all_matches_blocked", "allergen_untracked")
    note = swap_note(found, "", city="Pune") or ""
    assert note.endswith("so I picked something else.")
    assert "safe" not in note


def test_a_cuisine_or_nothing_nameable():
    by_cuisine = search({"query": None, "cuisine": "Chinese"}, "all_matches_blocked")
    assert "“Chinese”" in (swap_note(by_cuisine, "", city="Pune") or "")
    unnamed = search({"veg_only": True}, "no_match_in_city")
    assert "what you asked for" in (swap_note(unnamed, "", city="Pune") or "")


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
    found = search({"query": "paneer biryani"}, "no_match_in_city")
    assert swap_note(found, said, city="Pune") is None


def test_what_was_found_or_never_searched_for_needs_no_word():
    assert swap_note(search({"query": "dosa"}), PRICE, city="Pune") is None
    assert swap_note(None, PRICE, city="Pune") is None


def test_a_long_or_untidy_query_is_kept_short():
    found = search({"query": "biryani\n\n" + "very " * 60}, "no_match_in_city")
    note = swap_note(found, "", city="Pune") or ""
    assert "\n" not in note and len(note) < 160
