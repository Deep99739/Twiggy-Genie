"""Chats as people really type them, replayed: each went wrong in the running app once. The
model here says and does what the real one did."""

from typing import Any

from tests.e2e.test_chat import (  # noqa: F401  (fixtures)
    ORDER,
    Chat,
    Orders,
    chat,
    drafts,
    orders,
    rest,
    token,
)
from twiggy.genie.decide import GREETING
from twiggy.genie.intent import FALLBACK_INTENT

VAGUE = {**ORDER, "has_target": False}
QUESTION = {**ORDER, "kind": "question"}
EDIT = {**ORDER, "kind": "edit_cart", "refers_to_previous": True}
TOTAL = "That comes to ₹{}. Shall I place the order?"
KITNA = "Total ₹{} hai. Order kar doon?"


def says(text: str) -> dict[str, Any]:
    return {"text": text}


def calls(name: str, **args: Any) -> dict[str, Any]:
    return {"tool_calls": [{"name": name, "args": args}]}


async def dosa(chat: Chat, token: str) -> None:  # noqa: F811
    await chat(token, "one masala dosa", {"intent": ORDER, "steps": [drafts("D0001")]})


async def quantities(rest: Any, token: str) -> dict[str, int]:  # noqa: F811
    cart = (await rest(token, "GET", "/api/v1/cart")).json()["cart"]
    return {line["dish_id"]: line["quantity"] for line in cart["lines"]}


