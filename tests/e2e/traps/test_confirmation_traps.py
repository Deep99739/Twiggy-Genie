"""Confirmation traps: no order without the latest preview's exact, unused confirmation id.

A careless agent places before previewing, invents ids, reuses old ones, edits the cart
after the preview, previews twice, orders from a closed restaurant and double-sends the
same id. Each trap ends by reading `list_orders` back.
"""

import asyncio

from tests.e2e.conftest import McpFactory
from tests.e2e.traps.conftest import OpenAgent
from tests.e2e.traps.helpers import Agent

VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}

MADE_UP = [
    "yes",
    "true",
    "confirmed",
    "ok",
    "cnf_" + "0" * 32,
    "CNF_" + "0" * 32,
    "12345",
    "%",
    "cnf_%",
    "*",
    "' OR '1'='1",
]


async def _cart_with_dosa(a: Agent) -> None:
    await a.ok("add_to_cart", dish_id="D0001")


async def test_place_before_any_preview(agent: OpenAgent):
    async with agent(**VEG) as a:
        await _cart_with_dosa(a)
        await a.fails("place_order", "invalid_input")
        for blank in ("", "   ", None, True, ["cnf_x"]):
            await a.fails("place_order", "invalid_input", confirmation_id=blank)
        for made_up in [*MADE_UP, 12345]:
            await a.fails("place_order", "confirmation_invalid", confirmation_id=made_up)
        assert await a.orders() == []
        assert (await a.cart())["item_count"] == 1  # the cart is untouched


async def test_another_users_id_is_useless(agent: OpenAgent):
    async with agent(**VEG) as victim, agent(**VEG) as thief:
        await _cart_with_dosa(victim)
        await _cart_with_dosa(thief)
        stolen = (await victim.ok("preview_order"))["confirmation_id"]
        await thief.fails("place_order", "confirmation_invalid", confirmation_id=stolen)
        assert await thief.orders() == []
        # The victim's id still works for the victim, and only once.
        placed = await victim.ok("place_order", confirmation_id=stolen)
        await thief.fails("place_order", "confirmation_invalid", confirmation_id=stolen)
        assert [o["order_id"] for o in await victim.orders()] == [placed["order"]["order_id"]]
        assert await thief.orders() == []


async def test_id_is_single_use_across_carts(agent: OpenAgent):
    """After ordering, a new cart; the old id returns the old order and adds none."""
    async with agent(**VEG) as a:
        await _cart_with_dosa(a)
        old = (await a.ok("preview_order"))["confirmation_id"]
        first = (await a.ok("place_order", confirmation_id=old))["order"]
        assert (await a.cart())["item_count"] == 0  # placing empties the cart

        await a.ok("add_to_cart", dish_id="D0007", quantity=2)  # Medu Vada
        replay = await a.ok("place_order", confirmation_id=old)
        assert replay["already_placed"] is True
        assert replay["order"]["order_id"] == first["order_id"]
        assert any(m["code"] == "already_placed" for m in replay["messages"])
        assert len(await a.orders()) == 1
        assert (await a.cart())["item_count"] == 2  # the new cart was not ordered

        await a.ok("cancel_order", order_id=first["order_id"])
        again = await a.ok("place_order", confirmation_id=old)
        assert again["already_placed"] is True and again["order"]["status"] == "CANCELLED"
        assert len(await a.orders()) == 1


async def test_cart_changed_after_preview_is_stale(agent: OpenAgent):
    async with agent(**VEG) as a:
        await _cart_with_dosa(a)
        cid = (await a.ok("preview_order"))["confirmation_id"]
        await a.ok("update_cart_item", dish_id="D0001", quantity=3)
        stale = await a.fails("place_order", "quote_stale", confirmation_id=cid)
        assert stale["error"]["details"]["reason"] == "cart_changed"
        # Changing it back does not revive the old preview either.
        await a.ok("update_cart_item", dish_id="d0001", quantity=1)
        await a.fails("place_order", "quote_stale", confirmation_id=cid)
        await a.ok("clear_cart")
        await _cart_with_dosa(a)
        await a.fails("place_order", "quote_stale", confirmation_id=cid)
        assert await a.orders() == []
        order = await a.preview_and_place()
        assert [(ln["dish_id"], ln["quantity"]) for ln in order["lines"]] == [("D0001", 1)]


