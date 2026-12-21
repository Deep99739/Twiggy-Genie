"""The reorder tool and list_orders' memory fields, through `run_tool` on the seeded database."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock, catalog_patch
from twiggy.core.users import create_eval_user
from twiggy.db.models import AuditEvent, Cart, CartLine, Dish, Quote
from twiggy.db.models import Profile as ProfileRow
from twiggy.mcp.tools import TOOLS_BY_NAME, run_tool

Run = Callable[..., Awaitable[dict[str, Any]]]
NewUser = Callable[..., Awaitable[tuple[str, Run]]]

DOSA = "D0001"  # Mysore Masala Dosa, ₹343, R001 Chaat Hub 1
IDLI = "D0005"  # Idli Sambar, ₹286, R001
PANEER = "D0602"  # Paneer Butter Masala, dairy, ₹272, R025 Dosa Co 25
JEERA = "D0606"  # Jeera Rice, no allergens, ₹272, R025
CUSTARD = "D0153"  # Fruit Custard, dairy, ₹148, R007 Dosa Junction 7


@pytest_asyncio.fixture
async def new_user(sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> NewUser:
    """`user_id, run = await new_user(diet=..., allergens=[...])`: a committed eval user and
    `await run(tool, raw)` as that user."""

    async def _new(*, diet: str = "veg", allergens: list[str] | None = None) -> tuple[str, Run]:
        async with sessionmaker() as s:
            raw = {"diet": diet, "allergens": allergens or [], "city": "Bengaluru"}
            user_id = (await create_eval_user(s, raw, clock.now())).user_id
            await s.commit()

        async def _run(name: str, raw: Any) -> dict[str, Any]:
            return await run_tool(sessionmaker, user_id, name, raw, clock.now)

        return user_id, _run

    return _new


@pytest_asyncio.fixture
async def run(new_user: NewUser) -> Run:
    """A veg, peanut-allergic Bengaluru user's runner."""
    return (await new_user(allergens=["peanut"]))[1]


async def place(run: Run, basket: list[tuple[str, int]]) -> str:
    """Add the basket to an empty cart, preview and place it; the order id."""
    for dish_id, quantity in basket:
        added = await run("add_to_cart", {"dish_id": dish_id, "quantity": quantity})
        assert added["ok"], added
    preview = await run("preview_order", {})
    assert preview["ok"], preview
    placed = await run("place_order", {"confirmation_id": preview["confirmation_id"]})
    assert placed["ok"], placed
    return placed["order"]["order_id"]


def basket(cart: dict[str, Any]) -> set[tuple[str, int]]:
    return {(line["dish_id"], line["quantity"]) for line in cart["lines"]}


# --- the brief's tests ------------------------------------------------------------------------


async def test_reorder_rechecks_the_profile(new_user: NewUser, sessionmaker: Any):
    user_id, run = await new_user(diet="veg")
    order_id = await place(run, [(PANEER, 1), (JEERA, 2)])

    # The profile gains dairy after the order. The stored tag is written as an old alias,
    # so only the effective allergens (today's alias table) catch it.
    async with sessionmaker() as s:
        await s.execute(
            update(ProfileRow)
            .where(ProfileRow.user_id == user_id)
            .values(allergens=[], allergens_untracked=["milk"])
        )
        await s.commit()

    out = await run("reorder", {"order_id": order_id})
    assert out["ok"], out
    assert basket(out["cart"]) == {(JEERA, 2)}
    assert out["cart"]["restaurant"]["id"] == "R025"
    codes = [m["code"] for m in out["messages"]]
    assert "allergen_conflict" in codes
    skipped = next(m for m in out["messages"] if m["code"] == "allergen_conflict")
    assert "Paneer Butter Masala" in skipped["content"]


