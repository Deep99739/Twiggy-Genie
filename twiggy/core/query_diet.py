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
  it starts a new clause ("no peanuts, I am vegetarian").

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
)
# ...nor past one of these, unless an allergen comes right after: "no egg or that peanut
# thing" is still one list.
_WEAK_CLAUSE_STARTS = frozenset(
    {"it", "is", "my", "get", "order", "want", "please", "just", "in", "that", "under", "within"}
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
_ALLERGY_WORDS = frozenset({"allergic", "allergy", "allergies", "intolerant", "intolerance"})
_NEGATIONS = _ALLERGY_WORDS | {
    *("no", "without", "not", "neither", "never", "cannot", "cant", "dont", "avoid", "avoiding"),
    *("exclude", "excluding", "except", "skip", "minus", "hate", "dislike"),
}
_MARKERS = frozenset({"free", "less"}) | _ALLERGY_WORDS  # "nut free", "I have a nut allergy"
# Between a negation and what it negates: "don't want anything with", "can't eat".
_NEGATED_FILLER = FILLER_WORDS | {
    *("to", "want", "wanting", "anything", "eat", "eating", "have", "having", "add", "adding"),
    *("include", "includes", "including", "contain", "contains", "containing", "put", "use"),
    *("take", "like", "is", "are", "am", "be", "it", "my", "in", "that", "do", "give", "order"),
    *("send", "show", "make", "bring", "traces", "trace", "all", "too", "much", "extra", "added"),
}
_MEAT = frozenset({"meat", "meats"})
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
    tokens = [t for t in _TOKEN.findall(item.lower()) if t not in _NEGATED_FILLER]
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
    return None


def _negation(tokens: list[str], i: int) -> int:
    """How many words the negation at tokens[i] uses ("allergic to" is two), or 0."""
    if tokens[i] not in _NEGATIONS:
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


def _ends_list(tokens: list[str], i: int) -> bool:
    """Whether tokens[i], after an item of a negated list, begins a new clause."""
    if tokens[i] in _CLAUSE_STARTS:
        return True
    return tokens[i] in _WEAK_CLAUSE_STARTS and _allergen(tokens, i + 1) is None


def _suffix_less(token: str) -> list[Allergen] | None:
    """Tags for "<allergen>less" written as one word ("eggless", "nutless")."""
    if len(token) > 4 and token.endswith("less") and (found := _allergen([token[:-4]], 0)):
        return found[0]
    return None


def parse_query_diet(query: str | None) -> QueryDiet:
    """Read diet and allergen words out of a search query (see the module docstring)."""
    tokens = _TOKEN.findall(spell_out_not(query or ""))
    veg = jain = False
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

    while i < len(tokens):
        t = tokens[i]
        if state is not _State.FOOD:
            if t in _NEGATED_JOINERS:
                # A negation straight before a joiner negates nothing; the joiner is stray.
                state = _State.JOINED if state is not _State.NEGATED else _State.FOOD
                i += 1
            elif state is _State.NEGATED and t in _NEGATED_FILLER:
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
        elif run := marked_run():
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
