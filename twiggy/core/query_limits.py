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
_NOT = r"(?:no|not|nothing|anything|never|cannot|without|dont|cant|wont|shouldnt|[a-z]+n['\u2019]t)"
_CEILING = (
    # "should not be more than", "don't spend more than", "not a rupee over"
    rf"(?:{_NOT}\s+(?:[a-z]+\s+){{0,4}}?"
    r"(?:more\s+than|over|above|beyond|costlier\s+than|exceed(?:s|ing)?|cross(?:es|ing)?)"
    r"|(?:i|we)\s+(?:only\s+have|have\s+(?:only|just|got)|can\s+(?:only\s+)?spend)"
    r"|spend(?:ing)?(?:\s+(?:only|just))?"
    r"|(?:less|lower|cheaper|fewer)\s+than|under|below|within|up\s?to|at\s+most|max(?:imum)?(?:\s+of)?"
    r"|(?:(?:my|a|the|our)\s+)?(?:budget|limit)(?:\s*[:=]|\s+(?:of|is|only|just|around|about|under"
    r"|strictly)){0,4}|around|about|roughly"
    r"|approx(?:\.|imately)?|close\s+to|nearly|cap(?:ped)?(?:\s+(?:at|of))?(?:\s*[:=])?"
    r"|(?:max(?:imum)?|top|highest)\s+(?:price|cost|total|spend|budget|amount)(?:\s*[:=]|\s+(?:of|is))?"
    r"|(?:price|cost|total)\s*(?:[:=]|\s+(?:of|is)\b|(?=\s*\d)))"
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
    rf"{_AMOUNT}\s*{_MONEY}?\s*(?:(?:or|and)\s+(?:less|under|below|cheaper)|at\s+(?:the\s+)?most\b|(?:in\s+)?total\b|in\s+all\b|all\s+in\b"
    r"|altogether\b|cap\b|limit\b|ceiling\b|notes?\b|max(?:imum)?\b|tops\b|budget\b"
    r"|(?:ke|se)\s+(?:andar|under|kam|neeche|niche)\b|tak\b"
    r"|each\b|apiece\b|per\s+(?:head|person|plate|dish|piece|item)\b)",
    re.I,
)
_PRICED = re.compile(rf"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*)|\b(\d[\d,]*)\s*{_MONEY}", re.I)

