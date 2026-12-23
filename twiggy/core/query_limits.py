"""Price, time, spice and rating limits written inside a search query.

An assistant often passes on the user's whole sentence: "a dessert under 150", "something
spicy that arrives in 30 minutes". Read as food words, those limits were ignored and the
answer listed dishes above them. `read_limits` takes them out of the sentence and returns
them as the filters they are; what is left goes on to the diet parser and the food match.

Like the diet words, a limit here only ever narrows a search. An amount is a limit only
with a word that makes it one ("under", "max", "₹", "tak"), so the numbers in "Dosa Junction
7" and "order 10 biryanis" stay as they are. A floor ("at least 3,000 rupees") is not a limit
on a dish: it is read for whoever adds up the order (`min_total`), and searches ignore it.

Spice is read later, from the words the diet parser leaves (`read_spice`): "egg and nut
less spicy" is a list of allergens first.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from twiggy.core.query_diet import names_allergen

SPICY, VERY_SPICY, MEDIUM, MILD = 3, 4, 3, 2

_AMOUNT = r"(?:₹|rs\.?|inr|rupees?)?\s*(\d[\d,]*(?:\.\d+)?k?)"
_MONEY = r"(?:₹|/-|rs\b\.?|inr\b|rupees?\b|rupay\w*\b|bucks\b)"
# "under 30 minutes", "around 12 people": the whole number, and not an amount of money.
_NOT_MONEY = (
    r"(?!\d)(?!\s*-?\s*(?:min|hour|hr|km|star|people|person|pax|friends|dish|item|plate|order))"
)
MIN_PRICE_LIMIT = 20  # "about 2 dosas" is a count
LIST_JOINER = re.compile(r"[,&/+.]|\b(?:and|or|nor|please|thanks)\b", re.IGNORECASE)
_CEILING = (
    r"(?:(?:no|not|nothing|anything)\s+(?:more\s+than|over|above|beyond|costlier\s+than)"
    r"|(?:less|lower|cheaper|fewer)\s+than|under|below|within|up\s?to|at\s+most|max(?:imum)?(?:\s+of)?"
    r"|(?:(?:my|a|the)\s+)?(?:budget|limit)(?:\s+(?:of|is|:))?|around|about|roughly)"
)
_FLOOR = re.compile(
    rf"\b(?:at\s*least|kam\s+se\s+kam|minimum(?:\s+of)?|min|more\s+than|over|above)\s*{_AMOUNT}\s*{_MONEY}?",
    re.I,
)
_CURRENCY = re.compile(rf"\b(?:rs|inr|rupees?)\b|{_MONEY}", re.I)
_NOT_LESS = re.compile(
    rf"\b(?:no|not)\s+(?:less|lower|cheaper)\s+than\s*{_AMOUNT}\s*{_MONEY}?", re.I
)
_CEILING_WORDS = re.compile(rf"\b{_CEILING}\s*{_AMOUNT}\s*{_MONEY}?{_NOT_MONEY}", re.I)
_BETWEEN = re.compile(rf"\bbetween\s*{_AMOUNT}\s*(?:and|to|-)\s*{_AMOUNT}\s*{_MONEY}?", re.I)
_AFTER = re.compile(
    rf"{_AMOUNT}\s*{_MONEY}?\s*(?:or\s+(?:less|under|below|cheaper)|max(?:imum)?\b|tops\b|budget\b"
    r"|(?:ke|se)\s+(?:andar|under|kam|neeche|niche)\b|tak\b)",
    re.I,
)
_PRICED = re.compile(rf"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*)|\b(\d[\d,]*)\s*{_MONEY}", re.I)

_MINUTES = r"(\d+(?:\.\d+)?)\s*-?\s*(min(?:ute)?s?|hours?|hrs?|ghant[ae])\b"
_TIME_LEAD = (
    r"(?:(?:that\s+|which\s+)?(?:arriv\w*|deliver\w*|reach\w*|here|come\w*)\s+)?"
    r"(?:(?:no|not)\s+(?:more|longer)\s+than\s+|(?:less|under|faster)\s+than\s+|within\s+|under\s+"
    r"|below\s+|in\s+|by\s+|max(?:imum)?\s+|at\s+most\s+)?(?:the\s+next\s+)?"
)
_TIME = re.compile(
    rf"\b{_TIME_LEAD}{_MINUTES}(?:\s+(?:or\s+less|max|ke\s+andar|se\s+kam|mein|me))?", re.I
)
_BARE_TIME = re.compile(
    r"\b(?:arriv\w*|deliver\w*|reach\w*)\s+(?:in|within|under)\s+(\d{1,3})\b", re.I
)
_RATING = re.compile(
    r"\b(?:rated|rating)\s*(?:of|above|over|at\s+least|is)?\s*([1-5](?:\.\d)?)\b\+?"
    r"|\b([1-5](?:\.\d)?)\s*\+?\s*-?\s*stars?\b(?:\s+(?:and|or)\s+(?:above|up|more))?",
    re.I,
)
_NOT_SPICY = re.compile(
    r"\b(?:(?:not|nothing|non|no|isn'?t|without|don'?t\s+want\s+(?:it|anything))"
    r"[\s-]+(?:too\s+|so\s+|very\s+|that\s+|much\s+|overly\s+)?(?:spicy|spice|spices|hot)"
    r"|(?:low|less)\s+(?:on\s+)?spice)\b(\s*(?:[,&/+]|\b(?:and|or|nor)\b))?",
    re.I,
)

_UNITS = {
    w: n
    for n, w in enumerate(
        ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine"), 1
    )
} | {"a": 1}
_TENS = {
    w: n * 10
    for n, w in enumerate(
        ("ten", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"), 1
    )
}
_WORD_AMOUNT = re.compile(
    rf"\b({'|'.join(_UNITS)})\s+(hundred|thousand)(?:\s+(?:and\s+)?({'|'.join(_TENS)}))?\b", re.I
)
_WORD_TENS = re.compile(rf"\b({'|'.join(_TENS)})(?=\s+(?:min|rupees?|rs\b|bucks))", re.I)
_HALF_HOUR = re.compile(r"\bhalf\s+(?:an?\s+)?hour\b|\baadh[ae]\s+ghant[ae]\b", re.I)
_AN_HOUR = re.compile(r"\b(?:an|one|ek)\s+(?:hour|ghant[ae])\b", re.I)


@dataclass(frozen=True)
class QueryLimits:
    max_price: int | None = None
    max_eta: int | None = None
    min_rating: float | None = None
    min_total: int | None = None  # "at least 3,000 rupees of food": for an order, not a dish
    rest: str = ""  # the sentence without its limits

    def describe(self) -> list[str]:
        parts: list[str] = []
        if self.max_price is not None:
            parts.append(f"dishes up to ₹{self.max_price:,}")
        if self.max_eta is not None:
            parts.append(f"delivery within {self.max_eta} minutes")
        if self.min_rating is not None:
            parts.append(f"rated {self.min_rating:g} or higher")
        return parts


def _digits(text: str) -> str:
    """Amounts and times written in words, as digits: "three hundred", "half an hour"."""

    def amount(m: re.Match[str]) -> str:
        scale = 100 if m[2].lower() == "hundred" else 1000
        return str(_UNITS[m[1].lower()] * scale + (_TENS[m[3].lower()] if m[3] else 0))

    text = _HALF_HOUR.sub("30 minutes", text)
    text = _AN_HOUR.sub("60 minutes", text)
    text = _WORD_AMOUNT.sub(amount, text)
    return _WORD_TENS.sub(lambda m: str(_TENS[m[1].lower()]), text)


def _rupees(written: str) -> int:
    number = written.lower().replace(",", "")
    thousands = number.endswith("k")
    value = float(number.removesuffix("k"))
    return int(value * 1000 if thousands else value)


def _minutes(number: str, unit: str) -> int:
    return round(float(number) * (1 if unit.lower().startswith("min") else 60))


def _after_not_spicy(m: re.Match[str], text: str) -> str:
    """What stands in for a "not spicy": its negation, if a list goes on after it.

    "no spice or peanuts" and "without spice, nuts and egg" still exclude nuts and egg. In
    "not too spicy, egg curry" the comma starts the dish, so nothing is negated.
    """
    joiner = (m[1] or "").strip().lower()
    if not joiner:
        return " "
    # "no spice, egg curry" may be a list of things to leave out, so it is read as one; in
    # "not too spicy, egg curry" the comma starts the dish.
    dish_may_follow = not re.search(r"spices?$", m[0][: m.start(1) - m.start()].rstrip(), re.I)
    listed = LIST_JOINER.split(text[m.end() :])
    if joiner in ("or", "nor", "/") or any(
        names_allergen(item, whole=dish_may_follow) for item in listed
    ):
        return " no "
    return f" {joiner} "


def read_limits(query: str | None) -> QueryLimits:
    """The limits a query states, and the query without them. Two limits of one kind: the
    lower one counts (the higher, for a rating)."""
    text = _digits(query or "")
    prices: list[int] = []
    etas: list[int] = []
    ratings: list[float] = []
    floors: list[int] = []

    def floor(m: re.Match[str]) -> str:
        if _CURRENCY.search(m[0]):  # not "at least 4 dosas"
            floors.append(_rupees(m[1]))
        return " "

    def price(m: re.Match[str]) -> str:
        amount = _rupees(next(g for g in reversed(m.groups()) if g))
        if amount < MIN_PRICE_LIMIT and re.match(r"\s*(?:about|around|roughly)", m[0], re.I):
            return m[0]
        prices.append(amount)
        return " "

    def time(m: re.Match[str]) -> str:
        etas.append(_minutes(m[1], m[2]))
        return " "

    def bare_time(m: re.Match[str]) -> str:
        etas.append(int(m[1]))
        return " "

    def rating(m: re.Match[str]) -> str:
        ratings.append(float(m[1] or m[2]))
        return " "

    text = _TIME.sub(time, text)
    text = _BARE_TIME.sub(bare_time, text)
    text = _RATING.sub(rating, text)
    text = _NOT_LESS.sub(" ", _BETWEEN.sub(price, text))
    text = _CEILING_WORDS.sub(price, text)
    text = _AFTER.sub(price, text)
    text = _FLOOR.sub(floor, text)
    text = _PRICED.sub(price, text)
    if _NOT_SPICY.search(text):
        # First in the sentence, where no negated list can swallow it.
        text = "mild " + _NOT_SPICY.sub(lambda m: _after_not_spicy(m, text), text)
    return QueryLimits(
        max_price=min(prices, default=None),
        max_eta=min(etas, default=None),
        min_rating=max(ratings, default=None),
        min_total=max(floors, default=None),
        rest=" ".join(text.split()),
    )


@dataclass(frozen=True)
class Spice:
    minimum: int | None = None
    maximum: int | None = None
    words: tuple[str, ...] = ()  # the words that were not about spice

    def describe(self) -> list[str]:
        if self.maximum is not None:
            return ["mild dishes" if self.maximum == MILD else "medium spice at most"]
        if self.minimum is not None:
            return ["very spicy dishes" if self.minimum == VERY_SPICY else "spicy dishes"]
        return []


_LEVELS: dict[str, tuple[int | None, int | None]] = {
    "less": (None, MILD),
    "medium": (None, MEDIUM),
    "very": (VERY_SPICY, None),
    "extra": (VERY_SPICY, None),
    "super": (VERY_SPICY, None),
    "really": (VERY_SPICY, None),
}


def read_spice(words: Sequence[str]) -> Spice:
    """The spice level asked for in `words` ("spicy", "less spicy", "mild"), and the rest."""
    low: int | None = None
    high: int | None = None
    rest: list[str] = []
    for word in words:
        if word in ("mild", "mildly", "bland"):
            high = MILD
        elif word in ("spicy", "spiciest", "fiery"):
            level = _LEVELS.get(rest[-1]) if rest else None
            if level is not None:
                rest.pop()
                low, high = level
            else:
                low = VERY_SPICY if word == "spiciest" else SPICY
        else:
            rest.append(word)
    return Spice(minimum=None if high is not None else low, maximum=high, words=tuple(rest))


# Words of a request that are not food. Dropped before the food match, so "delivered in"
# never matches "Indian". No dish, cuisine or restaurant word may be listed here (tested).
REQUEST_WORDS = frozenset(
    {
        *("am", "is", "are", "be", "been", "it", "its", "this", "that", "these", "those", "which"),
        *("in", "on", "at", "to", "by", "as", "so", "if", "then", "than", "too", "very", "or"),
        *("my", "we", "us", "our", "you", "your", "they", "them", "their", "he", "she", "ll", "m"),
        *("s", "t", "d", "ve", "re", "im", "ill", "id", "whats", "what", "who", "how", "when"),
        *("can", "could", "would", "will", "should", "shall", "may", "might", "must", "do", "does"),
        *("have", "has", "had", "having", "need", "needs", "like", "love", "wanna", "gonna"),
        *("give", "bring", "send", "make", "find", "show", "take", "pick", "choose", "add", "buy"),
        *("eat", "eating", "try", "go", "going", "let", "lets", "help", "looking", "feel"),
        *("feeling", "craving", "crave", "hungry", "here", "there", "now", "today", "tonight"),
        *("tomorrow", "lunch", "dinner", "breakfast", "brunch", "supper", "evening", "morning"),
        *("afternoon", "night", "arrive", "arrives", "arriving", "deliver", "delivers"),
        *("delivered", "delivery", "reach", "reaches", "come", "comes", "ready", "soon", "asap"),
        *("quick", "quickly", "fast", "faster", "jaldi", "nice", "good", "great", "tasty", "yummy"),
        *("same", "again", "pure", "kid", "kids", "child", "children", "guests", "wife"),
        *("husband", "mom", "dad", "careful", "trying", "keep", "got", "most", "day", "us"),
        *("starter", "starters", "main", "mains", "course", "side", "sides", "snack", "snacks"),
        *("delicious", "nearby", "around", "open", "one", "two", "three", "four", "five", "six"),
        *("seven", "eight", "nine", "ten", "dozen", "couple", "few", "more", "people", "person"),
        *("friends", "family", "team", "party", "office", "work", "home"),
        *("rated", "rating", "top", "recommend", "recommended", "recommends", "whatever"),
        *("anything", "everything", "surprise", "portions", "portion", "servings", "serving"),
        *("plate", "plates", "minutes", "minute", "mins", "min", "hour", "hours", "rupees", "rs"),
        *("price", "priced", "cost", "costs", "costing", "budget", "limit", "cheap", "cheaper"),
        *("cheapest", "affordable", "lowest", "sasta", "saste", "sasti", "just", "only", "also"),
        *("about", "thanks", "thank", "hi", "hey", "hello", "ok", "okay", "yes", "but", "all"),
        *("each", "per", "total", "kind", "type", "sort", "bit", "really", "not", "no"),
    }
)
# Words that point at an earlier order or message.
REFERS_BACK = frozenset({"same", "again", "that", "those", "usual", "previous", "last", "earlier"})
CHEAPEST_WORDS = frozenset(
    {"cheap", "cheaper", "cheapest", "affordable", "lowest", "sasta", "saste", "sasti"}
)
# What someone hopes the food is like. The menu data cannot say, so the caller is told.
DESCRIPTIVE_WORDS = frozenset(
    {
        "light",
        "heavy",
        "fresh",
        "filling",
        "comforting",
        "comfort",
        "simple",
        "small",
        "big",
        "warm",
        "healthy",
        "nutritious",
        "protein",
        "homemade",
        "authentic",
    }
)
MEAL_WORDS = frozenset({"lunch", "dinner", "breakfast", "brunch", "supper", "meal", "meals"})
# The user has handed over the choice, so there is nothing left to ask.
CHOOSE_FOR_ME = frozenset(
    {"surprise", "anything", "whatever", "choose", "pick", "recommend", "recommended", "everything"}
)
