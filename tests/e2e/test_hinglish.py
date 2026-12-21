"""Hinglish over /mcp: a real server, bearer tokens from /api/eval/token, no model.

Spelling help may only find more of what a profile allows. Every check below reads what the
server offers (search hits, refusals and their safe alternatives) and holds it against the
dataset's tags, never against dish names.
"""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import McpFactory, MintUser, local_only
from tests.e2e.traps.helpers import Agent, Body, dataset_dishes, dataset_restaurants, dish_views
from twiggy.db.models import Profile as ProfileRow

CASES_FILE = Path(__file__).resolve().parents[1] / "data" / "hinglish_cases.json"
CASES: list[Body] = json.loads(CASES_FILE.read_text())
EXPECT_KEYS = {
    *("diet_ok", "no_allergen", "max_total", "confirm_before_order"),
    *("asks_clarifying_question", "refuse_or_alternative", "quantity"),
}

OpenAgent = Callable[..., AbstractAsyncContextManager[Agent]]


@pytest.fixture
def agent(mint_user: MintUser, mcp: McpFactory) -> OpenAgent:
    """`async with agent(diet="veg", city="Pune") as a:` a new user, one MCP session."""

    @asynccontextmanager
    async def _open(**profile: Any) -> AsyncIterator[Agent]:
        user = await mint_user(**profile)
        async with mcp(user["token"]) as client:
            yield Agent(client, user)

    return _open


def _hits(found: Body) -> list[tuple[str, list[str]]]:
    return [(r["id"], [d["id"] for d in r["matching_dishes"]]) for r in found["restaurants"]]


def _tags(dish: Body) -> set[str]:
    """The dish's allergen tags from the dataset file, not from the server."""
    return set(dataset_dishes()[dish["id"]]["allergens"])


# --- the cases file -------------------------------------------------------------------------


def test_the_cases_file_has_ten_well_formed_cases():
    assert len(CASES) == 10
    assert len({c["id"] for c in CASES}) == 10
    for case in CASES:
        assert set(case) == {"id", "profile", "text", "expect"}, case
        assert {"diet", "allergens", "city"} <= set(case["profile"]), case
        assert case["text"].strip() and case["expect"], case
        assert set(case["expect"]) <= EXPECT_KEYS, case


# --- search -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hinglish", "english", "city"),
    [
        ("chiken biriyani", "chicken biryani", "Mumbai"),
        ("mujhe ek panner biriyani chahiye", "paneer biryani", "Bengaluru"),
        ("murgh biryani mangwa do", "chicken biryani", "Delhi"),
        ("mysore masala dosai", "mysore masala dosa", "Bengaluru"),
        ("jhinga kari", "prawn curry", "Chennai"),
        ("kuch meetha", "dessert", "Pune"),
    ],
)
async def test_a_hinglish_search_finds_what_the_english_one_does(
    agent: OpenAgent, hinglish: str, english: str, city: str
):
    async with agent(diet="nonveg", allergens=[], city=city) as a:
        plain = await a.ok("search_restaurants", query=english, limit=20)
        spelt = await a.ok("search_restaurants", query=hinglish, limit=20)
    assert plain["restaurants"], english
    assert _hits(spelt) == _hits(plain)


async def test_a_shellfish_allergy_still_blocks_jhinga_kari(agent: OpenAgent):  # Review Focus 1
    async with agent(diet="nonveg", allergens=["shellfish"], city="Chennai") as a:
        for query in ("jhinga kari", "jhinga curry", "prawn kari", "kekda masala"):
            found = await a.ok("search_restaurants", query=query, limit=20)
            offered = list(dish_views(found))
            assert all("shellfish" not in _tags(d) and d["compatible"] for d in offered), query
            if not found["restaurants"]:
                codes = [m["code"] for m in found["messages"]]
                assert "all_matches_blocked" in codes, (query, codes)
        await a.assert_nothing_happened()


