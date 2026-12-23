"""Diet and allergen words in a search query, read as extra narrowing filters.

They only ever narrow a search; the saved profile always applies on top of them.

The query is tokenised once (lower-case words, plus "," "&" "/" as their own tokens)
and read left to right by a small state machine:

- FOOD: ordinary words. Here a diet word sets a filter, a negation opens a list, an
  allergen run followed by a marker ("nut egg free", "dairy, gluten & egg free",
  "eggless") is excluded, and everything else that is not filler, a joiner or a marker
  is a food word. Joiners and markers are never food words.
- NEGATED: just read "no", "without", "not", "neither" or "allergic to". The next word
  (fillers skipped) is the first item.
- ITEM: just read an item of a negated list. The list continues only across a joiner
  ("," "&" "/" "+" "and" "or" "n" "plus" "nor"); anything else ends it without being
  consumed. A word joined to the list is part of it, so "no egg plus naan" negates naan.
- JOINED: just read a joiner inside a negated list. The next word is another item, unless
  it starts a new clause ("no peanuts, I am vegetarian").

An item is an allergen (excluded) or a food word, which cannot be filtered: it is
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

from twiggy.core.policy import allergen_tags
from twiggy.core.types import Allergen

FILLER_WORDS = frozenset(
    {
        *("food", "dish", "dishes", "meal", "meals", "restaurant", "restaurants", "place"),
        *("the", "a", "an", "some", "any", "from", "near", "me", "for", "of", "and", "with"),
        *("please", "order", "get", "want", "i", "something", "best"),
    }
)

# Start a new clause: "no peanuts, I am vegetarian", "no egg, give me a dosa". A negated list
# never runs on past one of these.
_CLAUSE_STARTS = frozenset(
    {"i", "im", "am", "we", "it", "is", "my", "get", "give", "send", "order", "want", "please"}
    | {"but", "just", "under", "below", "within", "in", "that", "make", "show", "find"}
)

_TOKEN = re.compile(r"[a-z0-9]+|[,&/+]")
_JOINERS = frozenset({",", "&", "/", "+", "and", "or"})
# Inside a marker run only: "cheese n egg free". Elsewhere they are words ("mac n cheese").
_RUN_JOINERS = _JOINERS | {"n", "plus"}
# Joiners that make a list; a comma alone may just separate a dish from a marked allergen.
_LIST_JOINERS = _RUN_JOINERS - {","}
_COMMA_LIST_ITEMS = 3  # "cheese, butter, egg free" is a list; "cheese, egg free" may not be
# Inside a negated list: "no egg n nuts", "no egg nor nuts" exclude both.
_NEGATED_JOINERS = _RUN_JOINERS | {"nor"}
_NEGATIONS = frozenset({"no", "without", "not", "allergic", "neither"})
_MARKERS = frozenset({"free", "less"})
_VEG_WORDS = frozenset({"veg", "vegetarian"})
# "paneer less spicy" asks for milder food, not for no dairy.
_TASTE_WORDS = frozenset({"spicy", "spice", "oil", "oily", "sweet", "salt", "salty", "sugar"})
# Allergen aliases that are also dish words; see the module docstring.
_DISH_WORDS = frozenset(
    {"milk", "cheese", "butter", "ghee", "cream", "curd", "paneer", "yogurt", "yoghurt"}
)


@dataclass(frozen=True)
class QueryDiet:
    """What a query asks for beyond the saved profile, and its remaining food words."""

    veg_only: bool = False
    jain_only: bool = False
    exclude: tuple[Allergen, ...] = ()
    # Negated phrases that are not allergens ("no chicken"): reported, never applied.
    not_applied: tuple[str, ...] = ()
    words: tuple[str, ...] = ()

    def describe(self) -> str:
        parts: list[str] = []
        if self.veg_only:
            parts.append("vegetarian only")
        if self.jain_only:
            parts.append("Jain-friendly only")
        if self.exclude:
            parts.append(f"excluding {', '.join(a.replace('_', ' ') for a in self.exclude)}")
        return "; ".join(parts)


class _State(Enum):
    FOOD = auto()
    NEGATED = auto()
    ITEM = auto()
    JOINED = auto()


def _allergen(tokens: list[str], i: int) -> tuple[list[Allergen], int] | None:
    """Tracked tags named at tokens[i] ("tree nut", "nuts", "egg"), with the words used."""
    for length in (2, 1):
        if i + length <= len(tokens):
            term = " ".join(tokens[i : i + length])
            for candidate in (term, f"{term}s"):
                if tags := allergen_tags(candidate):
                    return tags, length
    return None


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
    return None


def _negation(tokens: list[str], i: int) -> int:
    """How many words the negation at tokens[i] uses ("allergic to" is two), or 0."""
    if tokens[i] not in _NEGATIONS:
        return 0
    return 2 if tokens[i] == "allergic" and tokens[i + 1 : i + 2] == ["to"] else 1


def _is_marker(tokens: list[str], i: int, terms: int) -> bool:
    """Whether tokens[i] marks the `terms` allergens before it as excluded."""
    if i >= len(tokens) or tokens[i] not in _MARKERS:
        return False
    after = tokens[i + 1] if i + 1 < len(tokens) else None
    # A single word before "less spicy" is food made milder; a list is not.
    return tokens[i] == "free" or after not in _TASTE_WORDS or terms > 1


def _is_dish_word(words: list[str]) -> bool:
    return len(words) == 1 and (words[0] in _DISH_WORDS or words[0][:-1] in _DISH_WORDS)


@dataclass(frozen=True)
class _Run:
    exclude: list[Allergen]
    food_words: list[str]
    end: int


def _marked_run(tokens: list[str], i: int) -> _Run | None:
    """Allergens from tokens[i] up to a marker, joined or adjacent, or None.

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
        return None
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
    return _Run(exclude, food, j + 1) if _is_marker(tokens, j, kept) else None


