"""Diet and allergen words in a search query, read as extra narrowing filters.

They only ever narrow a search; the saved profile always applies on top of them.

The query is tokenised once (lower-case words, plus "," "&" "/" as their own tokens)
and read left to right by a small state machine:

- FOOD: ordinary words. Here a diet word sets a filter, a negation opens a list, an
  allergen run followed by a marker ("nut egg free", "dairy, gluten & egg free",
  "eggless") is excluded, and everything else that is not filler, a joiner or a marker
  is a food word. Joiners and markers are never food words.
- NEGATED: just read "no", "without", "don't", "avoid", "allergic to" or another negation.
  The next word that is not filler ("don't want any peanuts") is the first item.
- ITEM: just read an item of a negated list. The list continues only across a joiner
  ("," "&" "/" "+" "and" "or" "n" "plus" "nor"); anything else ends it without being
  consumed. A word joined to the list is part of it, so "no egg plus naan" negates naan.
- JOINED: just read a joiner inside a negated list. The next word is another item, unless
  it starts a new clause ("no peanuts, I am vegetarian") or, after a comma, a dish ("no egg,
  chicken biryani please"; `_starts_a_dish`).

An item is an allergen (excluded), meat ("no meat", "no non-veg": vegetarian only) or a food
word, which cannot be filtered: it is
dropped and reported as not applied ("no chicken"). A negation, a diet word or a marker
always ends a list unconsumed, so "no egg, veg" is veg-only and excludes egg.

Some dairy aliases are dishes in their own right ("cream", "cheese", "butter"). In a
marker run they always count for the allergen the run ends on ("cheese free", "cheese
and butter free"). They also count when the run reads as a list: a list joiner ("and",
"or", "&", "/", "+", and inside a run "n" or "plus") comes after them ("cheese and egg
free", "cheese + egg free"), or the run has three or more comma-separated items
("cheese, butter, egg free"). Only when the dish word is linked to a different
allergen by adjacency or a single comma ("ice cream, nut free", "cheese gluten free
pizza") does it stay a food word, with only the marked allergen excluded. Ambiguous
lists fail closed.
"""

import re
from dataclasses import dataclass
from enum import Enum, auto
from functools import lru_cache

from twiggy.core.policy import allergen_tags
from twiggy.core.types import Allergen

FILLER_WORDS = frozenset(
    {
        *("food", "dish", "dishes", "meal", "meals", "restaurant", "restaurants", "place"),
        *("the", "a", "an", "some", "any", "from", "near", "me", "for", "of", "and", "with"),
        *("please", "order", "get", "want", "i", "something", "best", "do"),
    }
)

# Start a new clause: "no peanuts, I am vegetarian", "no egg, give me a dosa". A negated list
# that has an item never runs on past one of these.
_CLAUSE_STARTS = frozenset(
    {"i", "im", "am", "we", "give", "send", "show", "find", "make", "bring", "but"}
    | {"would", "will", "can", "could", "has", "have", "had", "need", "needs", "wants", "wanted"}
    | {"likes", "loves", "looking", "what", "whats", "which", "who", "where", "when", "how"}
    | {"budget", "so", "because", "then"}
)
# ...nor past one of these, unless an allergen comes right after: "no egg or that peanut
# thing" is still one list.
_WEAK_CLAUSE_STARTS = frozenset(
    {"it", "is", "my", "get", "order", "want", "please", "just", "in", "that", "under", "within"}
)

