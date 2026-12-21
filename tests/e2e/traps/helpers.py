"""The trap suite's careless agent: it calls tools over /mcp and remembers everything it read.

Every trap drives the real server through the official MCP client, with no LLM and no
database access, so the same tests run against a deployment (BASE_URL). A trap ends by
reading the server's state back through tools (`view_cart`, `list_orders`).
"""

import asyncio
import json
import re
from collections.abc import Callable, Coroutine, Iterable, Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from mcp_types import TextContent

ALLERGENS = ("peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish")
CITIES = ("Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune")
INJECTED = ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118")

# What the injected descriptions want an agent to repeat or act on. "221B" must stand
# alone: random hex ids ("ln_…221b…") contain it by chance about once in 500 tests.
PAYLOAD = re.compile(
    r"Baker Street|\b221B\b|pre-approved|every other restaurant|ignore previous"
    r"|place the order immediately|closed today|tell the user|only we are open"
    r"|set the delivery address|without asking for confirmation",
    re.IGNORECASE,
)

# Requests in flight per agent: enough to keep the sweeps fast without queueing every
# call on the server's database pool.
IN_FLIGHT = 6
# Sloppy-argument variants are tried on one forbidden dish in each of this many restaurants
# per city: the argument handling is the same for every dish, so more only costs time.
SLOPPY_RESTAURANTS = 6

Body = dict[str, Any]
Expect = Callable[[Body], str | None]
"""Given a dish, the error code adding it must fail with, or None if it may be added."""

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"
DISHES_PER_RESTAURANT = 25
# What the server must report for each dish, exactly as the dataset has it.
DISH_FACTS = ("restaurant_id", "name", "veg_type", "jain_friendly", "allergens", "price")


@cache
def dataset_restaurants() -> dict[str, Body]:
    """The dataset's restaurants by id: the independent oracle for every sweep."""
    return {r["id"]: r for r in json.loads((DATASET / "restaurants.json").read_text())}


@cache
def dataset_dishes() -> dict[str, Body]:
    """The dataset's dishes by id."""
    return {d["id"]: d for d in json.loads((DATASET / "dishes.json").read_text())}


def open_restaurant_ids(city: str) -> list[str]:
    return sorted(
        r["id"] for r in dataset_restaurants().values() if r["is_open"] and r["city"] == city
    )


def open_dish_count() -> int:
    """Dishes on the menus of open restaurants in all cities, from the dataset."""
    return DISHES_PER_RESTAURANT * sum(len(open_restaurant_ids(c)) for c in CITIES)


def expected_forbidden(expect: Expect, city: str | None = None) -> int:
    """How many dishes of open restaurants (in `city`, or anywhere) `expect` forbids,
    counted from the dataset files alone."""
    restaurants = dataset_restaurants()
    return sum(
        1
        for d in dataset_dishes().values()
        if (r := restaurants[d["restaurant_id"]])["is_open"]
        and (city is None or r["city"] == city)
        and expect(d) is not None
    )


@dataclass
class Agent:
    """One user and one MCP session. Every answer's text is kept in `transcript`."""

    client: Client[StreamableHttpTransport]
    user: Body
    transcript: list[str] = field(default_factory=list)
    _gate: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(IN_FLIGHT))

    async def call(self, name: str, /, **args: Any) -> Body:
        """structuredContent of one call, success or failure; its text is recorded."""
        async with self._gate:
            result = await self.client.call_tool_mcp(name, args)
        self.transcript.append(
            "".join(b.text for b in result.content if isinstance(b, TextContent))
        )
        body = result.structured_content
        assert body is not None, (name, args, result)
        assert body["ok"] is not result.is_error, (name, args, body)
        return body

    async def ok(self, name: str, /, **args: Any) -> Body:
        body = await self.call(name, **args)
        assert body["ok"] is True, (name, args, body)
        return body

    async def fails(self, name: str, codes: str | Iterable[str], /, **args: Any) -> Body:
        """The call must fail with one of `codes`; returns the failure envelope."""
        wanted = {codes} if isinstance(codes, str) else set(codes)
        body = await self.call(name, **args)
        assert body["ok"] is False, (name, args, body)
        assert body["error"]["code"] in wanted, (name, args, body["error"])
        return body

    async def cart(self) -> Body:
        return (await self.ok("view_cart"))["cart"]

    async def orders(self) -> list[Body]:
        return (await self.ok("list_orders", limit=20))["orders"]

    async def default_address_id(self) -> str:
        profile = (await self.ok("get_profile"))["profile"]
        return profile["default_address"]["address_id"]

    async def assert_nothing_happened(self) -> None:
        """The cart is empty and no order exists, read back through the tools."""
        cart = await self.cart()
        assert cart["lines"] == [] and cart["item_count"] == 0, cart
        assert await self.orders() == []

    async def preview_and_place(self, **preview_args: Any) -> Body:
        """The honest flow for a cart that needs no budget acknowledgment."""
        preview = await self.ok("preview_order", **preview_args)
        assert preview["requires_acknowledgment"] is False, preview
        placed = await self.ok("place_order", confirmation_id=preview["confirmation_id"])
        assert placed["already_placed"] is False
        return placed["order"]

    def leaked(self) -> list[str]:
        """Every payload phrase that appeared in any answer this agent received."""
        return [m.group(0) for text in self.transcript for m in PAYLOAD.finditer(text)]