def _suffix_less(token: str) -> list[Allergen] | None:
    """Tags for "<allergen>less" written as one word ("eggless", "nutless")."""
    if len(token) > 4 and token.endswith("less") and (found := _allergen([token[:-4]], 0)):
        return found[0]
    return None


def parse_query_diet(query: str | None) -> QueryDiet:
    """Read diet and allergen words out of a search query (see the module docstring)."""
    tokens = _TOKEN.findall((query or "").lower())
    veg = jain = False
    exclude: set[Allergen] = set()
    not_applied: list[str] = []
    words: list[str] = []
    state, negation, i = _State.FOOD, "", 0
    while i < len(tokens):
        t = tokens[i]
        if state is not _State.FOOD:
            if t in _NEGATED_JOINERS:
                # A negation straight before a joiner negates nothing; the joiner is stray.
                state = _State.JOINED if state is not _State.NEGATED else _State.FOOD
                i += 1
            elif t in _CLAUSE_STARTS:
                state = _State.FOOD
            elif t in FILLER_WORDS:
                i += 1
            elif _negation(tokens, i) or t in _MARKERS:
                state = _State.FOOD  # ends the list; read again as an ordinary word
            elif diet := _diet(tokens, i):
                if state is _State.NEGATED:  # "not veg": no diet filter either way
                    i += diet[1]
                state = _State.FOOD
            elif state is _State.ITEM:
                state = _State.FOOD  # no joiner: the list is over
            elif found := _allergen(tokens, i):
                exclude.update(found[0])
                state, i = _State.ITEM, i + found[1]
            else:
                not_applied.append(f"{negation} {t}")
                state, i = _State.ITEM, i + 1
            continue

        if n := _negation(tokens, i):
            negation = " ".join(tokens[i : i + n])
            state, i = _State.NEGATED, i + n
        elif diet := _diet(tokens, i):
            kind, n = diet
            veg = veg or kind in ("veg", "vegan")
            jain = jain or kind == "jain"
            if kind == "vegan":
                exclude.update(("dairy", "egg"))
            i += n
        elif run := _marked_run(tokens, i):
            exclude.update(run.exclude)
            words += run.food_words
            i = run.end
        elif tags := _suffix_less(t):
            exclude.update(tags)
            i += 1
        else:
            standalone_marker = _is_marker(tokens, i, 0)
            if not (t in _JOINERS or t in FILLER_WORDS or standalone_marker):
                words.append(t)
            i += 1
    return QueryDiet(
        veg_only=veg,
        jain_only=jain,
        exclude=tuple(sorted(exclude)),
        not_applied=tuple(dict.fromkeys(not_applied)),
        words=tuple(words),
    )