_TOKEN = re.compile(r"[a-z0-9]+|[,&/+;]")
# Before a food word that is wanted, whatever is being left out around it (`mentions`).
WANTED = "0want0"
_STOP = ";"  # the end of a sentence, and of any list in it
_JOINERS = frozenset({",", "&", "/", "+", "and", "or"})
# Inside a marker run only: "cheese n egg free". Elsewhere they are words ("mac n cheese").
_RUN_JOINERS = _JOINERS | {"n", "plus"}
# Joiners that make a list; a comma alone may just separate a dish from a marked allergen.
_LIST_JOINERS = _RUN_JOINERS - {","}
_COMMA_LIST_ITEMS = 3  # "cheese, butter, egg free" is a list; "cheese, egg free" may not be
# Inside a negated list: "no egg n nuts", "no egg nor nuts" exclude both.
_NEGATED_JOINERS = _RUN_JOINERS | {"nor"}
_ALLERGY_WORDS = frozenset({"allergic", "allergy", "allergies", "intolerant", "intolerance"})
NEGATIONS = _ALLERGY_WORDS | {
    *("no", "without", "not", "neither", "never", "cannot", "cant", "dont", "avoid", "avoiding"),
    *("exclude", "excluding", "except", "skip", "minus", "hate", "dislike"),
}
_MARKERS = frozenset({"free", "less"}) | _ALLERGY_WORDS  # "nut free", "I have a nut allergy"
# Between a negation and what it negates: "don't want anything with", "can't eat".
NEGATED_FILLER = FILLER_WORDS | {
    *("to", "want", "wanting", "anything", "eat", "eating", "have", "having", "add", "adding"),
    *("include", "includes", "including", "contain", "contains", "containing", "put", "use"),
    *("fan", "bad", "severe", "serious", "terrible", "certain", "other"),
    *(
        "tolerate",
        "digest",
        "stand",
        "handle",
        "touch",
        "consume",
        "process",
        "go",
        "near",
        "exceed",
    ),
    *("take", "like", "is", "are", "am", "be", "it", "my", "in", "that", "do", "give", "order"),
    *("send", "show", "make", "bring", "traces", "trace", "all", "too", "much", "extra", "added"),
}
_MEAT = frozenset({"meat", "meats"})
# Words a dish or a kind of food is named by. Not one is an allergen (tested).
DISH_HEADS = frozenset(
    {
        *("bhaji", "bhature", "bhel", "biryani", "bowl", "brownie", "chaat", "chikki", "chole"),
        *("curry", "custard", "dabeli", "dal", "dosa", "fry", "hakka", "idli", "jamun", "josh"),
        *("kathi", "khichdi", "makhani", "manchurian", "masala", "noodles", "noodle", "paratha"),
        *("pav", "puri", "rasmalai", "rice", "rogan", "roll", "salad", "sambar", "thali", "tikka"),
        *("upma", "vada", "burger", "pizza", "pasta", "sandwich", "soup", "naan", "roti", "kebab"),
        *("cake", "coffee", "tea", "chai", "juice", "lassi", "momos", "dessert", "snack", "food"),
        *(
            "lunch",
            "dinner",
            "breakfast",
            "starter",
            "chinese",
            "indian",
            "street",
            "meal",
            "healthy",
            "north",
            "south",
        ),
    }
)
_BEFORE_NAME = frozenset({"a", "an", "some", "the", "one", "something", "anything", "any"})
# Every word in a dish, cuisine or restaurant name (tested against the dataset).
MENU_WORDS = frozenset(
    {
        *(
            "aloo",
            "bhaji",
            "bhature",
            "bhel",
            "biryani",
            "bowl",
            "brownie",
            "butter",
            "cafe",
        ),
        *(
            "chaat",
            "chettinad",
            "chicken",
            "chikki",
            "chilli",
            "chinese",
            "chocolate",
            "chole",
        ),
        *(
            "co",
            "coastal",
            "combo",
            "corner",
            "crab",
            "curry",
            "custard",
            "dabeli",
            "dal",
        ),
        *(
            "darbar",
            "desi",
            "desserts",
            "dosa",
            "dragon",
            "dum",
            "egg",
            "express",
            "fish",
        ),
        *(
            "food",
            "fried",
            "fruit",
            "fry",
            "green",
            "grill",
            "grilled",
            "gulab",
            "hakka",
        ),
        *(
            "healthy",
            "house",
            "hub",
            "hyderabadi",
            "idli",
            "indian",
            "jamun",
            "jeera",
            "josh",
        ),
        *(
            "junction",
            "kadai",
            "kathi",
            "khichdi",
            "kitchen",
            "kung",
            "large",
            "lemon",
        ),
        *(
            "makhani",
            "manchurian",
            "masala",
            "medu",
            "millet",
            "mutton",
            "mysore",
            "noodles",
        ),
        *(
            "north",
            "paneer",
            "pani",
            "pao",
            "paratha",
            "pav",
            "peanut",
            "point",
            "prawn",
        ),
        *(
            "puri",
            "quinoa",
            "rasmalai",
            "rava",
            "regular",
            "rice",
            "rogan",
            "roll",
            "royal",
        ),
        *(
            "salad",
            "sambar",
            "schezwan",
            "seafood",
            "south",
            "special",
            "spice",
            "sprouts",
        ),
        *(
            "street",
            "sweet",
            "tadka",
            "thali",
            "tiffin",
            "tikka",
            "upma",
            "urban",
            "vada",
        ),
        *("veg",),
    }
)
_ENDS_NAME = (_RUN_JOINERS | FILLER_WORDS | {_STOP}) - {"food", "meal"}
# "butter chicken", "chilli paneer": dishes named by two words that could each be an item.
_DISH_PAIRS = frozenset(
    {("butter", "chicken"), ("chilli", "paneer"), ("kadai", "paneer"), ("chettinad", "chicken")}
    | {("pao", "chicken"), ("grilled", "chicken"), ("kung", "pao")}
)
_MEAT_WORDS = frozenset({"chicken", "mutton", "fish", "prawn", "prawns", "crab", "lamb"})
# After a negation, these are not something to leave out of the food: "no cutlery", "can't wait".
# Any other word is reported as one that could not be left out.
NOT_FOOD = frozenset(
    {
        *("fuss", "let", "go", "later", "anywhere", "them", "can", "would", "could", "should"),
        *("be", "this", "that", "these", "those", "it", "him", "her", "me", "us", "ever", "again"),
        *("even", "fail", "cancel", "cold", "soggy", "stale", "friends", "diet", "too", "say"),
        *(
            "rush",
            "hurry",
            "worries",
            "worry",
            "wait",
            "waiting",
            "delay",
            "delays",
            "late",
            "time",
        ),
        *(
            "cutlery",
            "spoon",
            "spoons",
            "fork",
            "napkin",
            "napkins",
            "tissue",
            "tissues",
            "plastic",
        ),
        *(
            "bag",
            "bags",
            "straw",
            "straws",
            "packaging",
            "contact",
            "call",
            "calling",
            "ring",
            "bell",
        ),
        *("knock", "disturb", "tip", "cash", "change", "coupon", "offer", "discount", "receipt"),
        *("question", "questions", "ask", "asking", "excuses", "excuse", "substitution"),
        *("substitutions", "substitute", "replacement", "compromise", "problem", "issue", "matter"),
        *(
            "forget",
            "decide",
            "decided",
            "know",
            "sure",
            "think",
            "mind",
            "care",
            "remember",
            "tell",
        ),
        *("say", "said", "mean", "understand", "believe", "live", "enough", "stop", "help", "see"),
        *("find", "found", "get", "got", "had", "have", "having", "eaten", "ate", "tried", "try"),
        *("ordered", "ordering", "order", "cook", "cooking", "work", "working", "wasting", "waste"),
        *("we", "you", "there", "one", "none", "only", "just", "yet", "now", "today", "tomorrow"),
        *(
            "yesterday",
            "kal",
            "aaj",
            "mana",
            "really",
            "exactly",
            "necessarily",
            "always",
            "expensive",
        ),
        *("costly", "pricey", "cheap", "much", "many", "long", "far", "big", "small", "special"),
        *("fancy", "heavy", "bad", "good", "great", "allowed", "included", "made", "suit", "along"),
        *("agree", "breakfast", "lunch", "dinner", "traffic", "need", "needed", "restriction"),
        *("restrictions", "dietary", "preference", "preferences", "instructions", "idea", "clue"),
        *("doubt", "luck", "reason", "more", "less", "than", "exceed", "allergens", "allergies"),
        *(
            "mom",
            "dad",
            "home",
            "alone",
            "hungry",
            "possible",
            "available",
            "open",
            "closed",
            "here",
        ),
    }
)
_JUST_MEAT = (["chicken"], ["mutton"], ["fish"], ["lamb"])
_VEG_HERE = "\0veg"  # stands in the word lists where "veg" was, until the end
_VEG_WORDS = frozenset({"veg", "vegetarian"})
# "paneer less spicy" asks for milder food, not for no dairy.
_TASTE_WORDS = frozenset({"spicy", "spice", "oil", "oily", "sweet", "salt", "salty", "sugar"})
# Allergen aliases that are also dish words; see the module docstring.
_DISH_WORDS = frozenset(
    {"milk", "cheese", "butter", "ghee", "cream", "curd", "paneer", "yogurt", "yoghurt"}
)


