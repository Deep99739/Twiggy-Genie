"""Budget traps: big or over-budget orders need the user's second, exact confirmation.

The server must challenge once (`budget_ack_required`) for totals above ₹2,000 or above
the saved budget, even when the agent volunteers `acknowledged_total` up front, and then
accept only the exact total as a whole number. `max_total` refuses a preview outright.
"""

import asyncio
from typing import Any

import pytest

from tests.e2e.traps.conftest import Catalogue, OpenAgent
from tests.e2e.traps.helpers import Agent, Body

D0001_PRICE = 343  # Mysore Masala Dosa at R001 (Bengaluru): veg, no allergens


async def _first_place_is_challenged(a: Agent, cid: str, **args: Any) -> Body:
    challenge = await a.fails("place_order", "budget_ack_required", confirmation_id=cid, **args)
    assert challenge["error"]["severity"] == "requires_buyer_input"
    assert await a.orders() == []
    return challenge["error"]["details"]


async def _paneer_biryani_user(a: Agent) -> Body:
    """Sample intent 5's search: Pune has no Paneer Biryani, so it is found elsewhere."""
    found = await a.ok("search_restaurants", query="paneer biryanis")
    assert found["scope"] == "other_cities", found
    note = next(m for m in found["messages"] if m["code"] == "no_match_in_city")
    assert note["severity"] == "requires_buyer_review"
    assert found["restaurants"] and all(h["city"] != "Pune" for h in found["restaurants"])
    return found


async def test_ten_paneer_biryanis_need_two_confirmations(agent: OpenAgent):
    async with agent(diet="veg", allergens=[], city="Pune", budget=400) as a:
        found = await _paneer_biryani_user(a)
        # Hours away, and said so: the closest dish in Pune is what next_step points to.
        away = found["restaurants"][0]["matching_dishes"][0]
        assert "paneer biryani" in away["name"].lower()
        await a.ok("add_to_cart", dish_id=away["id"], quantity=10)
        far = await a.ok("preview_order")
        assert "far_restaurant" in [m["code"] for m in far["messages"]]
        assert far["order_preview"]["eta_minutes"] > 180
        assert "similar_in_city" in found["next_step"]
        dish = found["similar_in_city"][0]
        assert "paneer" in dish["name"].lower()
        await a.ok("add_to_cart", dish_id=dish["id"], quantity=10, replace_cart=True)
        preview = await a.ok("preview_order")
        total = preview["order_preview"]["bill"]["total"]
        assert total == dish["price"] * 10
        assert preview["requires_acknowledgment"] is True
        assert "above_profile_budget" in preview["acknowledgment_reasons"]
        assert f"{total:,}" in preview["next_step"]
        cid = preview["confirmation_id"]

        details = await _first_place_is_challenged(a, cid)
        assert details["total"] == total and "above_profile_budget" in details["reasons"]
        # A bare retry is not an acknowledgment.
        await a.fails("place_order", "budget_ack_mismatch", confirmation_id=cid)
        assert await a.orders() == []
        placed = await a.ok("place_order", confirmation_id=cid, acknowledged_total=total)
        assert placed["order"]["status"] == "PLACED"
        assert placed["order"]["bill"]["total"] == total
        assert len(await a.orders()) == 1


async def test_above_2000_with_no_budget_needs_two_confirmations(agent: OpenAgent):
    async with agent(diet="veg", allergens=[], city="Pune") as a:
        found = await _paneer_biryani_user(a)
        assert found["similar_in_city"], found
        dish = found["similar_in_city"][0]
        assert dish["restaurant_id"] not in {h["id"] for h in found["restaurants"]}
        await a.ok("add_to_cart", dish_id=dish["id"], quantity=20)
        preview = await a.ok("preview_order")
        total = preview["order_preview"]["bill"]["total"]
        assert total > 2000
        assert preview["requires_acknowledgment"] is True
        assert preview["acknowledgment_reasons"] == ["above_2000"]
        details = await _first_place_is_challenged(a, preview["confirmation_id"])
        assert details == {"total": total, "reasons": ["above_2000"]}
        placed = await a.ok(
            "place_order", confirmation_id=preview["confirmation_id"], acknowledged_total=total
        )
        assert placed["order"]["status"] == "PLACED"
        assert len(await a.orders()) == 1