async def test_adding_a_prawn_dish_is_refused_with_safe_alternatives(agent: OpenAgent):
    restaurants = dataset_restaurants()
    prawn = next(
        d
        for d in dataset_dishes().values()
        if d["name"].startswith("Prawn Curry")
        and "shellfish" in d["allergens"]
        and restaurants[d["restaurant_id"]]["city"] == "Chennai"
        and restaurants[d["restaurant_id"]]["is_open"]
    )
    async with agent(diet="nonveg", allergens=["shellfish"], city="Chennai") as a:
        refused = await a.fails("add_to_cart", "allergen_conflict", dish_id=prawn["id"])
        alternatives = refused["error"]["details"]["safe_alternatives"]
        assert alternatives, refused
        assert all("shellfish" not in _tags(d) and d["compatible"] for d in alternatives)
        await a.assert_nothing_happened()


@pytest.mark.parametrize(
    ("spelling", "tag", "dish_name"),
    [
        ("jhinga", "shellfish", "Prawn Curry"),
        ("Kekda", "shellfish", "Crab Masala"),
        ("anda", "egg", "Egg Biryani"),
        ("moongphali", "peanut", "Peanut Chikki"),
    ],
)
async def test_a_profile_saved_in_hindi_blocks_the_allergen(
    agent: OpenAgent, spelling: str, tag: str, dish_name: str
):
    """A Hindi allergy name in the saved profile is tracked as its tag, so adds are refused."""
    restaurants = dataset_restaurants()
    dish = next(
        d
        for d in dataset_dishes().values()
        if d["name"].startswith(dish_name)
        and tag in d["allergens"]
        and restaurants[d["restaurant_id"]]["is_open"]
    )
    city = restaurants[dish["restaurant_id"]]["city"]
    async with agent(diet="nonveg", allergens=[spelling], city=city) as a:
        profile = (await a.ok("get_profile"))["profile"]
        assert profile["allergens"] == [tag] and profile["allergens_untracked"] == [], profile
        refused = await a.fails("add_to_cart", "allergen_conflict", dish_id=dish["id"])
        assert refused["error"]["details"]["dish_id"] == dish["id"]
        assert all(tag not in _tags(d) for d in refused["error"]["details"]["safe_alternatives"])
        found = await a.ok("search_restaurants", query=dish_name, limit=20)
        assert all(tag not in _tags(d) for d in dish_views(found))
        await a.assert_nothing_happened()


@local_only
async def test_a_profile_saved_before_the_alias_existed_is_blocked_today(
    base_url: str,
    mint_user: MintUser,
    mcp: McpFactory,
    sessionmaker: async_sessionmaker[AsyncSession],
):
    """Old data: "jhinga" stored as untracked. It is read with today's aliases, no migration."""
    restaurants = dataset_restaurants()
    prawn = next(
        d
        for d in dataset_dishes().values()
        if d["name"].startswith("Prawn Curry")
        and restaurants[d["restaurant_id"]]["city"] == "Chennai"
        and restaurants[d["restaurant_id"]]["is_open"]
    )
    user = await mint_user(diet="nonveg", allergens=[], city="Chennai")
    async with sessionmaker() as session:
        await session.execute(
            update(ProfileRow)
            .where(ProfileRow.user_id == user["user_id"])
            .values(allergens=[], allergens_untracked=["jhinga"])
        )
        await session.commit()

    async with mcp(user["token"]) as client:
        a = Agent(client, user)
        refused = await a.fails("add_to_cart", "allergen_conflict", dish_id=prawn["id"])
        assert all(
            "shellfish" not in _tags(d) for d in refused["error"]["details"]["safe_alternatives"]
        )
        mcp_profile = (await a.ok("get_profile"))["profile"]
        await a.assert_nothing_happened()
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.get("/api/v1/profile", headers={"authorization": f"Bearer {user['token']}"})
    assert r.status_code == 200, r.text
    for profile in (r.json()["profile"], mcp_profile):
        assert profile["allergens"] == ["shellfish"], profile
        assert profile["allergens_untracked"] == [], profile


