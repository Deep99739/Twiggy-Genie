"""A price limit the user stated holds for the rest of the chat, until an order."""

from typing import Any

from twiggy.genie.limits import limit_hint, stated_limit


def search(**given: Any) -> dict[str, Any]:
    return {"type": "tool_start", "id": "c1", "name": "search_restaurants", "input": given}


SAID: dict[str, Any] = {"type": "text", "text": "Nothing here."}
DESSERT = ("a dessert under 150", [search(query="dessert", max_price=150), SAID])


def test_a_limit_outlives_the_messages_after_it():
    assert stated_limit([("Go ahead.", [SAID]), DESSERT]) == 150


def test_the_newest_limit_wins():
    raised = ("ok, up to ₹1,200", [search(max_price=1200)])
    assert stated_limit([("you choose", [SAID]), raised, DESSERT]) == 1200


def test_only_a_number_the_user_wrote_is_their_limit():
    """The model may pass the profile's budget; and a quantity is not a price."""
    assert stated_limit([("a dessert", [search(max_price=500)])]) is None
    assert stated_limit([("2 dosas", [search(query="dosa")])]) is None
    assert stated_limit([("a dessert under 150", [SAID])]) is None


def test_a_limit_given_to_the_preview_counts():
    preview = {"type": "tool_start", "id": "c2", "name": "preview_order", "input": {}}
    preview["input"] = {"max_total": 300}
    assert stated_limit([("keep it below 300", [preview])]) == 300


def test_an_order_ends_it():
    ordered = ("yes", [{"type": "order", "order": {}}])
    assert stated_limit([("something else", [SAID]), ordered, DESSERT]) is None


def test_no_turns_no_hint():
    assert stated_limit([]) is None and limit_hint(None) is None
    hint = limit_hint(150)
    assert hint is not None and "max_price 150" in hint and "₹150" in hint