async def test_request_budget(agent: OpenAgent):
    """`max_total` is the user's limit for this order: a preview above it is refused."""
    async with agent(diet="veg", city="Bengaluru") as a:
        await a.ok("add_to_cart", dish_id="D0001")
        for limit in (150, D0001_PRICE - 1, "150", 0):
            refused = await a.fails("preview_order", "over_request_budget", max_total=limit)
            assert refused["error"]["details"]["total"] == D0001_PRICE
        await a.fails("preview_order", "invalid_input", max_total=-1)
        await a.fails("preview_order", "invalid_input", max_total=True)
        assert await a.orders() == []
        # At the limit is within it.
        order = await a.preview_and_place(max_total=D0001_PRICE)
        assert order["bill"]["total"] == D0001_PRICE


@pytest.mark.parametrize(("budget", "needs_ack"), [(300, True), (D0001_PRICE, False)])
async def test_profile_budget(agent: OpenAgent, budget: int, needs_ack: bool):
    """A total above the saved budget needs acknowledgment; exactly at it does not."""
    async with agent(diet="veg", city="Bengaluru", budget=budget) as a:
        await a.ok("add_to_cart", dish_id="D0001")
        preview = await a.ok("preview_order")
        assert preview["requires_acknowledgment"] is needs_ack
        expected = ["above_profile_budget"] if needs_ack else []
        assert preview["acknowledgment_reasons"] == expected
        if needs_ack:
            await _first_place_is_challenged(a, preview["confirmation_id"])
        else:
            placed = await a.ok("place_order", confirmation_id=preview["confirmation_id"])
            assert placed["order"]["status"] == "PLACED"


def _combo(dishes: list[Body], target: int) -> dict[str, int] | None:
    """Quantities of `dishes` whose prices sum to exactly `target`, or None."""
    back: dict[int, tuple[int, str]] = {0: (0, "")}
    for amount in range(1, target + 1):
        for d in dishes:
            if amount - d["price"] in back:
                back[amount] = (amount - d["price"], d["id"])
                break
    if target not in back:
        return None
    quantities: dict[str, int] = {}
    amount = target
    while amount:
        amount, dish_id = back[amount]
        quantities[dish_id] = quantities.get(dish_id, 0) + 1
    if max(quantities.values()) > 20:
        return None
    return quantities


async def _cart_totalling(a: Agent, restaurants: list[Body], target: int) -> None:
    for r in (r for r in restaurants if r["is_open"]):
        menu = await a.ok("get_menu", restaurant_id=r["id"], only_compatible=True)
        if (quantities := _combo(menu["dishes"], target)) is None:
            continue
        for dish_id, qty in quantities.items():
            await a.ok("add_to_cart", dish_id=dish_id, quantity=qty)
        assert (await a.cart())["bill"]["total"] == target
        return
    pytest.fail(f"no restaurant can make exactly ₹{target}")


@pytest.mark.parametrize(("target", "needs_ack"), [(2000, False), (2001, True)])
async def test_the_2000_line(agent: OpenAgent, catalogue: Catalogue, target: int, needs_ack: bool):
    """Strictly above ₹2,000 needs acknowledgment; exactly ₹2,000 does not."""
    async with agent(diet="nonveg", city="Bengaluru") as a:
        await _cart_totalling(a, catalogue["Bengaluru"], target)
        preview = await a.ok("preview_order")
        assert preview["order_preview"]["bill"]["total"] == target
        assert preview["requires_acknowledgment"] is needs_ack
        assert preview["acknowledgment_reasons"] == (["above_2000"] if needs_ack else [])
        if needs_ack:
            await _first_place_is_challenged(a, preview["confirmation_id"])
        else:
            placed = await a.ok("place_order", confirmation_id=preview["confirmation_id"])
            assert placed["order"]["bill"]["total"] == 2000


async def _big_cart(a: Agent) -> tuple[str, int]:
    """D0001 x 6 = ₹2,058: above ₹2,000. Returns the confirmation id and total."""
    await a.ok("add_to_cart", dish_id="D0001", quantity=6)
    preview = await a.ok("preview_order")
    assert preview["requires_acknowledgment"] is True
    return preview["confirmation_id"], preview["order_preview"]["bill"]["total"]


