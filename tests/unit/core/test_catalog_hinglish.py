"""Search reads Hinglish and misspelt food words, and spelling help never widens a profile."""

from typing import Any

import pytest

from tests.conftest import MakeUser
from tests.unit.core.test_query_diet_corpus import HINGLISH_CORPUS
from twiggy.core.catalog import get_menu, search_restaurants
from twiggy.core.lexicon import normalize_query
from twiggy.core.query_diet import parse_query_diet
from twiggy.core.types import Ctx


def _dishes(out: Any) -> list[Any]:
    return [d for r in out.restaurants for d in r.matching_dishes] + list(out.similar_in_city)


def _hits(out: Any) -> list[tuple[str, list[str]]]:
    return [(r.id, [d.id for d in r.matching_dishes]) for r in out.restaurants]


@pytest.mark.parametrize(
    ("hinglish", "english", "city"),
    [
        ("chiken biriyani", "chicken biryani", "Mumbai"),
        ("mujhe ek panner biriyani chahiye", "paneer biryani", "Bengaluru"),
        ("mysore masala dosai", "mysore masala dosa", "Bengaluru"),
        ("murgh biryani mangwa do", "chicken biryani", "Delhi"),
        ("jhinga kari", "prawn curry", "Chennai"),
        ("anda chawal", "egg rice", "Hyderabad"),
        ("kuch meetha", "dessert", "Pune"),
    ],
)
async def test_search_understands_variants(
    make_user: MakeUser, hinglish: str, english: str, city: str
):
    u = await make_user(diet="nonveg", allergens=[], city=city)
    plain = await search_restaurants(u, query=english, limit=20)
    assert plain.restaurants, english
    assert _hits(await search_restaurants(u, query=hinglish, limit=20)) == _hits(plain)


async def test_spelling_help_never_widens_what_is_allowed(make_user: MakeUser):  # Review Focus 1
    u = await make_user(diet="nonveg", allergens=["shellfish"], city="Chennai")
    for query in ("jhinga kari", "jhinga curry", "prawn kari", "jheenga", "kekda masala"):
        out = await search_restaurants(u, query=query, limit=20)
        assert all("shellfish" not in d.allergens for d in _dishes(out)), query
        assert all(d.compatible for d in _dishes(out)), query
        if not out.restaurants:
            assert "all_matches_blocked" in [m.code for m in out.messages], query


async def test_bina_anda_excludes_egg(make_user: MakeUser):
    u = await make_user(diet="nonveg", allergens=[], city="Hyderabad")
    with_egg = await search_restaurants(u, query="anda biryani", limit=20)
    assert any("egg" in d.allergens for d in _dishes(with_egg))  # the dataset has Egg Biryani
    queries = ("bina anda biryani", "anda ke bina biryani", "biryani, anda nahi")
    for query in (*queries, "biryani chahiye, anda nahi"):
        out = await search_restaurants(u, query=query, limit=20)
        assert out.restaurants, query
        assert all("egg" not in d.allergens for d in _dishes(out)), query
        applied = next(m for m in out.messages if m.code == "query_filters_applied")
        assert "egg" in applied.content, query


async def test_a_negated_dish_is_reported_not_searched(make_user: MakeUser):
    u = await make_user(diet="nonveg", allergens=[], city="Bengaluru")
    out = await search_restaurants(u, query="bina chicken biryani", limit=20)
    notes = [m.content for m in out.messages if m.code == "filter_not_applied"]
    assert len(notes) == 1 and notes[0].startswith("Couldn't apply 'without chicken' as a filter;")


async def test_menu_query_understands_variants(veg: Ctx):
    menu = await get_menu(veg, restaurant_id="R001", query="mysore masala dosai")
    assert menu.dishes and all("Mysore Masala Dosa" in d.name for d in menu.dishes)


@pytest.mark.parametrize("query", [row[0] for row in HINGLISH_CORPUS])
async def test_hinglish_queries_never_widen_the_profile(veg: Ctx, query: str):
    """Over the Hinglish corpus: no returned dish breaks the profile or a query exclusion."""
    parsed = parse_query_diet(normalize_query(query))
    out = await search_restaurants(veg, query=query, limit=20)
    for d in _dishes(out):
        assert d.compatible and d.veg_type == "veg" and "peanut" not in d.allergens
        assert not set(parsed.exclude) & set(d.allergens)
    assert out.applied.allergens == ["peanut"] and out.applied.diet == "veg"
