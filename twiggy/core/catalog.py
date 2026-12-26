"""Catalogue search and menus, already filtered for the caller's diet and allergens.

Search is food first: restaurant names in the dataset do not follow their cuisine
("Biryani Express 31" sells desserts), so a restaurant name only counts when no
restaurant in the searched area sells matching food, and only for a strong match.
The server never substitutes a different restaurant; with no match anywhere it
offers `did_you_mean` suggestions instead.

Queries may be whole sentences. `read_request` takes out, in order: a restaurant named in
full, limits ("under 150", "in 30 minutes"), Hinglish and misspellings (`lexicon`), diet
words, spice, and words that only make it a request. What is left is food. Limits and diet
words only narrow a search; spelling help only finds more of what the profile already
allows; every diet and allergen check runs on dish tags, never on names.

Nothing a restaurant wrote about itself reaches a caller: `get_menu`'s `about` is built from
our own fields, and a description that tried to instruct AI agents is only mentioned.
Nothing here commits.

Search reads every dish (about 3,000) to match food words. Dishes never change while the
server runs (only the seed command writes them), so search keeps one read-only copy per
database for the life of the process (`_catalog_dishes`). Restaurants are read fresh on
every call: there are few, and `is_open` is theirs.
"""

import dataclasses
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from twiggy.core.constants import FAR_DISTANCE_KM, OTHER_CITY_KM
from twiggy.core.errors import DomainError
from twiggy.core.geo import haversine_km, travel_minutes
from twiggy.core.lexicon import normalize_query
from twiggy.core.mentions import IN_DISH_NAMES, read_mentions
from twiggy.core.policy import allergen_tags, check_dish
from twiggy.core.query_diet import (
    DISH_HEADS,
    MENU_WORDS,
    QueryDiet,
    names_allergen,
    parse_query_diet,
)
from twiggy.core.query_limits import (
    CHEAPEST_WORDS,
    CHOOSE_FOR_ME,
    DESCRIPTIVE_WORDS,
    FASTEST_WORDS,
    LIST_JOINER,
    MEAL_WORDS,
    REFERS_BACK,
    REQUEST_WORDS,
    QueryLimits,
    Spice,
    read_limits,
    read_spice,
)
from twiggy.core.types import (
    CartRestaurantRef,
    Ctx,
    DishView,
    LatLng,
    LocatedDishView,
    Message,
    Profile,
)
from twiggy.core.users import get_profile, resolve_address
from twiggy.core.wording import mentions_allergy, plain_wording, unread_script
from twiggy.db.models import Address, Dish, Restaurant

MAX_LIMIT = 20
MAX_MATCHING_DISHES = 3
MAX_SIMILAR = 3
NOTHING_SIMILAR = (
    " Nothing like it is available locally either. To offer something, search again with no "
    "query or cuisine and the same other filters, and name one or two of those dishes."
)
MAX_SUGGESTIONS = 3
DESSERTS = "Desserts"  # listed last when someone asks for lunch or dinner
OPEN_ENDED = Message(
    code="request_open_ended",
    severity="requires_buyer_input",
    content="The user has not said what they want to eat. Unless they already told you to "
    "choose, do not pick for them: ask one short question, such as what kind of food or how "
    "much to spend, and end your turn.",
)

# Common dishes and drinks this menu has none of. A word here that matches nothing is the dish
# itself, not a detail that can be left out of the search.
NOT_ON_THE_MENU = frozenset(
    {
        *("burger", "pizza", "pasta", "lasagna", "sandwich", "sub", "wrap", "taco", "tacos"),
        *("burrito", "quesadilla", "nachos", "sushi", "ramen", "pho", "noodle soup", "momo"),
        *("momos", "dumpling", "dumplings", "dimsum", "soup", "naan", "roti", "kulcha", "poori"),
        *("pulao", "pilaf", "kebab", "kabab", "tandoori", "shawarma", "falafel", "hummus"),
        *("samosa", "kachori", "pakora", "bhajiya", "poha", "uttapam", "appam", "pongal", "rasam"),
        *("korma", "vindaloo", "kofta", "rajma", "haleem", "nihari", "keema", "omelette", "omelet"),
        *("maggi", "fries", "wings", "steak", "hotdog", "popcorn", "waffle", "pancake"),
        *("pancakes", "cake", "pastry", "donut", "doughnut", "cookie", "cookies", "muffin"),
        *("pie", "kulfi", "ice", "icecream", "jalebi", "ladoo", "laddu", "barfi", "halwa", "kheer"),
        *("payasam", "chai", "tea", "coffee", "lassi", "juice", "shake", "milkshake", "smoothie"),
        *("coke", "pepsi", "soda", "beer", "water", "buttermilk", "toast", "bagel", "croissant"),
    }
)

NO_WORDS = Message(
    code="search_had_no_words",
    severity="info",
    content="This search carried nothing the user said. If their message mentioned any food, "
    "price, time, allergy or person to order for, search again with that message as query, "
    "word for word, so that it is applied. If it did not, ask one short question and end your "
    "turn.",
)

_WORD = re.compile(r"[a-z0-9]+")


# --- the dish catalogue -------------------------------------------------------------------


@dataclass(frozen=True)
class DishRow:
    """A dish as search reads it: plain values, safe to share between requests."""

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str, ...]
    price: int
    prep_minutes: int
    rating: float


_DISH_COLUMNS = (
    Dish.id,
    Dish.restaurant_id,
    Dish.name,
    Dish.veg_type,
    Dish.jain_friendly,
    Dish.spice_level,
    Dish.allergens,
    Dish.price,
    Dish.prep_minutes,
    Dish.rating,
)
# Database URL -> every dish, by id. Filled on first search; see the module docstring.
_dish_cache: dict[str, tuple[DishRow, ...]] = {}


def clear_catalog_cache() -> None:
    """Forget the cached dishes; the next search reads them again."""
    _dish_cache.clear()


async def _catalog_dishes(session: AsyncSession) -> tuple[DishRow, ...]:
    bind = session.bind
    engine = bind.engine if isinstance(bind, AsyncConnection) else bind
    key = engine.url.render_as_string(hide_password=True) if engine is not None else ""
    cached = _dish_cache.get(key)
    if cached is None:
        rows = await session.execute(select(*_DISH_COLUMNS).order_by(Dish.id))
        cached = tuple(
            DishRow(
                id=r.id,
                restaurant_id=r.restaurant_id,
                name=r.name,
                veg_type=r.veg_type,
                jain_friendly=r.jain_friendly,
                spice_level=r.spice_level,
                allergens=tuple(r.allergens),
                price=r.price,
                prep_minutes=r.prep_minutes,
                rating=r.rating,
            )
            for r in rows
        )
        _dish_cache[key] = cached
    return cached


# --- result shapes ----------------------------------------------------------------------


class AppliedProfile(BaseModel):
    city: str
    diet: str | None
    allergens: list[str]