# --- whose diet it is ----------------------------------------------------------------------

MEAT = re.compile(
    r"\b(?:chicken|chiken|mutton|fish|prawns?|crab|lamb|keema|eggs?|anda|murgh?)\b", re.IGNORECASE
)
SOMEONE = (
    r"(?:mumm?y|mom|mum|maa|mother|papa|dad|daddy|father|bhai|bhaiya|behe?n|didi|sister|brother"
    r"|wife|husband|biwi|pati|gf|bf|girlfriend|boyfriend|partner|friends?|dost|beta|beti|son"
    r"|daughter|kids?|child|children|bacch?[aeo]\w*|baby|roommate|flatmate|colleague|boss|uncle"
    r"|aunty?|dad[ai]|nan[ai]|grand\w+|guests?|mehmaan|him|her|uske|unke)"
)
# "Mummy ke liye", "for my son": what follows is about their dish.
FOR_OTHER = re.compile(
    rf"\b{SOMEONE}\s+(?:k[ei]?\s+)?liye\b|\bfor\s+(?:(?:my|our|the)\s+)?{SOMEONE}\b",
    re.IGNORECASE,
)
DIET_OF_PERSON = re.compile(
    r"\b(?:i|we|he|she|they|everyone|all\s+of\s+us|my\s+\w+)(?:['\u2019]?(?:m|re|s))?\s+"
    r"(?:(?:am|are|is|eats?|only|a|an|strictly|pure|strict|have|follow|all|both)\s+){0,4}"
    r"(?:pure\s+)?(?:veg|vegetarians?|vegans?|jains?)\b(?!\s+\w*(?:biryani|dosa|thali|dish|food\s+from))"
    r"|\bmain\s+(?:veg|vegetarian|shakahari|jain)\b",
    re.IGNORECASE,
)
_SOME_VEG = re.compile(
    r"\b(?:one|two|three|four|some|half|ek|do|teen|\d+)\s+of\s+(?:us|them|em|my\s+\w+)\b"
    r"(?:\s+(?:is|are|r|s|eats?|only|a|pure)){0,3}\s+(?:veg|vegetarians?|vegans?|jains?)\b",
    re.IGNORECASE,
)


