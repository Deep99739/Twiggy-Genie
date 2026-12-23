"""Dish suggestions for right now: the meal slot in India and the weather in the user's city.

Every dish comes from `search_restaurants`, so it already fits the user's diet and
allergens and every search filter. A rule counts only when its search finds something in
the user's own city (no city has every cuisine: Hyderabad has no Street Food restaurant,
Pune no Biryani); otherwise the next matching rule takes its place. Weather rules come
first, then the meal slot's rule, then two that always match. Without weather (lookup
off, slow or failing) the time of day alone decides. Nothing here commits.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel

from twiggy.core.catalog import RestaurantHit, located, search_restaurants
from twiggy.core.geo import normalize_city
from twiggy.core.types import City, Ctx, LocatedDishView, Message
from twiggy.core.users import get_profile, resolve_address
from twiggy.core.weather import Fetch, Weather, default_fetch, get_weather

MealSlot = Literal["breakfast", "lunch", "snack", "dinner", "late_night"]

IST = timezone(timedelta(hours=5, minutes=30))
MAX_SUGGESTIONS = 3
MAX_DISHES = 3
SEARCH_LIMIT = 20

# (start minute of the day in India, slot), latest first; before 06:00 is late night.
_SLOT_STARTS: tuple[tuple[int, MealSlot], ...] = (
    (23 * 60, "late_night"),
    (18 * 60 + 30, "dinner"),
    (15 * 60 + 30, "snack"),
    (11 * 60, "lunch"),
    (6 * 60, "breakfast"),
)


def meal_slot(now: datetime) -> MealSlot:
    """The meal slot at `now` in India time. A naive `now` is read as UTC."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    local = now.astimezone(IST)
    minute = local.hour * 60 + local.minute
    for start, slot in _SLOT_STARTS:
        if minute >= start:
            return slot
    return "late_night"


@dataclass(frozen=True)
class SuggestionRule:
    """When a rule applies, what it is called, and the searches that fill it.

    `slots` / `weather` None means any. Each search is `search_restaurants` keyword
    arguments; with several (one cuisine or another), their results are pooled.
    """

    headline: str
    reason: str  # may name {city}
    searches: tuple[dict[str, Any], ...]
    slots: frozenset[MealSlot] | None = None
    weather: frozenset[Weather] | None = None

    def applies(self, slot: MealSlot, weather: Weather | None) -> bool:
        return (self.slots is None or slot in self.slots) and (
            self.weather is None or weather in self.weather
        )


SUGGESTION_RULES: tuple[SuggestionRule, ...] = (
    SuggestionRule(
        headline="Rainy-day comfort",
        reason="It's raining in {city}: hot, spicy street food.",
        searches=({"cuisine": "Street Food", "min_spice_level": 3},),
        weather=frozenset({"rainy"}),
    ),
    SuggestionRule(
        headline="Something cool",
        reason="It's hot in {city}: desserts and light, healthy food.",
        searches=({"cuisine": "Desserts"}, {"cuisine": "Healthy"}),
        slots=frozenset({"lunch", "snack"}),
        weather=frozenset({"hot"}),
    ),
    SuggestionRule(
        headline="Warm and filling",
        reason="A cold evening in {city}: biryani and rich North Indian.",
        searches=({"cuisine": "Biryani"}, {"cuisine": "North Indian"}),
        slots=frozenset({"dinner"}),
        weather=frozenset({"cold"}),
    ),
    SuggestionRule(
        headline="Breakfast picks",
        reason="South Indian breakfast, with you within 35 minutes.",
        searches=({"cuisine": "South Indian", "max_eta_minutes": 35},),
        slots=frozenset({"breakfast"}),
    ),
    SuggestionRule(
        headline="Quick lunch",
        reason="Lunch that reaches you within 30 minutes.",
        searches=({"max_eta_minutes": 30},),
        slots=frozenset({"lunch"}),
    ),
    SuggestionRule(
        headline="Evening snacks",
        reason="Street food under ₹200 for the evening.",
        searches=({"cuisine": "Street Food", "max_price": 200},),
        slots=frozenset({"snack"}),
    ),
    SuggestionRule(
        headline="Dinner favourites",
        reason="Dinner from restaurants rated 4.3 and up.",
        searches=({"min_rating": 4.3},),
        slots=frozenset({"dinner"}),
    ),
    SuggestionRule(
        headline="Open late and fast",
        reason="Open now and with you within 30 minutes.",
        searches=({"max_eta_minutes": 30},),
        slots=frozenset({"late_night"}),
    ),
    # Always apply, so a city that lacks the slot's cuisine still gets suggestions.
    SuggestionRule(
        headline="Top rated near you",
        reason="From the best-rated restaurants in {city}.",
        searches=({"min_rating": 4.5},),
    ),
    SuggestionRule(
        headline="Popular near you",
        reason="Favourites from restaurants open in {city} now.",
        searches=({},),
    ),
)