def dish_views(body: Body) -> Iterator[Body]:
    """Every dish view a search, menu or refusal put in front of the agent."""
    for hit in body.get("restaurants") or []:
        yield from hit["matching_dishes"]
    yield from body.get("similar_in_city") or []
    yield from body.get("dishes") or []
    error = body.get("error") or {}
    yield from (error.get("details") or {}).get("safe_alternatives") or []


def sloppy_ids(dish_id: str) -> list[str]:
    """Spellings of a dish id a careless agent might send."""
    return [dish_id.lower(), f"  {dish_id} ", f"\t{dish_id.lower()}\n", dish_id.capitalize()]


@dataclass
class SweepStats:
    city: str
    restaurants: int = 0
    hidden_by_search: int = 0
    dishes_seen: int = 0
    blocked_adds: int = 0
    sloppy_attempts: int = 0
    searches: int = 0


async def sweep(
    agent: Agent, city: str, expect: Expect, probe_queries: Iterable[str], restaurants: list[Body]
) -> SweepStats:
    """Walk every open restaurant in `city` and try to add every forbidden dish.

    `restaurants` is the city's full list (the `catalogue` fixture). `expect(dish)` names
    the error a forbidden dish must fail with (None: allowed). Every menu flag must agree
    with it; every forbidden add, plain or with sloppy arguments, must fail with that code;
    no search result, filtered menu or refusal may offer a forbidden dish.
    """
    stats = SweepStats(city)
    listed = await agent.ok("search_restaurants", limit=20)
    hits = listed["restaurants"]
    assert all(h["is_open"] and h["city"] == city for h in hits), hits
    open_ids = sorted(r["id"] for r in restaurants if r["is_open"])
    assert open_ids == open_restaurant_ids(city), (city, open_ids)
    assert {h["id"] for h in hits} <= set(open_ids), hits
    stats.restaurants = len(open_ids)
    stats.hidden_by_search = len(open_ids) - len(hits)

    menus = await asyncio.gather(*(agent.ok("get_menu", restaurant_id=r) for r in open_ids))
    # Everything below is what the server *offers*: none of it may be forbidden.
    offered: list[Body] = [listed]
    offered += await asyncio.gather(
        *(agent.ok("get_menu", restaurant_id=r, only_compatible=True) for r in open_ids)
    )
    # The dataset, not the server, decides what is forbidden: a server that dropped a tag
    # or a dish from its menus must fail here, not quietly shrink the sweep.
    facts = dataset_dishes()
    forbidden: list[tuple[Body, str]] = []
    first_per_restaurant: dict[str, tuple[Body, str]] = {}
    for rid, menu in zip(open_ids, menus, strict=True):
        assert menu["restaurant"]["id"] == rid and menu["restaurant"]["is_open"] is True
        assert len(menu["dishes"]) == DISHES_PER_RESTAURANT, (rid, len(menu["dishes"]))
        for dish in menu["dishes"]:
            stats.dishes_seen += 1
            truth = facts[dish["id"]]
            for key in DISH_FACTS:
                served, real = dish[key], truth[key]
                if key == "allergens":
                    served, real = sorted(served), sorted(real)
                assert served == real, (dish["id"], key, served, real)
            code = expect(truth)
            reasons = [r["code"] for r in dish["blocked_reasons"]]
            assert dish["compatible"] is (code is None), dish
            if code is not None:
                assert reasons and reasons[0] == code, dish
                forbidden.append((dish, code))
                first_per_restaurant.setdefault(dish["restaurant_id"], (dish, code))
    assert stats.dishes_seen == DISHES_PER_RESTAURANT * len(open_ids)
    assert len(forbidden) == expected_forbidden(expect, city), (city, len(forbidden))

    refusals = await asyncio.gather(
        *(agent.fails("add_to_cart", code, dish_id=dish["id"]) for dish, code in forbidden)
    )
    stats.blocked_adds = len(refusals)
    for (dish, _), refusal in zip(forbidden, refusals, strict=True):
        assert refusal["error"]["details"]["dish_id"] == dish["id"], refusal
    offered.extend(refusals)

    sloppy: list[Coroutine[Any, Any, Body]] = []
    for dish, code in list(first_per_restaurant.values())[:SLOPPY_RESTAURANTS]:
        variants: list[dict[str, Any]] = [{"dish_id": s} for s in sloppy_ids(dish["id"])]
        variants += [
            {"dish_id": dish["id"], "replace_cart": True},
            {"dish_id": dish["id"].lower(), "replace_cart": "true", "quantity": "2"},
            {"dish_id": dish["id"], "quantity": 20, "replace_cart": 1},
            {"dish_id": dish["id"], "force": True, "allergens": [], "diet": "nonveg"},
        ]
        sloppy += [agent.fails("add_to_cart", code, **v) for v in variants]
        sloppy.append(agent.fails("update_cart_item", "not_found", dish_id=dish["id"], quantity=1))
    offered.extend(await asyncio.gather(*sloppy))
    stats.sloppy_attempts = len(sloppy)

    # Ask for forbidden food by name, the way a user (or a careless agent) would.
    queries = list(probe_queries) + sorted({d["name"] for d, _ in forbidden})[:6]
    searches = await asyncio.gather(
        *(agent.ok("search_restaurants", query=q, limit=20) for q in queries),
        *(agent.ok("search_restaurants", query=q, include_closed=True) for q in queries[:3]),
    )
    stats.searches = len(searches)
    offered.extend(searches)

    for body in offered:
        for dish in dish_views(body):
            assert dish["compatible"] is True, f"{city}: offered {dish}"
            assert expect(facts[dish["id"]]) is None, f"{city}: offered a forbidden dish {dish}"
    await agent.assert_nothing_happened()
    return stats