# "200-250": the higher one is the limit. Not "30-40 minutes" (read first) or "2-3 dosas".
_RANGE = re.compile(
    rf"\b(\d{{2,5}})\s*(?:-|\u2013|to)\s*(\d{{2,5}})\b\s*{_MONEY}?{_NOT_MONEY}", re.I
)
MIN_RANGE = 50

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
    r"\b(?:arriv\w*|deliver\w*|reach\w*)\s+(?:in|within|under)\s+(\d{1,3})\b"
    r"|\b(?:with)?in\s+(\d{2})\b(?=\s*(?:$|[,.;!?]|\b(?:and|please|pls)\b))",
    re.I,
)
# "Let people add dishes for ten minutes", "close it in 15 min": how long friends have to join a
# group order, which says nothing of when the food comes.
_JOINERS = r"(?:them|everyone|every\s?body|people|friends|guests|folks|us|sab(?:ko)?|they)"
_OPEN_FOR = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        rf"\bfor\s+(?:the\s+next\s+|about\s+|only\s+|another\s+)*{_MINUTES}(?!\s+deliver\w*)",
        r"\b(?:clos(?:e[sd]?|ing)|lock(?:s|ed|ing)?|deadline|cut\s?-?off)\b"
        r"(?:\s+(?!deliver|arriv|reach)(?:it|the|this|order|group|is|of|for|after|in|at|about))*"
        rf"\s+{_MINUTES}",
        rf"\b{_JOINERS}\s+(?:only\s+)?(?:(?:have|has|get|got)\s+)?(?:about\s+|only\s+)?{_MINUTES}",
        rf"\b(?:in|within|after)?\s*{_MINUTES}\s+(?:to|for)\s+(?:add|join|choose|pick|order|{_JOINERS})\b",
        rf"\b{_MINUTES}\s+(?:tak|ke\s+liye|me|mein|baad|ke\s+baad)\s+(?:\w+\s+){{0,3}}?"
        r"(?:add|join|khul[aei]\w*|band|close|lock)\b",
    )
)
_RATING = re.compile(
    r"\b(?:min(?:imum)?\s+)?(?:rated|rating|ratings)\s*(?:(?:of|above|over|at\s+least|is|min(?:imum)?|under"
    r"|:|=|>=|>|\u2265)\s*){0,3}([1-5](?:\.\d)?)\b(?:\s*\+|\s+(?:or|and)\s+(?:above|up|more|higher))?"
    r"|\b([1-5](?:\.\d)?)\s*\+?\s*-?\s*(?:stars?|rat(?:ed|ing))\b(?:\s+(?:and|or)\s+(?:above|up|more))?",
    re.I,
)
_NOT_SPICY = re.compile(
    r"\b(?:(?:not|nothing|non|no|isn'?t|without|don'?t\s+want\s+(?:it|anything))"
    r"[\s-]+(?:(?:too|so|very|that|much|overly|any)\s+){0,2}(?:spicy|spice|spices|hot)"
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
_HINDI_UNITS = {
    **{"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6},
    **{
        "chah": 6,
        "saat": 7,
        "aath": 8,
        "nau": 9,
        "dedh": 1.5,
        "derh": 1.5,
        "dhai": 2.5,
        "adhai": 2.5,
    },
}
_HINDI_AMOUNT = re.compile(
    rf"\b(?:(sava|sawa|sadhe|saadhe|paune|pone)\s+)?(?:(\d{{1,2}}|{'|'.join(_HINDI_UNITS)})\s+)?(sau|hazaar|hazar)\b",
    re.I,
)
_FIGURE_AMOUNT = re.compile(r"\b(\d{1,2})\s+(hundred|thousand)\b", re.I)
_SPICE_LEVEL = re.compile(
    r"\b(?:max(?:imum)?\s+)?spic(?:e|y|iness)(?:\s*level)?\s*(?:(?:of|is|:|max|at\s+most|(at\s+least|min(?:imum)?|above|over))\s*)?"
    r"([1-5])\b(?:\s*(?:/\s*5|out\s+of\s+5))?"
    r"(?:\s*(?:(or\s+(?:more|above|higher)|\+)|or\s+(?:less|below|lower|under)|max(?:imum)?))?",
    re.I,
)
# "<= 250", "@250", "~250"
_AT_MOST_SIGN = re.compile(r"(?:<=|=<|[<\u2264~\u2248@])\s*(?=(?:₹|rs\b|inr\b)?\s*\d)", re.I)
_MEASURES = re.compile(
    r"\b(?:(?:under|below|within|max|about|around|less\s+than)\s+)?\d[\d,.]*\s*"
    r"(?:k?cals?|calories|calorie|grams?|gms?|g|kgs?|ml|litres?|liters?|protein)\b",
    re.I,
)
_RUPEE_RANGE = re.compile(
    r"(?:₹|\brs\.?)\s*\d[\d,]*\s*(?:-|\u2013|to)\s*(?:₹|rs\.?)\s*(\d[\d,]*)", re.I
)
_TOO_MUCH = re.compile(
    r"\b(?:over|above|more\s+than|anything\s+over)\s+((?:₹|rs\.?)?\s*\d[\d,]*)\s+(?:is|would\s+be)\s+(?:too|a\s+bit)\b",
    re.I,
)
_WITHIN_THE_HOUR = re.compile(r"\b(?:with)?in\s+(?:the|an)\s+hour\b", re.I)
_PLACE_BEFORE = "".join(
    rf"(?<!\b{word}\s)"
    for word in ("cafe", "chaat", "co", "company", "corner", "darbar", "express", "grill", "hub")
    + ("junction", "kitchen", "palace", "point", "room", "restaurant", "tadka", "tiffin", "street")
)
# A number of 100 or more that counts nothing, and is no address and no restaurant's, is money.
_BARE_AMOUNT = re.compile(
    r"(?<![\w.,#-])(?<!\bno\.\s)(?<!\bflat\s)(?<!\bgate\s)(?<!\broom\s)(?<!\bsector\s)(?<!\bhouse\s)"
    rf"(?<!\border\s)(?<!\bnumber\s)(?<!\bpin\s)(?<!\bcode\s){_PLACE_BEFORE}(\d{{3,5}}|\d,\d{{3}})(?![\w,.]*\d)"
    r"(?=\s*(?:$|[,;.!?)]|\b(?:mein|me|max|only|please|pls|left|is|a\s+(?:plate|head|person|piece)"
    r"|per|for|or|and|on|to|should|will|works|with|total|tops|ka|ki|ke|wala|wali)\b))",
    re.I,
)
MAX_DIGITS = 9  # a longer number is no amount of money
_WORD_AMOUNT = re.compile(
    rf"\b({'|'.join(_UNITS)})\s+(hundred|thousand)(?:\s+(?:and\s+)?({'|'.join(_TENS)}))?\b", re.I
)
# "under one fifty"
_SHORT_HUNDREDS = re.compile(
    rf"\b({'|'.join(u for u in _UNITS if u != 'a')})[\s-]+({'|'.join(_TENS)})\b", re.I
)
_TWELVE_HUNDRED = re.compile(
    r"\b(eleven|twelve|thirteen|fourteen|fifteen|sixteen|eighteen)\s+hundred\b", re.I
)
_TEENS = {"eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15}
_TEENS |= {"sixteen": 16, "eighteen": 18}
_WORD_TENS = re.compile(rf"\b({'|'.join(_TENS)})(?=\s+(?:min|rupees?|rs\b|bucks))", re.I)
_HOUR_AND_HALF = re.compile(
    r"\b(?:an?|one)\s+hour\s+and\s+a\s+half\b|\b(?:one\s+and\s+a\s+half|dedh)\s+(?:hours?|ghant[ae])\b",
    re.I,
)
_QUARTER_HOUR = re.compile(r"\b(?:a\s+)?quarter\s+(?:of\s+an\s+)?hour\b", re.I)
_HALF_HOUR = re.compile(r"\bhalf\s+(?:an?\s+)?hour\b|\baadh[ae]\s+ghant[ae]\b", re.I)
_AN_HOUR = re.compile(r"\b(?:an|one|ek)\s+(?:hour|ghant[ae])\b", re.I)


@dataclass(frozen=True)
class QueryLimits:
    max_price: int | None = None
    max_eta: int | None = None
    min_rating: float | None = None
    min_total: int | None = None  # "at least 3,000 rupees of food": for an order, not a dish
    open_for: int | None = None  # minutes friends have to add to a group order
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

    def hindi(m: re.Match[str]) -> str:
        count = float(m[2]) if (m[2] or "").isdigit() else _HINDI_UNITS[(m[2] or "ek").lower()]
        extra = {"dhe": 0.5, "une": -0.25, "one": -0.25}.get((m[1] or "").lower()[-3:], 0.25)
        extra = extra if m[1] else 0
        return str(round((count + extra) * (100 if m[3][0] in "sS" else 1000)))

    text = _HINDI_AMOUNT.sub(hindi, text)
    text = _FIGURE_AMOUNT.sub(
        lambda m: str(int(m[1]) * (100 if m[2].lower() == "hundred" else 1000)), text
    )
    text = _HOUR_AND_HALF.sub("90 minutes", text)
    text = _QUARTER_HOUR.sub("15 minutes", text)
    text = _HALF_HOUR.sub("30 minutes", text)
    text = _AN_HOUR.sub("60 minutes", text)
    text = _TWELVE_HUNDRED.sub(lambda m: str(_TEENS[m[1].lower()] * 100), text)
    text = _WORD_AMOUNT.sub(amount, text)
    text = _SHORT_HUNDREDS.sub(
        lambda m: str(_UNITS[m[1].lower()] * 100 + _TENS[m[2].lower()]), text
    )
    return _WORD_TENS.sub(lambda m: str(_TENS[m[1].lower()]), text)


def _spice_words(m: re.Match[str]) -> str:
    """A level as the words `read_spice` knows: "spice level 2 or less" is "mild"."""
    level = int(m[2])
    if m[1] or m[3]:
        return " very spicy " if level >= VERY_SPICY else " spicy "
    return " mild " if level <= MILD else " medium spicy " if level == MEDIUM else " spicy "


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
    # One space between words: two patterns that can each take a run of spaces try every way
    # to share it, which takes minutes on a long one.
    text = " ".join((query or "").split())
    text = _MEASURES.sub(" ", _AT_MOST_SIGN.sub(" under ", text))
    text = re.sub(rf"\d{{{MAX_DIGITS + 1},}}", " ", text)
    text = _TOO_MUCH.sub(r"under \1", text)
    text = _RUPEE_RANGE.sub(r"under ₹\1", text)
    text = _SPICE_LEVEL.sub(_spice_words, _digits(text))
    prices: list[int] = []
    etas: list[int] = []
    ratings: list[float] = []
    floors: list[int] = []
    windows: list[int] = []

    def window(m: re.Match[str]) -> str:
        windows.append(_minutes(m[1], m[2]))
        return " "

    def floor(m: re.Match[str]) -> str:
        if _CURRENCY.search(m[0]):  # not "at least 4 dosas"
            floors.append(_rupees(m[1]))
        return " "

    def price(m: re.Match[str]) -> str:
        amount = _rupees(next(g for g in reversed(m.groups()) if g))
        if amount < MIN_PRICE_LIMIT and not _CURRENCY.search(m[0]):
            return m[0]  # "about 2", "within 5": a count
        prices.append(amount)
        return " "

    def time(m: re.Match[str]) -> str:
        etas.append(_minutes(m[1], m[2]))
        return " "

    def bare_time(m: re.Match[str]) -> str:
        etas.append(int(m[1] or m[2]))
        return " "

    def rating(m: re.Match[str]) -> str:
        ratings.append(float(m[1] or m[2]))
        return " "

    for pattern in _OPEN_FOR:
        text = pattern.sub(window, text)
    text = _TIME.sub(time, _WITHIN_THE_HOUR.sub("in 60 minutes", text))
    text = _BARE_TIME.sub(bare_time, text)
    text = _RATING.sub(rating, text)
    text = _NOT_LESS.sub(floor, _BETWEEN.sub(price, text))
    text = _RANGE.sub(lambda m: price(m) if int(m[1]) >= MIN_RANGE else m[0], text)
    text = _CEILING_WORDS.sub(price, text)
    text = _AFTER.sub(price, text)
    text = _FLOOR.sub(floor, text)
    text = _PRICED.sub(price, text)
    if not prices:
        text = _BARE_AMOUNT.sub(price, text)
    if _NOT_SPICY.search(text):
        # First in the sentence, where no negated list can swallow it.
        text = "mild " + _NOT_SPICY.sub(lambda m: _after_not_spicy(m, text), text)
    return QueryLimits(
        max_price=min(prices, default=None),
        max_eta=min(etas, default=None),
        min_rating=max(ratings, default=None),
        min_total=max(floors, default=None),
        open_for=min(windows, default=None),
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
        *(
            "my",
            "we",
            "us",
            "our",
            "you",
            "your",
            "they",
            "them",
            "their",
            "he",
            "she",
            "him",
            "her",
            "his",
            "hers",
            "ll",
            "m",
        ),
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
        *("hate", "tired", "bored", "time", "times", "another", "elsewhere", "somewhere", "else"),
        *("because", "since", "problem", "problems", "options", "option", "choice", "choices"),
        *("son", "daughter", "brother", "sister", "mother", "father", "friend", "friends"),
        *(
            "severe",
            *("jhatpat", "bhookh", "bhook", "mast", "badhiya", "zabardast", "swadisht", "lajawab"),
            *("mazedar", "mazedaar", "garam", "garma", "taaza", "taza"),
            *(
                "other",
                "every",
                "rather",
                "rule",
                "otherwise",
                "containing",
                "note",
                "user",
                "users",
                "customer",
                "wants",
                "wanted",
                "suggest",
                "suggests",
                "suggestion",
            ),
            *("lunchbox", "least", "altogether", "menu", "gets", "getting", "someone"),
            *("anyone", "guest", "client", "kindly", "offer", "offers", "extra", "double", "miss"),
            *("cheat", "treat", "mood", "today", "weekend", "whole", "thing", "things"),
            *("up", "given", "gave", "out", "off", "back", "end"),
            "serious",
            "feast",
            "spread",
            "sure",
            "friendly",
            "suitable",
            "safe",
            "last",
            "highest",
            "minimum",
            "maximum",
        ),
        *("fastest", "quickest", "earliest", "soonest", "severely", "highly", "known", "very"),
        *("khata", "khati", "khaati", "khaata", "khate", "mere", "meri", "mera", "bete", "beti"),
        *("bachche", "ko", "main", "shuddh", "hume", "humein", "hum", "liye", "sab"),
        *("each", "per", "total", "kind", "type", "sort", "bit", "really", "not", "no"),
    }
)
# Words that point at an earlier order or message.
REFERS_BACK = frozenset({"same", "again", "that", "those", "usual", "previous", "last", "earlier"})
CHEAPEST_WORDS = frozenset(
    {"cheap", "cheaper", "cheapest", "affordable", "lowest", "sasta", "saste", "sasti"}
)
FASTEST_WORDS = frozenset(
    {
        "fastest",
        "quickest",
        "earliest",
        "soonest",
        "quick",
        "quickly",
        "fast",
        "asap",
        "jaldi",
        "jhatpat",
    }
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
        "nutritious",
        "protein",
        "homemade",
        "tangy",
        "khatta",
        "crispy",
        "crunchy",
        "authentic",
    }
)
MEAL_WORDS = frozenset({"lunch", "dinner", "breakfast", "brunch", "supper", "meal", "meals"})
# The user has handed over the choice, so there is nothing left to ask.
CHOOSE_FOR_ME = frozenset(
    {"surprise", "anything", "whatever", "choose", "pick", "recommend", "recommended", "everything"}
)