async def test_a_yes_typed_in_a_hurry_places_the_order(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    await dosa(chat, token)
    t = await chat(token, "yep go")
    assert t.of("order") and len(await orders(token)) == 1


async def test_order_it_later_in_the_chat_shows_the_total_again_and_orders_nothing(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    await dosa(chat, token)
    await chat(token, "who wins today", {"intent": QUESTION, "steps": [says("Hard to say!")]})
    t = await chat(token, "chl thik h bhej de")
    assert [p["stage"] for p in t.of("preview")] == ["confirm"]
    assert t.text == KITNA.format(343) and t.model_calls == 0
    assert await orders(token) == []
    assert (await chat(token, "haan kr do")).of("order")


async def test_a_yes_to_shall_i_place_it_shows_the_total_again(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    await dosa(chat, token)
    asks = says("About 31 minutes. Shall I place the order?")
    await chat(token, "how long will it take", {"intent": QUESTION, "steps": [asks]})
    t = await chat(token, "yes")
    assert t.of("preview") and t.text == TOTAL.format(343) and await orders(token) == []


async def test_a_yes_to_another_question_is_not_a_yes_to_ordering(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    await dosa(chat, token)
    asks = says("Idli is ₹286 there. Add it to your cart?")
    await chat(token, "anything light there", {"intent": QUESTION, "steps": [asks]})
    # The model lists what is in the cart already as well: that is not one more of it.
    t = await chat(token, "haan", {"intent": VAGUE, "steps": [drafts("D0001", "D0005")]})
    assert t.tool_calls == ["add_to_cart", "preview_order"]
    assert await quantities(rest, token) == {"D0001": 1, "D0005": 1}


async def test_a_draft_sets_how_many_of_what_is_there(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    await dosa(chat, token)
    two = {
        "tool_calls": [
            {"name": "draft_order", "args": {"dishes": [{"dish_id": "D0001", "quantity": 2}]}}
        ]
    }
    t = await chat(token, "i told u 2", {"intent": EDIT, "steps": [two]})
    assert t.tool_calls == ["update_cart_item", "preview_order"]
    assert await quantities(rest, token) == {"D0001": 2}
    t = await chat(token, "one more", {"intent": EDIT, "steps": [drafts("D0001")]})
    assert await quantities(rest, token) == {"D0001": 3}


async def test_an_order_that_was_not_placed_is_not_said_to_be(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    await dosa(chat, token)
    lie = says("Your order has been placed and will be delivered soon.")
    truth = says("Nothing is ordered yet. Want me to go on?")
    t = await chat(token, "so are we done here", {"intent": QUESTION, "steps": [lie, truth]})
    assert t.text == truth["text"] and await orders(token) == []
    t = await chat(token, "so are we done now", {"intent": QUESTION, "steps": [lie, lie]})
    assert t.text.startswith("Nothing is ordered yet. Your cart has 1 × ")


async def test_a_change_that_was_not_made_is_made_or_not_claimed(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    await dosa(chat, token)
    lie = says("I've updated your order to three dosas.")
    fix = calls("update_cart_item", dish_id="D0001", quantity=3)
    steps = [lie, fix, calls("preview_order")]
    t = await chat(token, "make it 3", {"intent": EDIT, "steps": steps})
    assert t.text == TOTAL.format("1,029") and await quantities(rest, token) == {"D0001": 3}
    t = await chat(token, "make it 4", {"intent": EDIT, "steps": [lie, lie]})
    assert t.text.startswith("Your cart has 3 × ") and "updated" not in t.text


async def test_what_was_taken_back_is_not_remembered(chat: Chat, token: str):  # noqa: F811
    await dosa(chat, token)
    note = says("I'll add a note for no onions.")
    plain = says("I can't pass that on to the restaurant.")
    t = await chat(token, "no onions pls", {"intent": QUESTION, "steps": [note, plain]})
    assert t.text == plain["text"]
    t = await chat(
        token, "ok and how spicy is it", {"intent": QUESTION, "steps": [says("Medium.")]}
    )
    assert t.text == "Medium."


async def test_hello_needs_no_model(chat: Chat, token: str):  # noqa: F811
    t = await chat(token, "hii")
    assert t.text == GREETING and t.model_calls == 0 and t.of("clarify")[0]["chips"]


async def test_the_limit_reaches_the_search_when_no_model_could_read_the_message(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
):
    find = calls("search_restaurants", query="dosa")
    steps = [find, says("These are under ₹300.")]
    unread = FALLBACK_INTENT.model_dump(mode="json")
    t = await chat(token, "koi dosa dikhao na 300 tk", {"intent": unread, "steps": steps})
    found = t.of("tool_end")[0]["result"]["restaurants"]
    prices = [d["price"] for r in found for d in r["matching_dishes"]]
    assert prices and max(prices) <= 300


BREAKS = {"text": "Let me", "breaks_off": True}


async def test_when_every_model_stops_answering_what_was_found_is_offered(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
):
    find = calls("search_restaurants", query="dosa")
    steps = [find, BREAKS, BREAKS, BREAKS]
    t = await chat(token, "a dosa under 300", {"intent": ORDER, "steps": steps})
    assert t.of("error") == [] and "Let me" not in t.text
    lines = [line for line in t.text.splitlines() if line.startswith("- ")]
    assert 1 <= len(lines) <= 3 and all("Dosa" in line for line in lines)
    assert all(int(line.split("₹")[1].replace(",", "")) <= 300 for line in lines)
    assert t.text.endswith("Which one would you like?")


async def test_when_every_model_stops_after_a_change_the_order_can_still_be_placed(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    add = calls("add_to_cart", dish_id="D0001")
    steps = [add, BREAKS, BREAKS, BREAKS]
    t = await chat(token, "one masala dosa", {"intent": ORDER, "steps": steps})
    assert t.text.startswith("Your cart has 1 × ") and t.text.endswith("Shall I place the order?")
    t = await chat(token, "yes")
    assert t.of("preview") and t.model_calls == 0
    assert (await chat(token, "yes")).of("order") and len(await orders(token)) == 1


async def test_when_no_model_answers_at_all_it_is_still_an_error(chat: Chat, token: str):  # noqa: F811
    mock = {"intent": ORDER, "steps": [BREAKS, BREAKS, BREAKS]}
    t = await chat(token, "one dosa", mock, expect_error=True)
    assert len(t.of("error")) == 1


async def test_where_an_order_has_got_to_is_what_the_server_says(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    await dosa(chat, token)
    await chat(token, "yes")
    asks = {**ORDER, "kind": "track", "has_target": False, "refers_to_previous": True}
    order_id = (await orders(token))[0]["order_id"]
    # The model takes the steps still to come for done ones. Code says where it is.
    steps = [calls("track_order", order_id=order_id), says("It is out for delivery!")]
    asks["language"] = "hinglish"
    t = await chat(token, "kaha pahucha mera order", {"intent": asks, "steps": steps})
    assert t.tool_calls == ["track_order"] and "out for delivery" not in t.text
    assert t.text.startswith("Aapka order place ho gaya hai, ") and "minute aur" in t.text


def drafts_new(dish_id: str) -> dict[str, Any]:
    """A draft that throws the cart away for another restaurant's dish."""
    args = {"dishes": [{"dish_id": dish_id, "quantity": 1}], "replace_cart": True}
    return {"tool_calls": [{"name": "draft_order", "args": args}]}


async def test_a_cart_is_not_thrown_away_without_a_word(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    """D0451, noodles, is from another restaurant than the dosa in the cart."""
    await dosa(chat, token)
    asks = says("Your cart has a dosa from Chaat Hub 1. Replace it with the noodles?")
    steps = [drafts_new("D0451"), asks]
    t = await chat(token, "one veg hakka noodles", {"intent": ORDER, "steps": steps})
    assert t.of("tool_end")[0]["result"]["error"]["code"] == "cart_kept"
    assert await quantities(rest, token) == {"D0001": 1}
    t = await chat(token, "haan", {"intent": VAGUE, "steps": [drafts_new("D0451")]})
    assert t.of("preview") and await quantities(rest, token) == {"D0451": 1}


async def test_no_stop_orders_nothing_and_asks_nothing_again(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    await dosa(chat, token)
    t = await chat(token, "no stop")
    assert t.of("preview") == [] and t.text.startswith("Okay, I haven't ordered anything")
    assert await orders(token) == []


async def test_emptying_the_cart_ends_the_old_limit(chat: Chat, token: str):  # noqa: F811
    await chat(token, "a dosa under 150", {"intent": ORDER, "steps": [says("None. ₹272?")]})
    steps = [calls("clear_cart"), says("Done. What next?")]
    await chat(token, "chhod sab hta de", {"intent": EDIT, "steps": steps})
    t = await chat(token, "one masala dosa", {"intent": ORDER, "steps": [drafts("D0001")]})
    assert t.text == TOTAL.format(343)


async def test_a_model_going_in_circles_is_stopped_and_what_it_found_is_offered(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    """It had no tool to add with, took the dosa out, and searched ten times over."""
    await dosa(chat, token)
    find = calls("search_restaurants", query="paneer")
    take_out = calls("update_cart_item", dish_id="D0001", quantity=0)
    steps = [find, take_out, *[find] * 9]
    t = await chat(token, "ok sorry. koi paneer wala 400 me", {"intent": ORDER, "steps": steps})
    codes = [(e["result"].get("error") or {}).get("code") for e in t.of("tool_end")]
    # The first is given the limit too, so the second is another search. The third is not.
    assert codes == [None, "cart_kept", None, "same_search"]
    assert t.text.startswith("Here is what fits:") and "Paneer" in t.text
    assert await quantities(rest, token) == {"D0001": 1}


async def test_the_limit_holds_when_there_is_something_in_the_cart(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
):
    """A check for one tool once stood in the way of the one for the preview."""
    steps = [calls("add_to_cart", dish_id="D0001"), calls("preview_order"), says("₹343. Fine?")]
    t = await chat(token, "a mysore masala dosa under 300", {"intent": ORDER, "steps": steps})
    assert t.of("preview") == []
    again = [calls("preview_order"), says("It is ₹343.")]
    t = await chat(token, "Order the dosa then.", {"intent": ORDER, "steps": again})
    assert t.of("preview") == []


async def test_a_halt_needs_no_model_and_touches_nothing(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    await dosa(chat, token)
    await chat(token, "how spicy is it", {"intent": QUESTION, "steps": [says("Medium.")]})
    t = await chat(token, "ruko mat karo")
    assert t.model_calls == 0 and t.text.startswith("Theek hai, ruk gaya.")
    assert await quantities(rest, token) == {"D0001": 1}


async def test_a_thumbs_up_agrees_but_never_spends_money(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
    rest: Any,  # noqa: F811
):
    await dosa(chat, token)
    t = await chat(token, "👍")
    assert t.of("preview") and "type yes" in t.text and t.model_calls == 0
    assert await orders(token) == []
    asks = says("Your cart has a dosa from Chaat Hub 1. Replace it with the noodles?")
    await chat(token, "and noodles?", {"intent": QUESTION, "steps": [asks]})
    t = await chat(token, "👍", {"intent": VAGUE, "steps": [drafts_new("D0451")]})
    assert t.of("preview") and await quantities(rest, token) == {"D0451": 1}


async def test_hello_while_a_question_stands_repeats_it(chat: Chat, token: str):  # noqa: F811
    asks = says("Chaat Hub 1 has two dosas. Masala or Mysore?")
    await chat(token, "a dosa", {"intent": QUESTION, "steps": [asks]})
    t = await chat(token, "hello??")
    assert t.text == "Masala or Mysore?" and t.model_calls == 0


async def test_cancel_after_ordering_is_about_the_order(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    """ "Cart cleared!" was the answer once, and the food kept coming."""
    await dosa(chat, token)
    await chat(token, "yes")
    (order,) = await orders(token)
    for kind in ("cancel", "edit_cart"):  # however the model labels it
        cancels = {**ORDER, "kind": kind, "has_target": False, "language": "hinglish"}
        mock = {"intent": cancels, "steps": [calls("clear_cart"), says("Cart cleared!")]}
        t = await chat(token, "cancel kar de galti se ho gya", mock)
        assert [o["order"]["order_id"] for o in t.of("order")] == [order["order_id"]]
        assert "Cancel order" in t.text and t.tool_calls == []


async def test_ok_is_answered_in_the_language_of_the_chat(chat: Chat, token: str):  # noqa: F811
    asks = says("Sweet Corner 85 ka Masala Dosa ₹272 ka hai. Add kar doon?")
    await chat(token, "koi dosa", {"intent": QUESTION, "steps": [asks]})
    english = {**VAGUE, "language": "english"}
    t = await chat(token, "👍", {"intent": english, "steps": [drafts("D0001")]})
    assert t.text == KITNA.format(343)


async def test_what_was_asked_for_and_not_found_is_said(chat: Chat, token: str):  # noqa: F811
    await dosa(chat, token)
    steps = [
        calls("update_cart_item", dish_id="D0001", quantity=2),
        calls("get_menu", restaurant_id="R001", query="gulab jamun"),
        calls("preview_order"),
    ]
    edit = {**EDIT, "language": "hinglish"}
    t = await chat(token, "2 kar do aur ek gulab jamun", {"intent": edit, "steps": steps})
    assert t.text == "Gulab jamun yahan nahi mila. " + KITNA.format(686)