class RestaurantHit(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    distance_km: float
    travel_minutes: int
    eta_minutes: int
    matching_dishes: list[DishView]


class SearchResult(BaseModel):
    restaurants: list[RestaurantHit]
    total_matches: int
    scope: Literal["city", "other_cities"]
    applied: AppliedProfile
    similar_in_city: list[LocatedDishView]
    # Same shape as the cart's restaurant reference: id, name, is_open.
    did_you_mean: list[CartRestaurantRef] | None
    messages: list[Message]


class RestaurantInfo(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    open_hours: str
    distance_km: float
    travel_minutes: int


class MenuResult(BaseModel):
    restaurant: RestaurantInfo
    about: str  # server-written; never the restaurant's own words
    dishes: list[DishView]
    messages: list[Message]


# --- words ------------------------------------------------------------------------------


# What people call these dishes, though their names do not say so.
_ALSO_CALLED: dict[str, frozenset[str]] = {
    "curry": frozenset(
        {"butter chicken", "chettinad chicken", "rogan josh", "kadai paneer", "crab masala"}
        | {"paneer butter masala", "dal makhani"}
    ),
}


def _split(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 1 and word.endswith("s") else word


def _word_matches_word(word: str, name_word: str) -> bool:
    if word.isdigit():
        return word == name_word
    return name_word.startswith(word) or _stem(name_word).startswith(_stem(word))


def word_matches(word: str, name: str) -> bool:
    """True when some word of `name` starts with `word`, ignoring case and a trailing "s".

    A purely numeric word must equal a whole name word ("7" does not match "79").
    """
    word = word.lower()
    return any(_word_matches_word(word, name_word) for name_word in _split(name))


def _all_match(words: Iterable[str], name: str) -> bool:
    return all(word_matches(w, name) or _is_kind_of(w, name) for w in words)


def dishes_called(words: Iterable[str], names: Iterable[str]) -> set[str]:
    """The kinds of dish, sizes apart, that `words` fit. Words that no dish is called by say
    nothing about which, unless none of them is known."""
    names = set(names)
    known = [w for w in words if not w.isdigit() and any(word_matches(w, n) for n in names)]
    if not known:
        return set()
    return {n.split(" (")[0] for n in names if _all_match(known, n)}


async def dish_names(session: AsyncSession) -> frozenset[str]:
    return frozenset(d.name for d in await _catalog_dishes(session))


def _is_kind_of(word: str, name: str) -> bool:
    called = _ALSO_CALLED.get(_stem(word))
    return called is not None and name.split(" (")[0].lower() in called


@dataclass(frozen=True)
class Request:
    """What a search sentence asks for."""

    named: Restaurant | None  # a restaurant named in full
    refers_back: bool  # "same as that": to something this server has not seen
    left_out: tuple[Restaurant, ...]  # "not from Biryani Hub 96"
    not_searched: tuple[Restaurant, ...]  # named as well as `named`
    limits: QueryLimits
    diet: QueryDiet
    spice: Spice
    words: list[str]  # food, or a restaurant we do not know
    descriptive: list[str]  # "light", "filling": nothing in the menu data says so
    cheapest: bool
    fastest: bool
    rates_places: bool  # the rating asked for is the restaurant's
    a_meal: bool
    groups: list[list[str]]  # the food words, one list for each dish named
    allergy_unclear: bool  # it speaks of an allergy, and what to is not known
    unread: bool  # partly in letters that are not read
    open_ended: bool  # it says nothing about what to eat: "something nice", "make it two"

    def describe(self) -> str:
        parts = [self.diet.describe(), *self.limits.describe(), *self.spice.describe()]
        parts.extend(f"nothing from {r.name}" for r in self.left_out)
        return "; ".join(p for p in parts if p)


# What comes right before the name of a restaurant the user does not want.
_NOT_FROM = re.compile(
    r"(?:\b(?:but|and)\s+)?\b(?:do\s+not|don['\u2019]?t|not|no|neither|nor|never(?:\s+again)?|nothing|except"
    r"|excluding|exclude|avoid|skip|without|remove|blacklist|block|boycott|ban|banned|barring|minus"
    r"|had\s+enough\s+of|done\s+with|(?:other|rather)\s+than|(?:anywhere|anyone|anything|everywhere)\s+but)"
    r"(?:\s+(?:order|ordering|get|want|use|like|trust|it|anything|food|more|for|from|at|the"
    r"|restaurants?)|\s*[:=])*\s*$",
    re.IGNORECASE,
)


# "I hate X", "tired of X", "last time X was bad", "X is too far".
_BAD_BEFORE = re.compile(
    r"\b(?:hate|hated|dislike|disliked|tired\s+of|sick\s+of|bored\s+(?:of|with)|instead\s+of|swap|swapping|replace"
    r"|fed\s+up\s+(?:of|with))\s+(?:the\s+food\s+(?:from|at)\s+)?$",
    re.IGNORECASE,
)
_BAD_AFTER = re.compile(
    r"^\s*(?:(?:is|was|are|were|has\s+been|tastes?|took|takes)\s+)(?:(?:too|so|very|really|always"
    r"|quite|just|a\s+bit)\s+){0,2}(?:far|bad|awful|terrible|horrible|slow|late|cold|expensive"
    r"|overpriced|costly|disappointing|poor|rude|dirty|disgusting|gross|not\s+(?:good|nice|great)"
    r"|(?:the\s+)?worst|a\s+no|off|banned|out)\b(?!\s*\?)"
    # "messed up my order", "gave me food poisoning", "always comes late"
    r"|^\s*(?:[a-z]+\s+){1,5}?(?:poisoning|sick|ill|late|wrong|messed|ruined|spoilt|spoiled|stale"
    r"|cheated|overcharged|hair|cockroach|complaint|refund)\b"
    r"|^\s*(?:messed|ruined|cheated|overcharged|spoiled|spoilt|disappointed)\b"
    r"|^\s*(?:se|ka|ke|ki)\s+(?:nahi|nahin|nhi|mat|alawa|siva\w*)\b|^\s*(?:nahi|mat)\b",
    re.IGNORECASE,
)
_SOMEWHERE_ELSE = re.compile(
    r"\b(?:elsewhere|some\s*where\s+else|(?:an)?other\s+(?:restaurant|place|kitchen)s?"
    r"|(?:a\s+)?different\s+(?:restaurant|place))\b",
    re.IGNORECASE,
)
# "from X, or elsewhere if it is closed", "not from anywhere else": X is wanted.
_CONDITION = re.compile(
    r"\b(?:if|unless|otherwise|or|not|never|no|nor|without|only|when|in\s+case)\b|n['\u2019]t\b",
    re.I,
)
# "avoid peanuts and Dosa Junction 7": the name ends a list that a negation began.
_LISTED_WITH_NOT = re.compile(
    r"\b(?:do\s+not|don['\u2019]?t|not|no|neither|never|except|excluding|exclude|avoid|skip|without)\b"
    r"[^.;:!?]*?(\s*(?:\b(?:and|or|nor)\b|[&/+])\s*)$",
    re.IGNORECASE,
)
# Sentences where "not from X" wants X and nothing else: "if it is not from X, don't order",
# "do not order from anywhere but X", "why not X".
_ONLY_FROM = re.compile(
    r"\b(?:if|unless|why)\b[^.,;:!?]*$"
    r"|\b(?:not|don['\u2019]?t|never|no|nothing|nowhere)\b[^.,;:!?]*"
    r"\b(?:but|except|than)(?:\s+(?:from|at|the))*\s*$",
    re.IGNORECASE,
)
_NEXT_IN_LIST = re.compile(r"((?:\s*(?:[,&/+]|\b(?:and|or|nor)\b))+)\s*", re.IGNORECASE)


def _start_of_refusal(before: str) -> int | None:
    """Where "not from" starts, if the restaurant named after `before` is not wanted."""
    if _ONLY_FROM.search(before):
        return None
    if refused := _NOT_FROM.search(before):
        return refused.start()
    listed = _LISTED_WITH_NOT.search(before)
    return listed.start(1) if listed else None


def _not_wanted(before: str, after: str) -> bool:
    """Whether what is said about a restaurant means "not this one"."""
    if re.search(r"\b(?:if|unless|in\s+case)\b[^.;!?]*$", before, re.IGNORECASE):
        return False
    if re.search(
        r"(?:\bnot|\bnever|n['\u2019]?t)\s+(?:hate|dislike)\w*\s*$", before, re.IGNORECASE
    ):
        return False
    if _BAD_BEFORE.search(before) or _BAD_AFTER.search(after):
        return True
    around = f"{before} . {after}"
    return _SOMEWHERE_ELSE.search(around) is not None and _CONDITION.search(around) is None


def _after_refused(after: str, restaurants: Iterable[Restaurant]) -> str:
    """The text after a refused name, still negated where its list goes on: "not from X or Y",
    "avoid X and peanuts"."""
    joiner = _NEXT_IN_LIST.match(after)
    if joiner is None:
        return after
    rest = after[joiner.end() :]
    comma = joiner[1].strip() == ","  # "not from X, egg biryani please": the comma starts the dish
    another = _named_restaurant(rest, restaurants)
    goes_on = another is not None and _split(another[1]) in ([], ["from"])
    if goes_on and comma and another is not None:
        goes_on = not _split(
            another[2]
        )  # "exclude X, Y" and no more; "not from X, Y please" wants Y
    if goes_on or any(names_allergen(item, whole=comma) for item in LIST_JOINER.split(rest)):
        return f" no {rest}"
    return after


def _first_longest(m: re.Match[str]) -> tuple[int, int]:
    return m.start(), -m.end()


_NUMBERED_NAME = re.compile(
    r"\b([a-z]{3,})\s*([a-z]{2,})\s*(?:no\.?\s*|number\s+|#\s*)?(\d{1,3})\b"
)
_NUMBERS = {
    **{"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8},
    **{"nine": 9, "ten": 10, "eleven": 11, "twelve": 12},
}
_NUMBER_WORDS = re.compile(
    r"\b(junction|cafe|corner|darbar|express|hub|kitchen|point|co|grill|house|tadka|tiffin|jn)\s+"
    rf"({'|'.join(_NUMBERS)})\b"
)
_RESTAURANT_ID = re.compile(r"\br0*(\d{1,3})\b")


def _nearly_named(
    lowered: str, restaurants: Iterable[Restaurant]
) -> tuple[Restaurant, re.Match[str]] | None:
    """A restaurant misspelt, by its number: "Dosa Juncton 7". The words must be close, so
    another place with that number is never taken for it."""
    numbered = {_split(r.name)[-1]: r for r in restaurants if _split(r.name)}
    if (by_id := _RESTAURANT_ID.search(lowered)) and by_id[1] in numbered:
        return numbered[by_id[1]], by_id
    for found in _NUMBERED_NAME.finditer(lowered):
        restaurant = numbered.get(found[3].lstrip("0"))
        if restaurant is None:
            continue
        written, name = f"{found[1]}{found[2]}", "".join(_split(restaurant.name)[:-1])
        written = re.sub(r"jn$", "junction", written.replace("company", "co"))
        if SequenceMatcher(None, written, name).ratio() >= NEARLY:
            return restaurant, found
    return _without_its_number(lowered, restaurants)


def _without_its_number(
    lowered: str, restaurants: Iterable[Restaurant]
) -> tuple[Restaurant, re.Match[str]] | None:
    """ "Grill Co", when there is one place called that. Not when the words name food as well."""
    by_name: dict[str, list[Restaurant]] = {}
    for r in restaurants:
        by_name.setdefault(" ".join(_split(r.name)[:-1]), []).append(r)
    for name, places in by_name.items():
        if len(places) != 1 or name not in lowered or not set(name.split()) - DISH_HEADS:
            continue
        if found := re.search(rf"\b{re.escape(name)}\b(?!\s*\d)", lowered):
            return places[0], found
    return None


NEARLY = 0.88


def _named_restaurant(
    query: str, restaurants: Iterable[Restaurant]
) -> tuple[Restaurant, str, str] | None:
    """The first restaurant whose whole name is in the query, and the text around the name."""
    lowered = _NUMBER_WORDS.sub(lambda m: f"{m[1]} {_NUMBERS[m[2]]}", query.lower())
    if lowered != query.lower():
        query = lowered
    best: tuple[Restaurant, re.Match[str]] | None = None
    for r in restaurants:
        name_words = _split(r.name)
        if len(name_words) < 2 or not lowered.count(name_words[0]):
            continue
        pattern = r"\b" + r"\W+".join(map(re.escape, name_words)) + r"\b"
        found = re.search(pattern, lowered)
        if found and (best is None or _first_longest(found) < _first_longest(best[1])):
            best = (r, found)
    if best is None:
        best = _nearly_named(lowered, restaurants)
    if best is None:
        return None
    restaurant, found = best
    return restaurant, query[: found.start()], query[found.end() :]


def _too_short_to_be_food(word: str) -> bool:
    """In a sentence, "man" is not the start of Manchurian, nor "up" of upma. Typed alone, "pan"
    may be: the search box looks as one types."""
    known = {word, f"{word}s", _stem(word)} & (MENU_WORDS | NOT_ON_THE_MENU)
    return len(word) < 4 and not word.isdigit() and not known


def _read_diet(text: str) -> QueryDiet:
    """Diet and allergen words, with what every allergen named is there for (`mentions`)."""
    mentions = read_mentions(text)
    diet = parse_query_diet(normalize_query(mentions.text))
    # One the parser kept as food, though no dish is named by it, is no food to look for.
    stray = {w for w in diet.words if _never_names_a_dish(w)}
    left_out = {*diet.exclude, *mentions.avoid, *(t for w in stray for t in allergen_tags(w) or ())}
    return dataclasses.replace(
        diet,
        exclude=tuple(sorted(left_out)),
        words=tuple(w for w in diet.words if w not in stray),
    )


def _never_names_a_dish(word: str) -> bool:
    if word in IN_DISH_NAMES:
        return False
    tags = allergen_tags(word)
    return tags in (["gluten"], ["soy"], ["tree_nut"], ["peanut", "tree_nut"]) or word == "dairy"


def _allergy_not_named(text: str) -> bool:
    """Whether some sentence speaks of an allergy, and neither it nor the next says to what.
    "A biryani without egg. I have a bad allergy": the egg may not be the allergy."""
    sentences = [s for s in re.split(r"[.;!?\n]+(?=\s|$)", text) if s.strip()]
    if not any(map(mentions_allergy, sentences)):
        return False
    read = [_read_diet(plain_wording(s)) for s in sentences]
    return any(
        mentions_allergy(sentence)
        and not (read[i].exclude or read[i].not_applied)
        and not (i + 1 < len(read) and read[i + 1].exclude)
        for i, sentence in enumerate(sentences)
    )


_SIZES = frozenset({"regular", "large", "combo", "special", "full", "half", "small", "big"})


def _dishes_named(groups: Sequence[Sequence[str]], words: Sequence[str]) -> list[list[str]]:
    """The food words of each dish: "one large and one regular dosa" is two sizes of one."""
    kept = [[w for w in g if w in words and not w.isdigit()] for g in groups]
    dishes = [g for g in kept if set(g) - _SIZES]
    if len(dishes) < len([g for g in kept if g]):  # a size on its own: any size will do
        return [[w for w in g if w not in _SIZES] for g in dishes]
    return dishes


def read_request(query: str | None, restaurants: Iterable[Restaurant] = ()) -> Request:
    """Read a search sentence (see the module docstring for the order)."""
    text = plain_wording(query or "")
    named: Restaurant | None = None
    left_out: list[Restaurant] = []
    not_searched: list[Restaurant] = []
    restaurants = list(restaurants)
    while found := _named_restaurant(text, restaurants):
        restaurant, before, after = found
        restaurants.remove(restaurant)
        refused_at = _start_of_refusal(before)
        if refused_at is not None:
            left_out.append(restaurant)
            before = before[:refused_at]
            after = _after_refused(after, restaurants)
        elif _not_wanted(before, after):
            left_out.append(restaurant)
            before, after = _BAD_BEFORE.sub(" ", before), _BAD_AFTER.sub(" ", after)
        elif named is None:
            named = restaurant
        else:
            not_searched.append(restaurant)
        text = f"{before} {after}"
    limits = read_limits(text)
    # Spelling first, then diet words: "bina anda" must reach the parser as "without egg".
    diet = _read_diet(limits.rest)
    spice = read_spice(diet.words)
    words = [
        w
        for w in spice.words
        if w not in REQUEST_WORDS | DESCRIPTIVE_WORDS
        and (len(spice.words) == 1 or not _too_short_to_be_food(w))
    ]
    if len(words) < len(spice.words) and all(w.isdigit() for w in words):
        words = []  # "dinner for 4": a count, not the 4 in a restaurant's name
    descriptive = [w for w in spice.words if w in DESCRIPTIVE_WORDS]
    said = set(_split(text))
    open_ended = (
        bool(said)
        and named is None
        and not left_out
        and not (words or descriptive)
        and limits
        == QueryLimits(rest=limits.rest, min_total=limits.min_total, open_for=limits.open_for)
        and spice == Spice(words=spice.words)
        and not (diet.describe() or diet.not_applied)
        and not said & (CHOOSE_FOR_ME | CHEAPEST_WORDS)
    )
    return Request(
        named=named,
        refers_back=bool(said & REFERS_BACK),
        left_out=tuple(left_out),
        not_searched=tuple(not_searched),
        limits=limits,
        diet=diet,
        spice=spice,
        words=words,
        descriptive=descriptive,
        a_meal=bool(said & MEAL_WORDS),
        cheapest=bool(said & CHEAPEST_WORDS),
        fastest=bool(said & FASTEST_WORDS),
        rates_places=bool(said & {"restaurant", "restaurants", "place", "places", "kitchen"}),
        groups=_dishes_named(diet.groups, words),
        allergy_unclear=_allergy_not_named(query or ""),
        unread=unread_script(query or ""),
        open_ended=open_ended,
    )


# --- validation ---------------------------------------------------------------------------


def _invalid(field: str, message: str) -> DomainError:
    return DomainError("invalid_input", message, details={"field": field})


def _check_spice(min_spice: int | None, max_spice: int | None) -> None:
    for field, value in (("min_spice_level", min_spice), ("max_spice_level", max_spice)):
        if value is not None and not 1 <= value <= 5:
            raise _invalid(field, f"{field} must be between 1 and 5.")
    if min_spice is not None and max_spice is not None and min_spice > max_spice:
        raise _invalid("min_spice_level", "min_spice_level is above max_spice_level.")


def _check_non_negative(field: str, value: float | None) -> None:
    if value is not None and value < 0:
        raise _invalid(field, f"{field} must not be negative.")


# --- dish views and filters ---------------------------------------------------------------


def _least(*values: int | None) -> int | None:
    return min((v for v in values if v is not None), default=None)


def _most[N: (int, float)](*values: N | None) -> N | None:
    return max((v for v in values if v is not None), default=None)


@dataclass(frozen=True)
class _DishFilters:
    veg_only: bool = False
    max_price: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    max_eta: int | None = None
    jain_only: bool = False
    no_meat: bool = False
    meat_only: bool = False
    min_rating: float | None = None  # of the dish: "a chicken dish rated 4 or above"
    not_named: tuple[str, ...] = ()  # "no chicken": dishes with that word in their name

    def narrowed(self, request: Request) -> "_DishFilters":
        """These filters and the ones a sentence states; the stricter of each counts."""
        limits, spice = request.limits, request.spice
        return _DishFilters(
            veg_only=self.veg_only or request.diet.veg_only,
            max_price=_least(self.max_price, limits.max_price),
            min_spice=_most(self.min_spice, spice.minimum),
            max_spice=_least(self.max_spice, spice.maximum),
            max_eta=_least(self.max_eta, limits.max_eta),
            jain_only=self.jain_only or request.diet.jain_only,
            no_meat=self.no_meat or request.diet.no_meat,
            meat_only=self.meat_only or request.diet.meat_only,
            min_rating=self.min_rating if request.rates_places else limits.min_rating,
            not_named=tuple(p.split()[-1] for p in request.diet.not_applied),
        )

    def passes(self, view: DishView) -> bool:
        return (
            (not self.veg_only or view.veg_type == "veg")
            and (not self.jain_only or view.jain_friendly)
            and (not self.no_meat or view.veg_type in ("veg", "egg"))
            and (self.min_rating is None or view.rating >= self.min_rating)
            and not any(word_matches(w, view.name) for w in self.not_named)
            and (not self.meat_only or view.veg_type == "nonveg")
            and (self.max_price is None or view.price <= self.max_price)
            and (self.min_spice is None or view.spice_level >= self.min_spice)
            and (self.max_spice is None or view.spice_level <= self.max_spice)
            and (self.max_eta is None or view.eta_minutes <= self.max_eta)
        )


def to_dish_view(dish: Dish | DishRow, profile: Profile, travel_min: int) -> DishView:
    """A dish as callers see it: ETA from the delivery address and the profile check."""
    compatible, reasons = check_dish(
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        allergens=dish.allergens,
        diet=profile.diet,
        profile_allergens=profile.allergens,
    )
    return DishView(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=dish.name,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        allergens=list(dish.allergens),
        price=dish.price,
        prep_minutes=dish.prep_minutes,
        rating=dish.rating,
        eta_minutes=dish.prep_minutes + travel_min,
        compatible=compatible,
        blocked_reasons=reasons,
    )


def located(view: DishView, restaurant_name: str) -> LocatedDishView:
    """`view` with its restaurant's catalogue name."""
    return LocatedDishView(**dict(view), restaurant_name=restaurant_name)


def _ranked(views: Iterable[DishView], request: Request) -> list[DishView]:
    def key(d: DishView) -> tuple[int, int, float, str]:
        price = d.price if request.cheapest else 0
        return price, d.eta_minutes if request.fastest else 0, -d.rating, d.id

    return sorted(views, key=key)


def _by_rating[V: DishView](views: Iterable[V]) -> list[V]:
    return sorted(views, key=lambda d: (-d.rating, d.id))


# --- shared context -------------------------------------------------------------------------


@dataclass(frozen=True)
class _Caller:
    profile: Profile
    city: str
    origin: LatLng


async def _caller(ctx: Ctx) -> _Caller:
    profile = await get_profile(ctx)
    address: Address = await resolve_address(ctx, None)
    return _Caller(
        profile=profile,
        city=profile.city or address.city,
        origin=LatLng(lat=address.lat, lng=address.lng),
    )


def _distance(caller: _Caller, restaurant: Restaurant) -> tuple[float, int]:
    km = haversine_km(caller.origin, LatLng(lat=restaurant.lat, lng=restaurant.lng))
    return round(km, 1), travel_minutes(km)


def _request_messages(request: Request) -> list[Message]:
    """What a search sentence filtered by, and what in it could not be applied."""
    messages = [
        Message(
            code="filter_not_applied",
            severity="requires_buyer_review",
            content=f"Couldn't apply '{phrase}' as a filter; results may include it. Only dishes "
            "with that word in their name are left out, since menus do not list ingredients.",
        )
        for phrase in request.diet.not_applied
    ]
    if request.allergy_unclear:
        messages.append(
            Message(
                code="allergy_unclear",
                severity="requires_buyer_input",
                content="The request speaks of an allergy or a reaction, but not to what in words "
                "this search reads. Ask the user what must be left out, then search again with "
                "'no' and its name. Until then, no dish here is known to be safe for them.",
            )
        )
    if request.unread:
        messages.append(
            Message(
                code="words_not_read",
                severity="requires_buyer_review",
                content="Part of this search is in letters that are not read. Search again in "
                "English with everything the user said, above all any allergy.",
            )
        )
    if (least := request.limits.min_total) is not None:
        messages.append(
            Message(
                code="least_amount_not_applied",
                severity="info",
                content=f"'At least ₹{least:,}' does not filter dishes. If it is for the whole "
                "order, add enough food to reach it before previewing.",
            )
        )
    if applied := request.describe():
        messages.append(
            Message(
                code="query_filters_applied",
                severity="info",
                content=f"Applied from your search: {applied}.",
            )
        )
    if request.named is not None and request.not_searched:
        others = ", ".join(r.name for r in request.not_searched)
        messages.append(
            Message(
                code="one_restaurant_at_a_time",
                severity="requires_buyer_review",
                content=f"Only {request.named.name} was searched, not {others}. "
                "Search again for each of the others before comparing them.",
            )
        )
    if request.descriptive:
        messages.append(_cannot_tell(request.descriptive))
    return messages


def _cannot_tell(words: Sequence[str]) -> Message:
    return Message(
        code="filter_not_applied",
        severity="info",
        content=f"The menu data does not say which dishes are {' or '.join(words)}. "
        "Pick one that sounds right and say why.",
    )


def restaurant_messages(
    restaurant: Restaurant, km: float, travel: int, *, other_cities: bool
) -> list[Message]:
    """Warnings about a restaurant itself: closed now, or far from the delivery address.
    `other_cities`: whether it can be ordered from when it is in another one."""
    far = _far_message(restaurant, km, travel, other_cities=other_cities)
    return [*_closed_message(restaurant), *far]


def sends_to_other_cities(ctx: Ctx) -> bool:
    """On our own site and in Genie, food comes from the user's city, as on any delivery app.
    An assistant they chose may still order further away: it is told how long that takes, and
    the preview says so before anyone says yes."""
    return ctx.via == "agent"


def _closed_message(restaurant: Restaurant) -> list[Message]:
    if restaurant.is_open:
        return []
    return [
        Message(
            code="restaurant_closed",
            severity="recoverable",
            content=f"{restaurant.name} is closed now and cannot take orders.",
        )
    ]


def _far_message(
    restaurant: Restaurant, km: float, travel: int, *, other_cities: bool
) -> list[Message]:
    if km <= FAR_DISTANCE_KM:
        return []
    if km <= OTHER_CITY_KM:
        about = f"{km:.0f} km away. Delivery would take about {travel} minutes."
    elif other_cities:
        about = (
            f"in {restaurant.city}, {km:.0f} km away. It can be ordered from, but delivery would "
            f"take about {travel} minutes."
        )
    else:
        about = (
            f"in {restaurant.city}, {km:.0f} km away, and cannot deliver to this address. Choose "
            f"a restaurant in the same city, or a delivery address in {restaurant.city}."
        )
    return [
        Message(
            code="far_restaurant",
            severity="requires_buyer_review",
            content=f"{restaurant.name} is {about}",
        )
    ]


def check_delivers_to(ctx: Ctx, restaurant: Restaurant, address: Address) -> None:
    """Restaurants deliver in their own city, to any address there."""
    if restaurant.city != address.city and not sends_to_other_cities(ctx):
        raise _out_of_area(restaurant, address.city)


async def check_can_deliver(ctx: Ctx, restaurant: Restaurant) -> None:
    """The same before an address is chosen: one of the caller's has to be in that city."""
    if sends_to_other_cities(ctx):
        return
    cities = set(
        await ctx.session.scalars(select(Address.city).where(Address.user_id == ctx.user_id))
    )
    if cities and restaurant.city not in cities:
        raise _out_of_area(restaurant, ", ".join(sorted(cities)))


def _other_cities_note(ctx: Ctx) -> str:
    if sends_to_other_cities(ctx):
        return "They can be ordered from, but the food would take hours to arrive."
    return "They cannot deliver to the user's address."


def _out_of_area(restaurant: Restaurant, delivery_city: str) -> DomainError:
    return DomainError(
        "out_of_delivery_area",
        f"{restaurant.name} is in {restaurant.city} and does not deliver to {delivery_city}. "
        f"Choose a restaurant in {delivery_city}, or a delivery address in {restaurant.city}.",
        details={
            "restaurant_id": restaurant.id,
            "restaurant_city": restaurant.city,
            "delivery_city": delivery_city,
        },
    )


def about_restaurant(restaurant: Restaurant) -> str:
    """One line about a restaurant, from our own fields only."""
    return (
        f"{restaurant.cuisine} in {restaurant.city}, rated {restaurant.rating:.1f} out of 5. "
        f"Hours: {restaurant.open_hours}."
    )


def _withheld_message(restaurant: Restaurant) -> list[Message]:
    if not restaurant.injection_flag:
        return []
    return [
        Message(
            code="description_withheld",
            severity="info",
            content="This restaurant's own description was left out because it held text aimed "
            "at AI assistants. Its dishes can be ordered as usual.",
        )
    ]


def untracked_message(profile: Profile) -> list[Message]:
    if not profile.allergens_untracked:
        return []
    names = ", ".join(profile.allergens_untracked)
    return [
        Message(
            code="allergen_untracked",
            severity="requires_buyer_review",
            content=f"Your allergens {names} are not tracked in the menu data and cannot be "
            "checked. Confirm with the restaurant before ordering.",
        )
    ]


# --- search ------------------------------------------------------------------------------------


@dataclass
class _Candidate:
    restaurant: Restaurant
    matching: list[DishRow]
    named: tuple[list[DishRow], ...] = ()  # when several dishes were named, those for each


def _food_match(
    restaurant: Restaurant, dishes: Sequence[DishRow], words: list[str]
) -> list[DishRow]:
    """Dishes that match the query as food: cuisine words plus one dish name for the rest."""
    rest = [w for w in words if not word_matches(w, restaurant.cuisine)]
    if not rest:
        return list(dishes)
    return [d for d in dishes if _all_match(rest, d.name)]


def _on_menu(restaurant: Restaurant, dishes: Sequence[DishRow], words: list[str]) -> list[DishRow]:
    """`words` on one restaurant's menu: by dish name, else by its cuisine ("a dessert")."""
    return [d for d in dishes if _all_match(words, d.name)] or _food_match(
        restaurant, dishes, words
    )


def _several(restaurant: Restaurant, menu: Sequence[DishRow], groups: list[list[str]]):
    """The restaurant with every dish that is one of those named ("a dosa and a vada")."""
    named = tuple(found for g in groups if (found := _on_menu(restaurant, menu, g)))
    matching = {d.id: d for found in named for d in found}
    return _Candidate(restaurant, list(matching.values()), named)


def _strong_name_match(restaurant: Restaurant, words: list[str]) -> bool:
    """Every word is in the name, and the query names its number or two of its words."""
    if not _all_match(words, restaurant.name):
        return False
    name_words = _split(restaurant.name)
    if any(w.isdigit() and w in name_words for w in words):
        return True
    matched = [nw for nw in name_words if any(_word_matches_word(w, nw) for w in words)]
    return len(matched) >= 2


def _candidates(
    pool: Sequence[Restaurant],
    dishes: dict[str, list[DishRow]],
    food_words: list[str],
    name_words: list[str],
) -> list[_Candidate]:
    """Food match first, then a strong name match; no name words means no query."""
    if not name_words:
        return [_Candidate(r, dishes.get(r.id, [])) for r in pool]
    if food_words:
        food = [_Candidate(r, _food_match(r, dishes.get(r.id, []), food_words)) for r in pool]
        food = [c for c in food if c.matching]
        if food:
            return food
    return [_Candidate(r, dishes.get(r.id, [])) for r in pool if _strong_name_match(r, name_words)]


ASK_BEFORE_SWITCHING = " Say so, and order from another restaurant only if they say that is fine."


def _nothing_here(restaurant: Restaurant, words: Sequence[str]) -> Message:
    return Message(
        code="no_dish_match",
        severity="requires_buyer_review",
        content=f"{restaurant.name} has no dish matching '{' '.join(words)}'."
        + ASK_BEFORE_SWITCHING,
    )


def _named_candidate(
    restaurant: Restaurant,
    dishes: dict[str, list[DishRow]],
    food_words: list[str],
    groups: list[list[str]],
    include_closed: bool,
) -> tuple[list[_Candidate], list[Message]]:
    """The one restaurant the user named, with the dishes they asked for there."""
    menu = dishes.get(restaurant.id, [])
    found = _Candidate(restaurant, _on_menu(restaurant, menu, food_words))
    if not found.matching and len(groups) > 1:
        found = _several(restaurant, menu, groups)
    messages = [
        m.model_copy(update={"content": m.content + ASK_BEFORE_SWITCHING})
        for m in _closed_message(restaurant)
    ]
    if food_words and not found.matching:
        messages.append(_nothing_here(restaurant, food_words))
    if not found.matching or not (restaurant.is_open or include_closed):
        return [], messages
    return [found], messages


def _several_message(groups: list[list[str]], most: int) -> Message:
    dishes = ", ".join(f"'{' '.join(g)}'" for g in groups)
    return Message(
        code="several_dishes",
        severity="requires_buyer_review",
        content=f"The user named several dishes: {dishes}. An order comes from one restaurant. "
        + (
            "Those listed first have a dish for each of them."
            if most == len(groups)
            else "None here has them all that this user can eat and that fits what they asked: say "
            "which is missing before ordering the rest."
        ),
    )


def _vocabulary(restaurants: Iterable[Restaurant], dishes: Iterable[DishRow]) -> set[str]:
    """Every word of every restaurant name, cuisine and dish name in the catalogue."""
    vocab: set[str] = set()
    for r in restaurants:
        vocab.update(_split(r.name), _split(r.cuisine))
    for d in dishes:
        vocab.update(_split(d.name))
    return vocab


def _like_a_name(words: list[str], restaurants: Iterable[Restaurant]) -> bool:
    """Whether a search that found nothing may have been for a restaurant: it has a number or a
    word that places are called by here, or not one word of it is known."""
    called = {w for r in restaurants for w in _split(r.name) if w not in DISH_HEADS}
    food = {w for w in words if w in MENU_WORDS and w not in called}
    return not food or any(w.isdigit() or w in called for w in words)


def _only_food(
    words: list[str], restaurants: Iterable[Restaurant], dishes: Iterable[DishRow]
) -> bool:
    """Whether every word is in some dish name or cuisine, so it is no restaurant's name."""
    food = {w for d in dishes for w in _split(d.name)}
    food.update(w for r in restaurants for w in _split(r.cuisine))
    return all(any(_word_matches_word(w, v) for v in food) for w in words)


def _known_words(words: list[str], vocab: set[str]) -> tuple[list[str], list[str]]:
    """Split query words into those matching something in the catalogue and the rest."""
    known: list[str] = []
    unknown: list[str] = []
    for w in words:
        (known if any(_word_matches_word(w, v) for v in vocab) else unknown).append(w)
    return known, unknown


def _filters_message(filters: _DishFilters, views: Sequence[DishView]) -> Message:
    """Why none of the matches is listed, and the one limit that could give way."""
    given = {
        "veg_only": filters.veg_only or None,
        "max_price": filters.max_price,
        "min_spice_level": filters.min_spice,
        "max_spice_level": filters.max_spice,
        "max_eta_minutes": filters.max_eta,
        "jain_only": filters.jain_only or None,
        "no_meat": filters.no_meat or None,
        "non_veg_only": filters.meat_only or None,
        "dish rating": filters.min_rating,
        "without": " or ".join(filters.not_named) or None,
    }
    active = [f"{name}={value}" for name, value in given.items() if value is not None]
    compatible = [v for v in views if v.compatible]
    advice = "Say so, and ask which of them can change. What they do not eat never does."
    any_price = dataclasses.replace(filters, max_price=None)
    if unsafe := [v for v in views if not v.compatible and filters.passes(v)]:
        why = unsafe[0].blocked_reasons[0].detail
        advice = (
            f"Those that do pass cannot be eaten by this user ({why.rstrip('.')}). Offer a "
            "different kind of dish, and keep every filter about what they eat."
        )
    elif affordable := [v for v in compatible if any_price.passes(v)]:
        # Only the price is in the way, so say by how much: a guess would be a wasted search.
        cheapest = min(affordable, key=lambda v: (v.price, v.id))
        advice = (
            f"The cheapest that fits everything else is {cheapest.name} at ₹{cheapest.price:,}. "
            "That is above the limit, so it needs a yes to that price first."
        )
    return Message(
        code="no_match_with_filters",
        severity="info",
        content=f"Matches exist, but none pass your filters ({', '.join(active)}). {advice}",
    )


def _blocked_message(views: Sequence[DishView], profile: Profile) -> Message:
    """Explain which part of the profile removed every match."""
    diet_blocked = any(r.code == "diet_conflict" for v in views for r in v.blocked_reasons)
    present = {tag for v in views for tag in v.allergens}
    allergens = [a for a in profile.allergens if a in present]
    causes: list[str] = []
    if allergens:
        causes.append(f"they contain {', '.join(a.replace('_', ' ') for a in allergens)}")
    if diet_blocked:
        causes.append(f"they do not fit your {profile.diet or 'unset'} diet")
    return Message(
        code="all_matches_blocked",
        severity="requires_buyer_input",
        content=f"Every match conflicts with your diet or allergens: {' or '.join(causes)}. "
        "Say so. To offer something else, search again for a different kind of food, still naming "
        "what must be left out, and propose one dish.",
    )


def _suggestions(restaurants: Sequence[Restaurant], words: list[str]) -> list[CartRestaurantRef]:
    phrase = " ".join(words)

    def rank(r: Restaurant) -> tuple[bool, int, float, str]:
        name_words = _split(r.name)
        shared_number = any(w.isdigit() and w in name_words for w in words)
        shared_words = sum(1 for w in words if not w.isdigit() and word_matches(w, r.name))
        similarity = SequenceMatcher(None, phrase, r.name.lower()).ratio()
        return (not shared_number, -shared_words, -similarity, r.id)

    best = sorted(restaurants, key=rank)[:MAX_SUGGESTIONS]
    return [CartRestaurantRef(id=r.id, name=r.name, is_open=r.is_open) for r in best]


def _no_such_restaurant(asked: str, closest: Sequence[CartRestaurantRef]) -> list[Message]:
    """What to say when a name matched nothing: one offer the user can answer with a yes."""
    offer = next((r for r in closest if r.is_open), None)
    if offer is None:
        return []
    return [
        Message(
            code="no_such_restaurant",
            severity="requires_buyer_input",
            content=f"Nothing here matches '{asked}'. If it is a restaurant's name, say there is "
            f"none called that. The closest open one is {offer.name} ({offer.id}): call "
            "get_menu for it, and offer one dish that fits them, by name and price, as a yes or no "
            "question. If they say to go ahead or leave it to you, use that dish and show the "
            "preview, unless they wanted only the restaurant they named.",
        )
    ]


async def search_restaurants(
    ctx: Ctx,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    include_closed: bool = False,
    limit: int = 10,
) -> SearchResult:
    """Restaurants for the caller, already filtered for their diet and allergens.

    Searches the caller's city first, then (for a query or cuisine with no match
    there) all cities. Catalogue rows are loaded in two queries and filtered here.
    """
    if not 1 <= limit <= MAX_LIMIT:
        raise _invalid("limit", f"limit must be between 1 and {MAX_LIMIT}.")
    _check_non_negative("max_price", max_price)
    _check_non_negative("max_eta_minutes", max_eta_minutes)
    _check_non_negative("min_rating", min_rating)
    if min_rating is not None and min_rating > 5:
        raise _invalid("min_rating", "min_rating must be between 0 and 5.")
    _check_spice(min_spice_level, max_spice_level)

    caller = await _caller(ctx)
    profile = caller.profile
    # Restaurants fresh from the database; dishes from the process-wide copy.
    restaurants = list(await ctx.session.scalars(select(Restaurant).order_by(Restaurant.id)))
    request = read_request(query, restaurants)
    restaurants = [r for r in restaurants if r not in request.left_out]
    query_diet = request.diet
    # Every remaining word: used for name matches and suggestions.
    cities = {r.city.lower(): r.city for r in restaurants}
    words = [w for w in request.words if w not in cities]
    elsewhere = [c for w, c in cities.items() if w in request.words and c != caller.city]
    cuisine_words = _split(cuisine or "")
    filters = _DishFilters(
        veg_only, max_price, min_spice_level, max_spice_level, max_eta_minutes
    ).narrowed(request)
    min_rating = _most(min_rating, request.limits.min_rating)
    # Query exclusions are checked like profile allergens, so blocked dishes say why.
    search_profile = profile.model_copy(
        update={"allergens": sorted({*profile.allergens, *query_diet.exclude})}
    )

    # Every city's dishes are needed only for a query (to build the vocabulary, or to find a
    # named restaurant's) or a cuisine (for the fallback).
    city_ids = {r.id for r in restaurants if r.city == caller.city}
    all_dishes = await _catalog_dishes(ctx.session)
    if not (words or cuisine_words or request.named):
        all_dishes = tuple(d for d in all_dishes if d.restaurant_id in city_ids)
    dishes: dict[str, list[DishRow]] = {}
    for dish in all_dishes:
        dishes.setdefault(dish.restaurant_id, []).append(dish)

    messages = untracked_message(profile)
    messages.extend(_request_messages(request))
    if elsewhere:
        messages.append(
            Message(
                code="city_not_searched",
                severity="requires_buyer_review",
                content=f"This searched {caller.city}, where the user's address is, not "
                f"{' or '.join(elsewhere)}. To order there they must add an address in it.",
            )
        )
    if not cuisine_words and min_rating is None and filters == _DishFilters():
        if request.open_ended:
            messages.append(OPEN_ENDED)
        elif ctx.via == "agent" and not (query or "").strip():
            messages.append(NO_WORDS)
    # Full sentences are common ("order 10 paneer biryanis for the office"). Words that
    # match nothing in the catalogue are skipped for the food match, and numbers never
    # count as food. With no known word left, the query counts as none; otherwise every
    # word still counts for a name match, so "Pizza Palace 7" never becomes "7".
    known, unknown = _known_words(words, _vocabulary(restaurants, all_dishes))
    # Nothing in the query matched at all: still list the city, but say plainly that these
    # are not what was asked for (it may be a restaurant we do not have).
    nothing_matched = bool(words) and not known
    if nothing_matched:
        messages.append(
            Message(
                code="ignored_words",
                severity="requires_buyer_review",
                content=f"Nothing on the menu matches '{' '.join(words)}'. "
                "These are other options nearby, not a match for what was asked.",
            )
        )
        if request.refers_back:
            messages.append(OPEN_ENDED)
    elif unknown:
        messages.append(
            Message(
                code="ignored_words",
                severity="info",
                content=f"Ignored words that match nothing on the menu: {', '.join(unknown)}.",
            )
        )
    food_words = [w for w in known if not w.isdigit()]
    dishes_not_sold = [w for w in unknown if {w, _stem(w)} & NOT_ON_THE_MENU]
    if known and dishes_not_sold:
        messages.append(
            Message(
                code="dish_not_sold",
                severity="requires_buyer_review",
                content=f"There is no {' or '.join(dishes_not_sold)} on any menu here. What is "
                "listed only shares a word with it: say so, and ask before adding one instead.",
            )
        )
    # Only what some dish is called: "no such luck, a dosa" names one dish, not two.
    dish_names = {d.name for d in all_dishes}
    groups = [
        g
        for g in ([w for w in g if w in food_words] for g in request.groups)
        if g and any(_all_match(g, name) for name in dish_names)
    ]
    name_words = words if known else []
    may_fall_back = bool(name_words or cuisine_words)

    def in_pool(r: Restaurant) -> bool:
        return (
            (include_closed or r.is_open)
            and _all_match(cuisine_words, r.cuisine)
            and (min_rating is None or r.rating >= min_rating)
        )

    city_restaurants = [r for r in restaurants if r.city == caller.city]
    scope: Literal["city", "other_cities"] = "city"
    city_pool = [r for r in city_restaurants if in_pool(r)]
    if request.named is not None:
        # Only this restaurant: another one is never offered in its place.
        named = request.named
        candidates, about = _named_candidate(named, dishes, food_words, groups, include_closed)
        messages.extend(about)
        scope = "city" if named.city == caller.city else "other_cities"
        name_words, may_fall_back = [], False
    else:
        candidates = _candidates(city_pool, dishes, food_words, name_words)
        if not candidates and "healthy" in food_words and len(food_words) > 1:
            # A cuisine here, but "a healthy dosa" is only a hope: no menu says which are.
            food_words = [w for w in food_words if w != "healthy"]
            groups = [g for g in ([w for w in g if w != "healthy"] for g in groups) if g]
            messages.append(_cannot_tell(["healthy"]))
            candidates = _candidates(city_pool, dishes, food_words, name_words)
        if not candidates and len(groups) > 1:
            found = [_several(r, dishes.get(r.id, []), groups) for r in city_pool]
            candidates = [c for c in found if c.named]
        elif not candidates and groups and groups[0] != food_words:
            found = [
                _Candidate(r, _food_match(r, dishes.get(r.id, []), groups[0])) for r in city_pool
            ]
            candidates = [c for c in found if c.matching]
    if not candidates and may_fall_back:
        all_pool = [r for r in restaurants if in_pool(r)]
        candidates = _candidates(all_pool, dishes, food_words, name_words)
        if candidates:
            scope = "other_cities"

    hits: list[RestaurantHit] = []
    dishes_covered: dict[str, int] = {}
    compatible_seen = False
    all_views: list[DishView] = []
    for candidate in candidates:
        r = candidate.restaurant
        km, travel = _distance(caller, r)
        views = [to_dish_view(d, search_profile, travel) for d in candidate.matching]
        all_views.extend(views)
        compatible = [v for v in views if v.compatible]
        compatible_seen = compatible_seen or bool(compatible)
        eligible = [v for v in compatible if filters.passes(v)]
        if not eligible:
            continue
        shown = _ranked(eligible, request)
        if candidate.named:
            # The best of each dish named first, so that none of them is cut off.
            wanted = [{d.id for d in found} for found in candidate.named]
            best = [next((v for v in shown if v.id in ids), None) for ids in wanted]
            first = list({v.id: v for v in best if v is not None}.values())
            dishes_covered[r.id] = len(first)
            shown = [*first, *(v for v in shown if v not in first)]
        hits.append(
            RestaurantHit(
                id=r.id,
                name=r.name,
                city=r.city,
                cuisine=r.cuisine,
                rating=r.rating,
                price_band=r.price_band,
                is_open=r.is_open,
                distance_km=km,
                travel_minutes=travel,
                eta_minutes=min(v.eta_minutes for v in eligible),
                matching_dishes=shown[: max(MAX_MATCHING_DISHES, len(candidate.named))],
            )
        )
    hits.sort(
        key=lambda h: (
            not h.is_open,
            -dishes_covered.get(h.id, 0),
            request.a_meal and h.cuisine == DESSERTS,
            h.matching_dishes[0].price if request.cheapest else 0,
            h.matching_dishes[0].eta_minutes if request.fastest else 0,
            -h.rating,
            h.eta_minutes,
            h.id,
        )
    )

    if dishes_covered:
        messages.append(_several_message(groups, max(dishes_covered.values())))

    similar: list[LocatedDishView] = []
    if scope == "other_cities" and request.named is not None:
        named_km, named_travel = _distance(caller, request.named)
        messages.extend(
            _far_message(
                request.named, named_km, named_travel, other_cities=sends_to_other_cities(ctx)
            )
        )
    elif scope == "other_cities":
        similar = _similar_in_city(
            city_restaurants, dishes, food_words, caller, search_profile, filters, include_closed
        )
        messages.append(
            Message(
                code="no_match_in_city",
                severity="requires_buyer_review",
                content=f"Nothing in {caller.city} matched. "
                + (
                    f"These restaurants are in other cities. {_other_cities_note(ctx)}"
                    if hits
                    else "Matches exist only in other cities."
                )
                + ("" if similar else NOTHING_SIMILAR),
            )
        )
    if candidates and not compatible_seen:
        messages.append(_blocked_message(all_views, search_profile))
    elif candidates and not hits:
        messages.append(_filters_message(filters, all_views))

    restaurant_filters = [
        *([f"cuisine={cuisine}"] if cuisine_words else []),
        *([f"min_rating={min_rating:g}"] if min_rating is not None else []),
    ]
    if not candidates and request.named is None and restaurant_filters:
        cuisines = sorted({r.cuisine for r in restaurants})
        messages.append(
            Message(
                code="no_restaurant_with_filters",
                severity="requires_buyer_review",
                content=f"No open restaurant passes {', '.join(restaurant_filters)}"
                + (f" and has '{' '.join(food_words)}'" if food_words else "")
                + ". Search again without "
                + ("it" if len(restaurant_filters) == 1 else "one of them")
                + f", and say so. The cuisines are {', '.join(cuisines)}.",
            )
        )
        name_words = []
    elif not candidates and name_words and _only_food(words, restaurants, all_dishes):
        messages.append(
            Message(
                code="no_dish_match",
                severity="requires_buyer_review",
                content=f"No dish here is called '{' '.join(words)}'. Say so, or search again for "
                "each dish by its own name.",
            )
        )
        name_words = []

    did_you_mean = None
    if nothing_matched:
        did_you_mean = _suggestions(city_restaurants, words)
    elif not candidates and name_words:
        did_you_mean = _suggestions(city_restaurants, name_words)
    if did_you_mean and not hits and ctx.via == "agent" and _like_a_name(words, restaurants):
        messages.extend(_no_such_restaurant(" ".join(words), did_you_mean))
    return SearchResult(
        restaurants=hits[:limit],
        total_matches=len(hits),
        scope=scope,
        applied=AppliedProfile(
            city=caller.city, diet=profile.diet, allergens=list(profile.allergens)
        ),
        similar_in_city=similar,
        did_you_mean=did_you_mean,
        messages=messages,
    )


def _similar_in_city(
    city_restaurants: Sequence[Restaurant],
    dishes: dict[str, list[DishRow]],
    words: list[str],
    caller: _Caller,
    profile: Profile,
    filters: _DishFilters,
    include_closed: bool,
) -> list[LocatedDishView]:
    """Up to three dishes in the caller's city that match any query word and fit them,
    each with its restaurant's name."""
    if not words:
        return []
    views: list[LocatedDishView] = []
    for r in city_restaurants:
        if not (include_closed or r.is_open):
            continue
        travel = _distance(caller, r)[1]
        for dish in dishes.get(r.id, []):
            if any(word_matches(w, dish.name) for w in words):
                view = to_dish_view(dish, profile, travel)
                if view.compatible and filters.passes(view):
                    views.append(located(view, r.name))
    return _by_rating(views)[:MAX_SIMILAR]


# --- menus -------------------------------------------------------------------------------------


async def get_menu(
    ctx: Ctx,
    *,
    restaurant_id: str,
    query: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    only_compatible: bool = False,
) -> MenuResult:
    """A restaurant's dishes, compatible first, each with its profile check.

    Works for any restaurant in any city; a far one carries a warning.
    """
    _check_non_negative("max_price", max_price)
    _check_spice(min_spice_level, max_spice_level)

    restaurant = await ctx.session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise DomainError(
            "not_found",
            f"No restaurant with id {restaurant_id!r}.",
            details={"restaurant_id": restaurant_id},
        )
    caller = await _caller(ctx)
    km, travel = _distance(caller, restaurant)
    request = read_request(query, [restaurant])
    filters = _DishFilters(veg_only, max_price, min_spice_level, max_spice_level).narrowed(request)
    profile = caller.profile.model_copy(
        update={"allergens": sorted({*caller.profile.allergens, *request.diet.exclude})}
    )
    messages = restaurant_messages(restaurant, km, travel, other_cities=sends_to_other_cities(ctx))
    messages.extend(untracked_message(caller.profile))
    messages.extend(_withheld_message(restaurant))
    messages.extend(_request_messages(request))

    everywhere = await _catalog_dishes(ctx.session)
    menu = [d for d in everywhere if d.restaurant_id == restaurant.id]
    # Words no menu has ("options") say nothing about this one, unless there are no others.
    known, unknown = _known_words(request.words, _vocabulary([restaurant], everywhere))
    words = [w for w in known if not w.isdigit()] or unknown
    groups = [g for g in ([w for w in g if w in words] for g in request.groups) if g]
    found = _on_menu(restaurant, menu, words) if words else menu
    if not found and len(groups) > 1:
        found = _several(restaurant, menu, groups).matching
    views = [
        view
        for view in (to_dish_view(d, profile, travel) for d in found)
        if filters.passes(view) and (view.compatible or not only_compatible)
    ]
    if words and not found:
        messages.append(_nothing_here(restaurant, words))
    views.sort(
        key=lambda d: (not d.compatible, d.price if request.cheapest else 0, -d.rating, d.id)
    )

    return MenuResult(
        restaurant=RestaurantInfo(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            rating=restaurant.rating,
            price_band=restaurant.price_band,
            is_open=restaurant.is_open,
            open_hours=restaurant.open_hours,
            distance_km=km,
            travel_minutes=travel,
        ),
        about=about_restaurant(restaurant),
        dishes=views,
        messages=messages,
    )
