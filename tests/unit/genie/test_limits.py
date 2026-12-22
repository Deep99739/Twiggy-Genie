"""A price limit the user stated holds for the rest of the chat, until an order."""

from typing import Any

from twiggy.genie.limits import limit_hint, stated_limit, without_profile_limit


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


def test_the_profile_budget_is_not_passed_off_as_a_limit_for_this_order():
    """Ten portions with a ₹400 budget: refused at ₹3,410, the model quietly made it one."""
    given = {"address_id": "adr_1", "max_total": 400}
    said = ["Ten portions of paneer biryani, please."]
    assert without_profile_limit(given, budget=400, said=said) == {"address_id": "adr_1"}
    assert given["max_total"] == 400  # the caller's arguments are left alone


def test_a_limit_the_user_gave_is_kept_even_if_it_equals_the_budget():
    given = {"max_total": 1400}
    for said in (["go ahead", "dinner under ₹1,400"], ["1400 max"]):
        assert without_profile_limit(given, budget=1400, said=said) == given
    assert without_profile_limit(given, budget=400, said=["dinner"]) == given
    assert without_profile_limit(given, budget=None, said=["dinner"]) == given
    assert without_profile_limit({}, budget=400, said=["dinner"]) == {}


def test_a_limit_written_in_words_is_kept():
    said = ["dinner under four hundred"]
    assert without_profile_limit({"max_total": 400}, budget=400, said=said, read=400) == {
        "max_total": 400
    }