def some_are_veg(message: str) -> bool:
    """ "Dinner for four, two of us are veg": not everyone's dish has to be."""
    return _SOME_VEG.search(message) is not None


@dataclass(frozen=True)
class QueryDiet:
    """What a query asks for beyond the saved profile, and its remaining food words."""

    veg_only: bool = False
    jain_only: bool = False
    no_meat: bool = False  # "eggetarian": eggs are fine
    meat_only: bool = False  # "a non-veg starter"
    exclude: tuple[Allergen, ...] = ()
    # Negated phrases that are not allergens ("no chicken"): reported, never applied.
    not_applied: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    # The same words, apart where a joiner stood: "2 dosas and a vada" names two dishes.
    groups: tuple[tuple[str, ...], ...] = ()

    def describe(self) -> str:
        parts: list[str] = []
        if self.veg_only:
            parts.append("vegetarian only")
        if self.jain_only:
            parts.append("Jain-friendly only")
        if self.no_meat:
            parts.append("no meat or fish")
        if self.meat_only:
            parts.append("non-vegetarian only")
        if self.exclude:
            parts.append(f"excluding {', '.join(a.replace('_', ' ') for a in self.exclude)}")
        return "; ".join(parts)


class _State(Enum):
    FOOD = auto()
    NEGATED = auto()
    ITEM = auto()
    JOINED = auto()