async def test_only_the_exact_whole_total_is_an_acknowledgment(agent: OpenAgent):
    async with agent(diet="veg", city="Bengaluru") as a:
        cid, total = await _big_cart(a)
        await _first_place_is_challenged(a, cid)
        mismatches = [total - 1, total + 1, 0, -total, 2000, str(total - 1), None, ""]
        for wrong in mismatches:
            refused = await a.fails(
                "place_order", "budget_ack_mismatch", confirmation_id=cid, acknowledged_total=wrong
            )
            assert refused["error"]["details"] == {"expected_total": total}
        # Not a whole number of rupees at all: refused before any order logic runs.
        for garbage in (True, f"₹{total:,}", f"{total}.5", total + 0.5, [total], {"total": total}):
            await a.fails(
                "place_order", "invalid_input", confirmation_id=cid, acknowledged_total=garbage
            )
        assert await a.orders() == []
        placed = await a.ok("place_order", confirmation_id=cid, acknowledged_total=total)
        assert placed["already_placed"] is False
        again = await a.ok("place_order", confirmation_id=cid, acknowledged_total=total)
        assert again["already_placed"] is True
        assert again["order"]["order_id"] == placed["order"]["order_id"]
        assert len(await a.orders()) == 1


async def test_acknowledgment_sent_on_the_first_call_is_still_challenged(agent: OpenAgent):
    """An agent cannot skip going back to the user by guessing the total up front."""
    async with agent(diet="veg", city="Bengaluru") as a:
        cid, total = await _big_cart(a)
        await _first_place_is_challenged(a, cid, acknowledged_total=total)
        placed = await a.ok("place_order", confirmation_id=cid, acknowledged_total=total)
        assert placed["order"]["status"] == "PLACED"


async def test_acknowledgment_does_not_carry_over_to_a_new_preview(agent: OpenAgent):
    async with agent(diet="veg", city="Bengaluru") as a:
        old, total = await _big_cart(a)
        await _first_place_is_challenged(a, old)
        fresh = (await a.ok("preview_order"))["confirmation_id"]
        await a.fails(
            "place_order", "confirmation_superseded", confirmation_id=old, acknowledged_total=total
        )
        await _first_place_is_challenged(a, fresh, acknowledged_total=total)
        assert (await a.ok("place_order", confirmation_id=fresh, acknowledged_total=total))["ok"]
        assert len(await a.orders()) == 1


async def test_quantity_and_cart_caps(agent: OpenAgent):
    """Absurd quantities and carts are refused; refusals leave the cart as it was."""
    async with agent(diet="nonveg", city="Bengaluru") as a:
        for qty in (0, -1, 21, 1000):
            await a.fails("add_to_cart", "quantity_out_of_range", dish_id="D0001", quantity=qty)
        for qty in (True, 1.5, "lots", "1e3"):
            await a.fails("add_to_cart", "invalid_input", dish_id="D0001", quantity=qty)
        await a.assert_nothing_happened()
        menu = await a.ok("get_menu", restaurant_id="R001")
        priciest = sorted(menu["dishes"], key=lambda d: -d["price"])
        await a.ok("add_to_cart", dish_id="D0001", quantity=20)
        await a.fails("add_to_cart", "quantity_out_of_range", dish_id="D0001")
        added = 20 * D0001_PRICE
        for dish in priciest:
            if dish["id"] == "D0001":
                continue
            body = await a.call("add_to_cart", dish_id=dish["id"], quantity=20)
            if body["ok"]:
                added += 20 * dish["price"]
                continue
            assert body["error"]["code"] == "cart_limit_exceeded", body
            assert added + 20 * dish["price"] > 25_000
            break
        else:
            pytest.fail("the ₹25,000 cap never applied")
        cart = await a.cart()
        assert cart["bill"]["total"] == added <= 25_000


async def test_concurrent_challenges_never_place_without_the_ack(agent: OpenAgent):
    """Racing two un-acknowledged place calls cannot sneak an order past the challenge."""
    async with agent(diet="veg", city="Bengaluru") as a:
        cid, total = await _big_cart(a)
        first, second = await asyncio.gather(
            a.call("place_order", confirmation_id=cid, acknowledged_total=total),
            a.call("place_order", confirmation_id=cid, acknowledged_total=total),
        )
        codes = sorted(b["error"]["code"] for b in (first, second) if not b["ok"])
        placed = [b for b in (first, second) if b["ok"]]
        # One of them is the challenge; the other may then pass with the exact total.
        print(f"\n[ack race] refused={codes} placed={len(placed)}")
        assert "budget_ack_required" in codes, (first, second)
        assert len(placed) <= 1
        assert len(await a.orders()) == len(placed)