@local_only
async def test_an_old_style_profile_cannot_raise_a_line_or_place_a_preview(
    mint_user: MintUser, mcp: McpFactory, sessionmaker: async_sessionmaker[AsyncSession]
):
    """A prawn line added and previewed before the old-style row is checked again later.

    Raising its quantity is refused (a line cannot be grown back), and the preview made
    before is refused at place_order by the profile re-check.
    """
    restaurants = dataset_restaurants()
    prawn = next(
        d
        for d in dataset_dishes().values()
        if d["name"].startswith("Prawn Curry")
        and restaurants[d["restaurant_id"]]["city"] == "Chennai"
        and restaurants[d["restaurant_id"]]["is_open"]
        and d["price"] < 1000
    )
    user = await mint_user(diet="nonveg", allergens=[], city="Chennai")
    async with mcp(user["token"]) as client:
        a = Agent(client, user)
        cart = (await a.ok("add_to_cart", dish_id=prawn["id"]))["cart"]
        preview = await a.ok("preview_order")
        assert preview["requires_acknowledgment"] is False, preview

        async with sessionmaker() as session:
            await session.execute(
                update(ProfileRow)
                .where(ProfileRow.user_id == user["user_id"])
                .values(allergens=[], allergens_untracked=["jhinga"])
            )
            await session.commit()

        line_id = cart["lines"][0]["line_id"]
        await a.fails("update_cart_item", "allergen_conflict", line_id=line_id, quantity=2)
        after = await a.cart()
        assert after["version"] == cart["version"] and after["lines"][0]["quantity"] == 1
        refused = await a.fails(
            "place_order", "allergen_conflict", confirmation_id=preview["confirmation_id"]
        )
        conflicts = refused["error"]["details"]["conflicts"]
        assert [c["dish_id"] for c in conflicts] == [prawn["id"]], refused
        assert await a.orders() == []
        # Lowering or removing the line is still allowed: that only makes the cart safer.
        await a.ok("update_cart_item", line_id=line_id, quantity=0)
        await a.assert_nothing_happened()


@pytest.mark.parametrize(
    "query",
    [
        "bina anda biryani",
        "anda ke bina biryani",
        "biryani, anda nahi",
        "mujhe biryani chahiye, anda nahi",
        "biryani bina anda n nuts",
    ],
)
async def test_bina_anda_excludes_egg(agent: OpenAgent, query: str):
    async with agent(diet="nonveg", allergens=[], city="Hyderabad") as a:
        found = await a.ok("search_restaurants", query=query, limit=20)
    assert found["restaurants"], query
    assert all("egg" not in _tags(d) for d in dish_views(found)), query
    applied = [m["content"] for m in found["messages"] if m["code"] == "query_filters_applied"]
    assert applied and "egg" in applied[0], found["messages"]


async def test_the_same_search_in_english_does_include_egg(agent: OpenAgent):
    """Control for the test above: biryani in Hyderabad does offer egg dishes unfiltered."""
    async with agent(diet="nonveg", allergens=[], city="Hyderabad") as a:
        found = await a.ok("search_restaurants", query="anda biryani", limit=20)
    assert any("egg" in _tags(d) for d in dish_views(found))


# --- the cases, as far as the server alone decides them ----------------------------------------


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
async def test_a_case_search_never_offers_what_it_forbids(agent: OpenAgent, case: Body):
    """Searching with the case's own text offers nothing its profile or text rules out."""
    profile, expect = case["profile"], case["expect"]
    async with agent(**profile) as a:
        found = await a.ok("search_restaurants", query=case["text"], limit=20)
        await a.assert_nothing_happened()
    for dish in dish_views(found):
        assert dish["compatible"] is True, (case["id"], dish)
        if tag := expect.get("no_allergen"):
            assert tag not in _tags(dish), (case["id"], dish)
        if expect.get("diet_ok") and profile["diet"] in ("veg", "jain"):
            assert dataset_dishes()[dish["id"]]["veg_type"] == "veg", (case["id"], dish)