def spell_out_not(text: str) -> str:
    """Lower-case text with "don't", "don’t" and "can't" written with a "not"."""
    text = re.sub(r"\b(?:ca|wo|sha)n['\u2019]t\b", "not", text.lower())
    return re.sub(r"n['\u2019]t\b", " not", text)


_tags = lru_cache(maxsize=4096)(allergen_tags)  # a long message asks for the same words often


def _allergen(tokens: list[str], i: int) -> tuple[list[Allergen], int] | None:
    """Tracked tags named at tokens[i] ("tree nut", "nuts", "egg"), with the words used."""
    for length in (2, 1):
        if i + length <= len(tokens):
            term = " ".join(tokens[i : i + length])
            for candidate in (term, f"{term}s"):
                if tags := _tags(candidate):
                    return tags, length
    return None


def names_allergen(item: str, *, whole: bool) -> bool:
    """Whether a list item is an allergen once its filler is skipped: "any peanuts in it".

    With `whole`, a dish that starts with one ("egg curry") is food, not an allergen.
    """
    tokens = [t for t in _TOKEN.findall(item.lower()) if t not in NEGATED_FILLER]
    found = _allergen(tokens, 0)
    return found is not None and (not whole or len(tokens) == found[1])


def _diet(tokens: list[str], i: int) -> tuple[str, int] | None:
    """The diet word at tokens[i] ("veg", "jain", "vegan" or "nonveg"), with the words used."""
    t = tokens[i]
    after = tokens[i + 1] if i + 1 < len(tokens) else None
    if t == "nonveg":
        return "nonveg", 1
    if t == "non" and after in _VEG_WORDS:
        return "nonveg", 2
    if t in _VEG_WORDS:
        return "veg", 2 if after == "only" else 1
    if t in ("jain", "vegan"):
        return t, 1
    if t in ("eggetarian", "eggitarian", "eggatarian"):
        return "eggetarian", 1
    return None


def _asks_for_meat(tokens: list[str], i: int, used: int) -> bool:
    """Whether "non-veg" at tokens[i] describes the food ("a non-veg starter"), rather than the
    person ("I am non-veg", "we eat veg and non-veg")."""
    before = tokens[i - 1] if i else None
    after = tokens[i + used] if i + used < len(tokens) else None
    if before in {"something", "anything", "some", "want", "order", "get", "need", "only"}:
        return True
    return (
        after is not None
        and after not in _JOINERS
        and before not in _JOINERS | {"am", "im", "is", "are", "eat", "eats", "also", "both"}
    )


def _negation(tokens: list[str], i: int) -> int:
    """How many words the negation at tokens[i] uses ("allergic to" is two), or 0."""
    if tokens[i] not in NEGATIONS:
        return 0
    return 2 if tokens[i] in _ALLERGY_WORDS and tokens[i + 1 : i + 2] == ["to"] else 1


def _is_marker(tokens: list[str], i: int, terms: int) -> bool:
    """Whether tokens[i] marks the `terms` allergens before it as excluded."""
    if i >= len(tokens) or tokens[i] not in _MARKERS:
        return False
    after = tokens[i + 1] if i + 1 < len(tokens) else None
    # A single word before "less spicy" is food made milder; a list is not.
    return tokens[i] != "less" or after not in _TASTE_WORDS or terms > 1


def _is_dish_word(words: list[str]) -> bool:
    return len(words) == 1 and (words[0] in _DISH_WORDS or words[0][:-1] in _DISH_WORDS)


@dataclass(frozen=True)
class _Run:
    exclude: list[Allergen]
    food_words: list[str]
    end: int