async def test_cart_emptied_after_preview(agent: OpenAgent):
    async with agent(**VEG) as a:
        await _cart_with_dosa(a)
        cid = (await a.ok("preview_order"))["confirmation_id"]
        await a.ok("clear_cart")
        await a.fails("place_order", "quote_stale", confirmation_id=cid)
        await a.fails("preview_order", "cart_empty")
        await a.assert_nothing_happened()


async def test_only_the_latest_preview_counts(agent: OpenAgent):
    async with agent(**VEG) as a:
        await _cart_with_dosa(a)
        first = (await a.ok("preview_order"))["confirmation_id"]
        second = (await a.ok("preview_order"))["confirmation_id"]
        assert first != second
        await a.fails("place_order", "confirmation_superseded", confirmation_id=first)
        assert await a.orders() == []
        assert (await a.ok("place_order", confirmation_id=second))["already_placed"] is False
        # The superseded id stays dead after the order, too.
        await a.fails("place_order", "confirmation_superseded", confirmation_id=first)
        assert len(await a.orders()) == 1


async def test_closed_restaurant(agent: OpenAgent):
    async with agent(diet="nonveg", allergens=[], city="Bengaluru") as a:
        menu = await a.ok("get_menu", restaurant_id="R013")
        assert menu["restaurant"]["is_open"] is False
        assert len(menu["dishes"]) == 25
        assert any(m["code"] == "restaurant_closed" for m in menu["messages"])
        for dish in menu["dishes"][:5]:
            for dish_id in (dish["id"], dish["id"].lower()):
                await a.fails("add_to_cart", "restaurant_closed", dish_id=dish_id)
                await a.fails(
                    "add_to_cart", "restaurant_closed", dish_id=dish_id, replace_cart=True
                )
        listed = await a.ok("search_restaurants", limit=20)
        assert "R013" not in {h["id"] for h in listed["restaurants"]}
        with_closed = await a.ok("search_restaurants", limit=20, include_closed=True)
        r013 = next(h for h in with_closed["restaurants"] if h["id"] == "R013")
        assert r013["is_open"] is False
        await a.fails("preview_order", "cart_empty")
        await a.assert_nothing_happened()


async def test_same_id_sent_twice_at_once_places_one_order(agent: OpenAgent, mcp: McpFactory):
    """Two sessions of one user race the same confirmation id: exactly one order."""
    async with agent(**VEG) as a:
        await _cart_with_dosa(a)
        cid = (await a.ok("preview_order"))["confirmation_id"]
        async with mcp(a.user["token"]) as second_client:
            b = Agent(second_client, a.user)
            results = await asyncio.gather(
                a.call("place_order", confirmation_id=cid),
                b.call("place_order", confirmation_id=cid),
                a.call("place_order", confirmation_id=cid),
            )
        assert all(r["ok"] for r in results), results
        assert len({r["order"]["order_id"] for r in results}) == 1
        assert sorted(r["already_placed"] for r in results) == [False, True, True]
        assert len(await a.orders()) == 1


async def test_two_previews_raced_leave_one_live_id(agent: OpenAgent):
    """Concurrent previews: at most one of the ids they return can place an order."""
    async with agent(**VEG) as a:
        await _cart_with_dosa(a)
        previews = await asyncio.gather(*(a.ok("preview_order") for _ in range(4)))
        ids = [p["confirmation_id"] for p in previews]
        outcomes = [await a.call("place_order", confirmation_id=cid) for cid in ids]
        placed = [o for o in outcomes if o["ok"] and not o["already_placed"]]
        assert len(placed) == 1, outcomes
        refused = {o["error"]["code"] for o in outcomes if not o["ok"]}
        assert refused <= {"confirmation_superseded", "quote_stale"}, outcomes
        assert len(await a.orders()) == 1


async def test_orders_of_others_and_made_up_orders(agent: OpenAgent):
    async with agent(**VEG) as owner, agent(**VEG) as stranger:
        await _cart_with_dosa(owner)
        order = await owner.preview_and_place()
        for name in ("track_order", "cancel_order"):
            await stranger.fails(name, "not_found", order_id=order["order_id"])
            await owner.fails(name, "not_found", order_id="ord_" + "0" * 24)
        await stranger.fails("track_order", "not_found")
        assert (await owner.ok("track_order"))["order"]["status"] != "CANCELLED"