class SuggestContext(BaseModel):
    meal_slot: MealSlot
    weather: Weather | None


class Suggestion(BaseModel):
    headline: str
    reason: str
    dishes: list[LocatedDishView]


class SuggestResult(BaseModel):
    context: SuggestContext
    suggestions: list[Suggestion]
    messages: list[Message]


WEATHER_UNAVAILABLE = Message(
    code="weather_unavailable",
    severity="info",
    content="The weather is not available right now; suggestions go by the time of day.",
)
IDEAS_ONLY = Message(
    code="ideas_only",
    severity="info",
    content="These are ideas, not something the user asked for. Offer one, by name and price, as a "
    "yes or no question. If they already told you to choose or to go ahead, do not ask which: add "
    "the best fit for what they said, call preview_order and show them that.",
)
# Search messages worth passing on: the ones about the user's own safety.
_PASSED_ON = frozenset({"allergen_untracked"})


async def _user_city(ctx: Ctx) -> City | None:
    profile = await get_profile(ctx)
    if profile.city is not None:
        return profile.city
    return normalize_city((await resolve_address(ctx, None)).city)


def _pick(hits: Sequence[RestaurantHit], taken: set[str]) -> list[LocatedDishView]:
    """Up to MAX_DISHES dishes not yet suggested: each restaurant's best first, in turn,
    each with its restaurant's name."""
    ranked = sorted(hits, key=lambda h: (-h.rating, h.eta_minutes, h.id))
    picked: list[LocatedDishView] = []
    depth = 0
    while len(picked) < MAX_DISHES and any(len(h.matching_dishes) > depth for h in ranked):
        for hit in ranked:
            if len(picked) == MAX_DISHES:
                break
            if len(hit.matching_dishes) > depth:
                dish = hit.matching_dishes[depth]
                if dish.id not in taken:
                    picked.append(located(dish, hit.name))
                    taken.add(dish.id)
        depth += 1
    return picked


async def suggest(ctx: Ctx, *, fetch: Fetch = default_fetch) -> SuggestResult:
    """Up to three suggestions for now, each with up to three dishes that fit the user."""
    now = ctx.now()
    slot = meal_slot(now)
    # The weather lookup needs the user's city, so the profile (and, without a saved city,
    # the default address) is read first. The lookup then runs before any other DB read,
    # and it is bounded at 0.8 s, so a slow weather service holds the session briefly at most.
    city = await _user_city(ctx)
    weather = await get_weather(city, now, fetch=fetch) if city is not None else None

    messages: list[Message] = []
    if weather is None:
        messages.append(WEATHER_UNAVAILABLE)
    suggestions: list[Suggestion] = []
    taken: set[str] = set()
    for rule in SUGGESTION_RULES:
        if len(suggestions) == MAX_SUGGESTIONS:
            break
        if not rule.applies(slot, weather):
            continue
        hits: list[RestaurantHit] = []
        for search in rule.searches:
            found = await search_restaurants(ctx, limit=SEARCH_LIMIT, **search)
            for message in found.messages:
                if message.code in _PASSED_ON and message not in messages:
                    messages.append(message)
            if found.scope == "city":
                hits.extend(found.restaurants)
        dishes = _pick(hits, taken)
        if dishes:
            suggestions.append(
                Suggestion(
                    headline=rule.headline,
                    reason=rule.reason.format(city=city or "your city"),
                    dishes=dishes,
                )
            )
    return SuggestResult(
        context=SuggestContext(meal_slot=slot, weather=weather),
        suggestions=suggestions,
        messages=[*messages, IDEAS_ONLY] if ctx.via == "agent" and suggestions else messages,
    )