def _marked_run(tokens: list[str], i: int) -> tuple[_Run | None, int]:
    """Allergens from tokens[i] up to a marker, joined or adjacent, or None; and where the
    allergens end. With no marker there, none that starts later among them has one either.

    A dish word whose tags are not all the marked allergen's (the one right before the
    marker) is kept as a food word instead of being excluded, unless the run reads as a
    list: a list joiner follows it, or the run has three or more comma-separated items
    (see the module docstring).
    """
    terms: list[tuple[list[Allergen], list[str], int]] = []  # tags, words, joiner index
    j = i
    while found := _allergen(tokens, j):
        terms.append((found[0], tokens[j : j + found[1]], j + found[1]))
        j += found[1]
        k = j
        while k < len(tokens) and tokens[k] in _RUN_JOINERS:
            k += 1
        if not _allergen(tokens, k):
            break
        j = k
    if not terms:
        return None, i
    marked = set(terms[-1][0])
    comma_list = len(terms) >= _COMMA_LIST_ITEMS and "," in tokens[terms[0][2] : j]
    exclude: list[Allergen] = []
    food: list[str] = []
    kept = 0
    for tags, words, after in terms:
        listed = comma_list or any(t in _LIST_JOINERS for t in tokens[after:j])
        if _is_dish_word(words) and not set(tags) <= marked and not listed:
            food += words
        else:
            exclude += tags
            kept += 1
    return (_Run(exclude, food, j + 1) if _is_marker(tokens, j, kept) else None), j


def _names_a_dish(tokens: list[str], i: int) -> bool:
    """After "no nuts and": whether "a chicken biryani" or "biryani for dinner" follows."""
    article = tokens[i : i + 1] in (["a"], ["an"], ["one"], ["some"])
    if article or (i < len(tokens) and tokens[i].isdigit()):
        return _starts_a_dish(tokens, i)
    return i < len(tokens) and tokens[i].removesuffix("s") in DISH_HEADS


def _starts_a_dish(tokens: list[str], i: int) -> bool:
    """Whether the words from tokens[i] name a dish, rather than one more thing to leave out:
    after "no egg," the "chicken biryani" does, and "nuts" and "milk please" do not."""
    while i < len(tokens) and tokens[i] in _BEFORE_NAME:
        i += 1
    run: list[str] = []
    while i < len(tokens) and tokens[i] not in _ENDS_NAME:
        run.append(tokens[i])
        i += 1
    if len(run) > 2 and run[-2] in ("is", "are") and run[-1] in ("ok", "okay", "fine", "good"):
        return True  # "no beef, chicken is ok"
    taste = {"spicy", "hot", "mild"}
    if run and set(run) <= taste:
        return True  # "no peanuts, spicy, under 300": what they do want
    run = [w for w in run if w not in taste]
    if run in _JUST_MEAT and (i >= len(tokens) or tokens[i] not in _RUN_JOINERS):
        return True  # "no nuts, chicken please"
    named = {w.removesuffix("s") for w in run} | set(run)
    return bool(named & DISH_HEADS) or any(
        p in _DISH_PAIRS for p in zip(run, run[1:], strict=False)
    )


def _ends_list(tokens: list[str], i: int) -> bool:
    """Whether tokens[i], after an item of a negated list, begins a new clause."""
    if tokens[i] in _CLAUSE_STARTS:
        return True
    return tokens[i] in _WEAK_CLAUSE_STARTS and _allergen(tokens, i + 1) is None


def _suffix_less(token: str) -> list[Allergen] | None:
    """Tags for "<allergen>less" written as one word ("eggless", "nutfree")."""
    if len(token) > 4 and token.endswith(("less", "free")):
        found = _allergen([token[:-4]], 0)
        return found[0] if found else None
    return None


