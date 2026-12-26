"""What the user asked of one order, held to when an outside assistant leaves it out later.

An allergy or a diet named for a guest is only ever in a search; a spending limit only in one
preview. The next call can drop either, so the server remembers them until the order is placed.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeUser
from tests.support import Clock, find_dish
from twiggy.core.types import Ctx
from twiggy.core.users import add_address
from twiggy.db.models import Dish, Order, Restaurant
from twiggy.mcp.tools import run_tool

Run = Callable[..., Awaitable[dict[str, Any]]]
GUEST = "dinner for my friend with a severe groundnut allergy, no peanuts at all"
JAIN = "Jain meal for my guest, strictly Jain with no onion garlic or root vegetables"


@pytest_asyncio.fixture
async def host(make_user: MakeUser, db: AsyncSession) -> Ctx:
    """Eats everything, so only what is asked for an order can stand in the way."""
    ctx = await make_user(diet="nonveg", allergens=[])
    await db.commit()
    return ctx


@pytest_asyncio.fixture
async def run(sessionmaker: async_sessionmaker[AsyncSession], host: Ctx, clock: Clock) -> Run:
    async def _run(name: str, via: Any = "agent", **raw: Any) -> Any:
        clock.advance(1)
        return await run_tool(sessionmaker, host.user_id, name, raw, clock.now, via=via)

    return _run


@pytest_asyncio.fixture
async def peanut(db: AsyncSession) -> str:
    return (await find_dish(db, city="Bengaluru", allergen="peanut", veg_type="veg", open=True)).id


def code(out: dict[str, Any]) -> str | None:
    return (out.get("error") or {}).get("code")


def codes(out: dict[str, Any]) -> list[str]:
    return [m["code"] for m in out["messages"]]


async def orders(db: AsyncSession) -> int:
    return await db.scalar(select(func.count()).select_from(Order)) or 0


# --- an allergy or a diet named for this order -------------------------------------------------


async def test_a_guests_allergy_holds_after_the_search(run: Run, peanut: str):
    assert (await run("search_restaurants", query=GUEST))["ok"]
    out = await run("add_to_cart", dish_id=peanut)
    assert code(out) == "asked_to_avoid" and "peanut" in out["error"]["message"]
    assert out["error"]["severity"] == "requires_buyer_input"
    assert (await run("view_cart"))["cart"]["lines"] == []


async def test_a_guests_jain_diet_holds_after_the_search(run: Run):
    assert (await run("search_restaurants", query=JAIN))["ok"]
    out = await run("add_to_cart", dish_id="D0001")  # vegetarian, not Jain
    assert code(out) == "asked_to_avoid" and "Jain" in out["error"]["message"]


@pytest.mark.parametrize(
    "query",
    ["something veg for my friend", "she is vegetarian, find dinner", "strictly veg dinner"],
)
async def test_a_persons_vegetarian_diet_holds(run: Run, query: str):
    await run("search_restaurants", query=query)
    assert code(await run("add_to_cart", dish_id="D0002")) == "asked_to_avoid"  # chicken
    assert (await run("add_to_cart", dish_id="D0001"))["ok"]


@pytest.mark.parametrize(
    "query", ["veg biryani", "a veg dosa and a chicken curry", "dinner, two of us are veg"]
)
async def test_a_veg_dish_does_not_make_the_whole_order_veg(run: Run, query: str):
    await run("search_restaurants", query=query)
    assert (await run("add_to_cart", dish_id="D0002"))["ok"]


async def test_a_dish_added_before_the_allergy_was_named_cannot_be_ordered(
    run: Run, peanut: str, db: AsyncSession
):
    await run("add_to_cart", dish_id=peanut)
    confirmation = (await run("preview_order"))["confirmation_id"]
    await run("search_restaurants", query=GUEST)
    assert code(await run("place_order", confirmation_id=confirmation)) == "asked_to_avoid"
    out = await run("preview_order")
    assert code(out) == "asked_to_avoid"
    assert [d["dish_id"] for d in out["error"]["details"]["dishes"]] == [peanut]
    assert await orders(db) == 0
    await run("update_cart_item", dish_id=peanut, quantity=0)
    assert (await run("add_to_cart", dish_id="D0001"))["ok"]
    assert (await run("preview_order"))["ok"]


async def test_the_user_can_say_a_dish_is_fine(run: Run, peanut: str):
    """Only after a refusal the assistant could tell them about, and for that dish alone."""
    await run("search_restaurants", query=GUEST)
    first = await run("add_to_cart", dish_id=peanut, allowed_anyway=True)
    assert code(first) == "asked_to_avoid"  # nobody can have asked them yet
    assert (await run("add_to_cart", dish_id=peanut, allowed_anyway=True))["ok"]
    out = await run("preview_order")
    assert out["ok"] and "asked_to_avoid" in codes(out)  # still said, for them to see
    assert (await run("place_order", confirmation_id=out["confirmation_id"]))["ok"]


async def test_one_dish_being_fine_does_not_free_the_others(run: Run, db: AsyncSession):
    await run("search_restaurants", query="dinner for my son, he is allergic to dairy")
    both = Dish.allergens.contains(["dairy", "gluten"])
    dishes = await db.scalars(
        select(Dish)
        .join(Restaurant)
        .where(both, Restaurant.is_open, Restaurant.city == "Bengaluru")
    )
    by_place: dict[str, list[str]] = {}
    for dish in dishes:
        by_place.setdefault(dish.restaurant_id, []).append(dish.id)
    one, other = next(ids for ids in by_place.values() if len(ids) > 1)[:2]
    await run("add_to_cart", dish_id=one)
    assert (await run("add_to_cart", dish_id=one, allowed_anyway=True))["ok"]
    assert code(await run("add_to_cart", dish_id=other)) == "asked_to_avoid"
    # Nor does it cover what they name afterwards.
    await run("search_restaurants", query="and no gluten for him either")
    assert code(await run("preview_order")) == "asked_to_avoid"


async def test_what_was_asked_ends_with_the_order(run: Run, peanut: str):
    await run("search_restaurants", query=GUEST)
    await run("add_to_cart", dish_id="D0001")
    confirmation = (await run("preview_order"))["confirmation_id"]
    assert (await run("place_order", confirmation_id=confirmation))["ok"]
    assert (await run("add_to_cart", dish_id=peanut))["ok"]


async def test_a_replayed_confirmation_does_not_end_it(run: Run, peanut: str):
    await run("add_to_cart", dish_id="D0001")
    confirmation = (await run("preview_order"))["confirmation_id"]
    assert (await run("place_order", confirmation_id=confirmation))["ok"]
    await run("search_restaurants", query=GUEST)
    assert (await run("place_order", confirmation_id=confirmation))["already_placed"]
    assert code(await run("add_to_cart", dish_id=peanut)) == "asked_to_avoid"


async def test_a_reorder_is_held_too(run: Run, peanut: str):
    await run("add_to_cart", dish_id=peanut)
    confirmation = (await run("preview_order"))["confirmation_id"]
    order = (await run("place_order", confirmation_id=confirmation))["order"]
    await run("search_restaurants", query=GUEST)
    assert "asked_to_avoid" in codes(await run("reorder", order_id=order["order_id"]))
    assert code(await run("preview_order")) == "asked_to_avoid"


async def test_our_own_app_is_not_held_to_an_assistants_searches(run: Run, peanut: str):
    await run("search_restaurants", query=GUEST)
    assert (await run("add_to_cart", via="web", dish_id=peanut))["ok"]
    assert (await run("preview_order", via="web"))["ok"]


# --- a limit for the whole order ----------------------------------------------------------------


async def test_a_limit_is_not_dropped_by_previewing_again(run: Run):
    await run("add_to_cart", dish_id="D0001")  # 343
    assert code(await run("preview_order", max_total=100)) == "over_request_budget"
    out = await run("preview_order")
    assert code(out) == "over_request_budget"
    assert out["error"]["details"] == {"total": 343, "max_total": 100}
    assert "max_total" in out["error"]["message"]


async def test_a_limit_that_was_met_still_holds_when_more_is_added(run: Run):
    await run("add_to_cart", dish_id="D0001")
    assert (await run("preview_order", max_total=400))["ok"]
    await run("add_to_cart", dish_id="D0001")
    assert code(await run("preview_order")) == "over_request_budget"


async def test_a_limit_can_be_raised_in_the_open(run: Run):
    await run("add_to_cart", dish_id="D0001")
    await run("preview_order", max_total=100)
    out = await run("preview_order", max_total=350)
    note = next(m for m in out["messages"] if m["code"] == "limit_raised")
    assert out["ok"] and "₹100" in note["content"] and "₹350" in note["content"]
    assert note["content"] in out["next_step"]
    again = await run("preview_order")
    assert again["ok"] and "limit_raised" not in codes(again)


@pytest.mark.parametrize(
    "query", ["dinner total under Rs 100, all charges included", "food for all of us under 100"]
)
async def test_a_search_can_state_the_limit_for_the_order(run: Run, query: str):
    await run("search_restaurants", query=query)
    await run("add_to_cart", dish_id="D0001")
    out = await run("preview_order")
    assert code(out) == "over_request_budget" and out["error"]["details"]["max_total"] == 100


async def test_a_limit_for_each_dish_is_not_one_for_the_order(run: Run):
    await run("search_restaurants", query="dishes under 350 each, for all of us")
    await run("add_to_cart", dish_id="D0001", quantity=2)
    assert (await run("preview_order"))["ok"]


async def test_the_limit_ends_with_the_order(run: Run):
    await run("add_to_cart", dish_id="D0001")
    confirmation = (await run("preview_order", max_total=350))["confirmation_id"]
    assert (await run("place_order", confirmation_id=confirmation))["ok"]
    await run("add_to_cart", dish_id="D0001", quantity=2)
    assert (await run("preview_order"))["ok"]


# --- another city --------------------------------------------------------------------------------


def far_note(out: dict[str, Any]) -> str:
    return next(m["content"] for m in out["messages"] if m["code"] == "far_restaurant")


async def test_our_own_site_sends_no_food_to_another_city(run: Run, db: AsyncSession):
    away = await find_dish(db, city="Chennai", open=True)
    for via in ("web", "genie"):
        added = await run("add_to_cart", via=via, dish_id=away.id)
        assert "Chennai" in far_note(added) and "cannot deliver" in far_note(added)
        out = await run("preview_order", via=via)
        assert code(out) == "out_of_delivery_area", via
        assert out["error"]["details"]["restaurant_city"] == "Chennai"
        assert out["error"]["details"]["delivery_city"] == "Bengaluru"
    assert await orders(db) == 0


async def test_an_assistant_is_told_how_far_it_is_and_may_order(run: Run, db: AsyncSession):
    """A dish chosen by id in another city: said at every step, and the user's to decide."""
    away = await find_dish(db, city="Chennai", open=True)
    added = await run("add_to_cart", dish_id=away.id)
    assert "It can be ordered from" in far_note(added)
    assert far_note(added) in added["next_step"]
    out = await run("preview_order")
    assert out["ok"] and "Chennai" in far_note(out)
    assert out["order_preview"]["eta_minutes"] > 180
    assert await orders(db) == 0
    assert (await run("place_order", confirmation_id=out["confirmation_id"]))["ok"]


async def test_an_address_in_that_city_can_be_delivered_to(run: Run, db: AsyncSession, host: Ctx):
    away = await find_dish(db, city="Chennai", open=True)
    there = await add_address(host, label="Parents", line="4 Beach Road", city="Chennai")
    await db.commit()
    await run("add_to_cart", via="web", dish_id=away.id)
    assert code(await run("preview_order", via="web")) == "out_of_delivery_area"
    out = await run("preview_order", via="web", address_id=there.address_id)
    assert out["ok"] and out["order_preview"]["deliver_to"]["city"] == "Chennai"
    assert out["order_preview"]["eta_minutes"] < 180


async def test_a_group_order_starts_only_where_the_host_has_an_address(run: Run, db: AsyncSession):
    away = await find_dish(db, city="Chennai", open=True)
    out = await run("start_group_order", via="genie", restaurant_id=away.restaurant_id)
    assert code(out) == "out_of_delivery_area"
    assert (await run("start_group_order", restaurant_id=away.restaurant_id))["ok"]