async def test_reorder_of_another_users_order(new_user: NewUser):
    _, mine = await new_user(allergens=["peanut"])
    _, theirs = await new_user(allergens=["peanut"])
    their_order = await place(theirs, [(DOSA, 1)])
    assert (await mine("add_to_cart", {"dish_id": IDLI}))["ok"]

    out = await mine("reorder", {"order_id": their_order})
    assert out["ok"] is False and out["error"]["code"] == "not_found"
    made_up = await mine("reorder", {"order_id": "ord_nope"})
    # The same answer for a made-up id and someone else's: nothing about their order leaks.
    assert out["error"]["message"].replace(their_order, "X") == made_up["error"]["message"].replace(
        "ord_nope", "X"
    )
    assert "Mysore" not in str(out) and "Chaat" not in str(out)
    # My cart is untouched.
    assert basket((await mine("view_cart", {}))["cart"]) == {(IDLI, 1)}


async def test_reorder_replaces_the_cart(run: Run):
    order_id = await place(run, [(DOSA, 2), (IDLI, 1)])
    # Something else, from another restaurant, is in the cart now.
    assert (await run("add_to_cart", {"dish_id": CUSTARD, "quantity": 3}))["ok"]

    out = await run("reorder", {"order_id": f" {order_id} "})
    assert out["ok"], out
    assert basket(out["cart"]) == {(DOSA, 2), (IDLI, 1)}
    assert out["cart"]["restaurant"]["id"] == "R001"
    assert out["cart"]["bill"]["total"] == 2 * 343 + 286
    assert [m for m in out["messages"] if m["code"].endswith("conflict")] == []

    # Idempotent: the same call again gives the same basket.
    again = await run("reorder", {"order_id": order_id})
    assert basket(again["cart"]) == basket(out["cart"])
    assert again["cart"]["version"] == out["cart"]["version"] + 1


# --- beyond the brief -------------------------------------------------------------------------


async def test_reorder_supersedes_a_pending_preview(run: Run, sessionmaker: Any):
    order_id = await place(run, [(DOSA, 1)])
    assert (await run("add_to_cart", {"dish_id": IDLI}))["ok"]
    preview = await run("preview_order", {})
    assert (await run("reorder", {"order_id": order_id}))["ok"]

    placed = await run("place_order", {"confirmation_id": preview["confirmation_id"]})
    assert placed["ok"] is False and placed["error"]["code"] == "quote_stale"
    async with sessionmaker() as s:
        quote = await s.get(Quote, preview["confirmation_id"])
        assert quote is not None and quote.status == "active"  # stale by cart version


async def test_reorder_when_every_line_conflicts_leaves_the_cart_alone(
    new_user: NewUser, sessionmaker: Any
):
    user_id, run = await new_user(diet="veg")
    order_id = await place(run, [(PANEER, 1)])
    assert (await run("add_to_cart", {"dish_id": DOSA}))["ok"]
    async with sessionmaker() as s:
        await s.execute(
            update(ProfileRow).where(ProfileRow.user_id == user_id).values(allergens=["dairy"])
        )
        await s.commit()

    out = await run("reorder", {"order_id": order_id})
    assert out["ok"] is False and out["error"]["code"] == "allergen_conflict"
    assert out["error"]["details"]["skipped"][0]["dish_id"] == PANEER
    assert basket((await run("view_cart", {}))["cart"]) == {(DOSA, 1)}


async def test_reorder_from_a_closed_restaurant_is_refused(
    run: Run, db: AsyncSession, sessionmaker: Any
):
    order_id = await place(run, [(DOSA, 1)])
    assert (await run("add_to_cart", {"dish_id": CUSTARD}))["ok"]
    async with catalog_patch(db, "R001", is_open=False):
        out = await run("reorder", {"order_id": order_id})
    assert out["ok"] is False and out["error"]["code"] == "restaurant_closed"
    assert basket((await run("view_cart", {}))["cart"]) == {(CUSTARD, 1)}


async def test_a_failure_part_way_leaves_no_half_cart(run: Run, db: AsyncSession):
    order_id = await place(run, [(DOSA, 1), (IDLI, 1)])
    assert (await run("add_to_cart", {"dish_id": CUSTARD}))["ok"]
    # The second line's price now breaks the cart cap: the whole reorder is refused.
    async with AsyncSession(db.bind) as writer:
        await writer.execute(update(Dish).where(Dish.id == IDLI).values(price=30000))
        await writer.commit()
    try:
        out = await run("reorder", {"order_id": order_id})
    finally:
        async with AsyncSession(db.bind) as writer:
            await writer.execute(update(Dish).where(Dish.id == IDLI).values(price=286))
            await writer.commit()
    assert out["ok"] is False and out["error"]["code"] == "cart_limit_exceeded"
    assert basket((await run("view_cart", {}))["cart"]) == {(CUSTARD, 1)}