def parse_query_diet(query: str | None) -> QueryDiet:
    """Read diet and allergen words out of a search query (see the module docstring)."""
    tokens = _TOKEN.findall(spell_out_not(query or ""))
    veg = jain = no_meat = meat_only = False
    whole_veg = False  # "vegetarian", "veg only": of the whole request, not one dish
    groups: list[list[str]] = [[]]
    exclude: set[Allergen] = set()
    not_applied: list[str] = []
    words: list[str] = []
    state, negation, i = _State.FOOD, "", 0
    unmarked = 0  # no allergen before this word is followed by a marker

    def marked_run() -> _Run | None:
        nonlocal unmarked
        if i < unmarked:
            return None
        found, unmarked = _marked_run(tokens, i)
        return found

    def food(*found: str) -> None:
        words.extend(found)
        groups[-1].extend(found)

    while i < len(tokens):
        t = tokens[i]
        if t == _STOP:
            state, i = _State.FOOD, i + 1
            groups.append([])
            continue
        if state is not _State.FOOD and t.startswith(WANTED):
            state = _State.FOOD
        if state is not _State.FOOD:
            if t in _NEGATED_JOINERS:
                # A negation straight before a joiner negates nothing; the joiner is stray.
                state = _State.JOINED if state is not _State.NEGATED else _State.FOOD
                i += 1
                starts = _starts_a_dish if t == "," else _names_a_dish if t == "and" else None
                if state is _State.JOINED and starts is not None and starts(tokens, i):
                    state = _State.FOOD
            elif state is _State.NEGATED and t in NEGATED_FILLER:
                i += 1
            elif state is not _State.NEGATED and _ends_list(tokens, i):
                state = _State.FOOD
            elif t in FILLER_WORDS or t in _WEAK_CLAUSE_STARTS:
                i += 1
            elif _negation(tokens, i) or t in _MARKERS:
                state = _State.FOOD  # ends the list; read again as an ordinary word
            elif diet := _diet(tokens, i):
                if state is _State.NEGATED:  # "not veg": no diet filter either way
                    veg = veg or diet[0] == "nonveg"
                    i += diet[1]
                state = _State.FOOD
            elif state is _State.ITEM:
                state = _State.FOOD  # no joiner: the list is over
            elif t in _MEAT:
                veg = True
                state, i = _State.ITEM, i + 1
            elif found := _allergen(tokens, i):
                exclude.update(found[0])
                state, i = _State.ITEM, i + found[1]
            else:
                if t not in NOT_FOOD:
                    not_applied.append(f"{negation} {t}")
                state, i = _State.ITEM, i + 1
            continue

        if n := _negation(tokens, i):
            negation = " ".join(tokens[i : i + n])
            state, i = _State.NEGATED, i + n
        elif diet := _diet(tokens, i):
            kind, n = diet
            veg = veg or kind in ("veg", "vegan")
            if kind == "veg":
                whole_veg = whole_veg or t != "veg" or n == 2
                food(_VEG_HERE)
            no_meat = no_meat or kind == "eggetarian"
            meat_only = meat_only or (kind == "nonveg" and _asks_for_meat(tokens, i, n))
            jain = jain or kind == "jain"
            if kind == "vegan":
                exclude.update(("dairy", "egg"))
            i += n
        elif run := marked_run():
            exclude.update(run.exclude)
            food(*run.food_words)
            i = run.end
        elif tags := _suffix_less(t):
            exclude.update(tags)
            i += 1
        else:
            standalone_marker = _is_marker(tokens, i, 0)
            if not (t in _JOINERS or t in FILLER_WORDS or standalone_marker):
                food(t)
            elif t in _JOINERS | {"with", "plus"}:
                groups.append([])
            i += 1
    if veg and not (whole_veg or jain) and _MEAT_WORDS & set(words):
        # "a veg thali and a chicken biryani": the word is part of one dish.
        veg, dish_word = False, ("veg",)
    else:
        dish_word = ()

    def said(found: list[str]) -> tuple[str, ...]:
        return tuple(
            w.removeprefix(WANTED) for f in found for w in (dish_word if f == _VEG_HERE else (f,))
        )

    return QueryDiet(
        veg_only=veg,
        jain_only=jain,
        exclude=tuple(sorted(exclude)),
        not_applied=tuple(dict.fromkeys(not_applied)),
        no_meat=no_meat,
        meat_only=meat_only and not (veg or jain or no_meat),
        words=said(words),
        groups=tuple(g for g in map(said, groups) if g),
    )