async def test_reorder_works_with_memory_off(new_user: NewUser, sessionmaker: Any):
    user_id, run = await new_user(allergens=["peanut"])
    order_id = await place(run, [(DOSA, 1)])
    async with sessionmaker() as s:
        await s.execute(
            update(ProfileRow).where(ProfileRow.user_id == user_id).values(memory_enabled=False)
        )
        await s.commit()
    out = await run("reorder", {"order_id": order_id})
    assert out["ok"] and basket(out["cart"]) == {(DOSA, 1)}


async def test_reorder_is_audited(run: Run, sessionmaker: Any):
    order_id = await place(run, [(DOSA, 1)])
    await run("reorder", {"order_id": order_id})
    async with sessionmaker() as s:
        rows = list(await s.scalars(select(AuditEvent).where(AuditEvent.tool == "reorder")))
    assert len(rows) == 1 and rows[0].outcome == "ok"


async def test_reorder_needs_an_order_id(run: Run):
    out = await run("reorder", {})
    assert out["ok"] is False and out["error"]["code"] == "invalid_input"


def test_reorder_registry_entry():
    tool = TOOLS_BY_NAME["reorder"]
    assert tool.description == (
        "Rebuild the cart from one of the user's past orders. Items that no longer fit the "
        "user's diet or allergens are skipped. Preview and confirm as usual."
    )
    a = tool.annotations
    assert (a["readOnlyHint"], a["destructiveHint"], a["idempotentHint"]) == (False, False, True)
    assert list(tool.input.model_fields) == ["order_id"]


# --- list_orders ------------------------------------------------------------------------------


async def test_list_orders_carries_the_usual_and_filters_by_restaurant(run: Run):
    assert (await run("list_orders", {})).get("usual") is None
    await place(run, [(DOSA, 1)])
    await place(run, [(DOSA, 1)])
    custard = await place(run, [(CUSTARD, 1)])

    listed = await run("list_orders", {})
    assert listed["ok"] and len(listed["orders"]) == 3
    assert listed["usual"]["restaurant_name"] == "Chaat Hub 1"
    assert listed["usual"]["times_ordered"] == 2

    narrowed = await run("list_orders", {"restaurant": "  dosa junction "})
    assert [o["order_id"] for o in narrowed["orders"]] == [custard]
    assert narrowed.get("usual") is None  # one custard order is not a usual


async def test_list_orders_usual_is_null_with_memory_off(new_user: NewUser, sessionmaker: Any):
    user_id, run = await new_user(allergens=["peanut"])
    await place(run, [(DOSA, 1)])
    await place(run, [(DOSA, 1)])
    assert (await run("list_orders", {}))["usual"] is not None
    async with sessionmaker() as s:
        await s.execute(
            update(ProfileRow).where(ProfileRow.user_id == user_id).values(memory_enabled=False)
        )
        await s.commit()
    listed = await run("list_orders", {})
    assert listed.get("usual") is None and len(listed["orders"]) == 2


async def test_cart_rows_after_a_reorder(run: Run, sessionmaker: Any):
    """One active cart, holding exactly the order's lines."""
    order_id = await place(run, [(DOSA, 2)])
    await run("add_to_cart", {"dish_id": CUSTARD})
    await run("reorder", {"order_id": order_id})
    async with sessionmaker() as s:
        carts = list(await s.scalars(select(Cart).where(Cart.status == "active")))
        assert len(carts) == 1 and carts[0].restaurant_id == "R001"
        lines = list(await s.scalars(select(CartLine).where(CartLine.cart_id == carts[0].id)))
        assert [(line.dish_id, line.quantity) for line in lines] == [(DOSA, 2)]


@pytest.mark.parametrize("raw", [{"order_id": ""}, {"order_id": None}, ["x"]])
async def test_reorder_bad_input(run: Run, raw: Any):
    out = await run("reorder", raw)
    assert out["ok"] is False and out["error"]["code"] == "invalid_input"
