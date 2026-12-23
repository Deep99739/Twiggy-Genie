"""What each allergen named in a sentence is there for: to be eaten, or to be left out.

A list of ways to say "leave it out" is never complete, so this starts from the menu instead.
No dish is named after dairy, gluten, soy or nuts, so whoever mentions one means to avoid it,
in whatever words. A few allergens do name dishes ("egg biryani", "prawn curry", "paneer"), and
for those the words around them decide:

- next to the rest of a dish's name, it is the dish that is wanted ("no nuts, get me butter
  chicken"), unless a negation stands right before it ("no egg biryani");
- on its own it is food, unless its own part of the sentence speaks of avoiding or of a
  reaction, or another part does and names nothing else ("prawns, I get hives").

`read_mentions` leaves alone what the parser (`query_diet`) reads by itself: "no egg", "nut free",
"allergic to milk and soy". What is wanted it marks, so that no list swallows it, and what is
to be left out it takes from the sentence and returns.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from twiggy.core.lexicon import FOOD_SYNONYMS
from twiggy.core.policy import allergen_tags
from twiggy.core.query_diet import DISH_HEADS, NEGATED_FILLER, NEGATIONS, WANTED
from twiggy.core.types import Allergen

# The allergens a dish on the menu is named by (tested against the dataset), and dairy that
# people do ask for by name.
IN_DISH_NAMES = frozenset({"egg", "peanut", "prawn", "crab", "paneer", "butter", "rava"})
_ASKED_FOR = IN_DISH_NAMES | {
    "cheese",
    "cream",
    "milk",
    "curd",
    "ghee",
    "yogurt",
    "yoghurt",
    "malai",
}
_ASKED_FOR |= {"tofu", "seafood", "shrimp", "lobster"}
_AFTER_IN_NAME = DISH_HEADS | {"fried", "chicken", "butter", "bhurji", "shake", "cream"}
_BEFORE_IN_NAME = frozenset(
    {"chilli", "chili", "kadai", "kadhai", "ice", "shahi", "palak", "matar"}
)
# The pairs the menu has, each with the word that follows; any other ("egg curry") is taken for a
# dish only where nothing is being avoided.
LONGEST_LIST = 40  # words from a negation to the last thing it covers
_ON_MENU = {
    "egg": frozenset({"biryani", "fried"}),
    "peanut": frozenset({"chikki"}),
    "prawn": frozenset({"curry"}),
    "crab": frozenset({"masala"}),
    "paneer": frozenset({"biryani", "butter", "tikka"}),
    "butter": frozenset({"chicken", "masala"}),
    "rava": frozenset({"upma"}),
}
_BREAK = frozenset({",", ";"})
_JOINERS = frozenset({",", "&", "/", "+", "and", "or", "n", "plus", "nor", "aur", "ya"})
_BEFORE_WANTED = frozenset(
    {"with", "extra", "more", "some", "love", "like", "craving", "want", "double"}
)
# Said after what is negated.
_MARKS_BEFORE = frozenset(
    {"free", "less", "allergy", "allergies", "intolerance", "intolerant", "nahi", "nahin", "nhi"}
    | {"nahii", "nai", "mat", "na", "bina", "allergic"}
)
_CLAUSE_WORDS = frozenset({"but", "so", "because", "then", "lekin", "par", "magar", "while"})
# A part of a sentence with one of these is about not having something.
_AVOIDING = re.compile(
    r"\b(?:allerg\w*|intoler\w*|anaphyla\w*|epipen|react\w*|sensitiv\w*|hives|rash(?:es)?|itch\w*"
    r"|swell\w*|swollen|throat|breathe|vomit\w*|sick(?!\s+of)|ill|unwell|kill(?:s|ed)?|er|hospital"
    r"|poison\w*|dangerous|deadly|deathly|afraid|scared|fear|avoid\w*|exclud\w*|except|without"
    r"|other\s+than|apart\s+from|aside\s+from|alawa|given\s+up|gave\s+up|giving\s+up|quit"
    r"|stopped|stop|cut(?:ting)?\s+out|off|forbid\w*|banned|restrict\w*|taboo|religion|fasting"
    r"|suit|agree|along|safe|skip|remove|removed|filter|minus|sans|never|no|not|none|nothing"
    r"|nowhere|cannot|cant|dont|hate|dislike|bad|worst|upset\w*|trouble|problem|issue|issues"
    r"|starve|than\s+eat|neither|nor|zero|thing|condition|die|dies|died|death|dead|scratch|lose|(?:have|has|got|must)\s+(?:to\s+)?go|dikkat|problem|takleef|mana|bach\w*|nahi|nahin|bina|mat|sooj\w*|false)\b"
    r"|n['\u2019]t\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.;!?]+(?=\s|$)")
_TOKEN = re.compile(r"[A-Za-z0-9\u0900-\u097F_]+(?:['\u2019][A-Za-z]+)?|[,;&/+]")


@dataclass(frozen=True)
class Mentions:
    text: str  # the sentence, with what is wanted marked and what is not taken out
    avoid: frozenset[Allergen]


@dataclass(frozen=True)
class _Mention:
    start: int  # tokens
    end: int
    tags: tuple[Allergen, ...]
    name: str  # singular


def _find(tokens: Sequence[str]) -> list[_Mention]:
    found: list[_Mention] = []
    i = 0
    while i < len(tokens):
        for length in (2, 1):
            words = [t.lower().replace("_", " ") for t in tokens[i : i + length]]
            name = " ".join(words)
            if len(words) == length and (tags := allergen_tags(name)):
                known = FOOD_SYNONYMS.get(name) or name
                single = known.removesuffix("s")
                name = single if allergen_tags(single) else known
                found.append(_Mention(i, i + length, tuple(tags), name))
                i += length
                break
        else:
            i += 1
    return found


def _clauses(tokens: Sequence[str]) -> list[int]:
    """The clause each token is in."""
    out: list[int] = []
    n = 0
    for i, token in enumerate(tokens):
        t = token.lower()
        starts = t in _CLAUSE_WORDS or (
            t in ("and", "i")
            and i
            and tokens[i - 1].lower() not in _BREAK | {"and", "but", "so"}
            and (t == "i" or (i + 1 < len(tokens) and tokens[i + 1].lower() in _NEW_REQUEST))
        )
        if starts:
            n += 1
        out.append(n)
        if t in _BREAK:
            n += 1
    return out


_NEW_REQUEST = frozenset(
    {
        "i",
        "we",
        "get",
        "give",
        "bring",
        "send",
        "order",
        "want",
        "need",
        "a",
        "an",
        "some",
        "please",
    }
)


def _negated_by_parser(tokens: Sequence[str], m: _Mention, taken: set[int]) -> bool:
    """Whether the parser reaches the mention by itself: a negation leads to it, or a marker
    follows it, with nothing between but other allergens, joiners and filler."""
    i = m.start - 1
    while i >= max(0, m.start - LONGEST_LIST):
        t = tokens[i].lower().removesuffix("'t").removesuffix("\u2019t")
        if t in NEGATIONS | {"bina"} or tokens[i].lower().endswith(("n't", "n\u2019t")):
            return True
        if t == ";":
            break
        if i not in taken and t not in _JOINERS | NEGATED_FILLER:
            break
        i -= 1
    j = m.end
    while j < min(len(tokens), m.end + LONGEST_LIST) and (
        j in taken or tokens[j].lower() in _JOINERS | {"ke", "ki", "ka", "se"}
    ):
        j += 1
    return j < len(tokens) and tokens[j].lower() in _MARKS_BEFORE


def _in_dish_name(tokens: Sequence[str], m: _Mention) -> bool:
    after = tokens[m.end].lower().removesuffix("s") if m.end < len(tokens) else ""
    before = tokens[m.start - 1].lower() if m.start else ""
    if m.name not in _ASKED_FOR:
        return False
    return after in _AFTER_IN_NAME or before in _BEFORE_IN_NAME


def _negated_directly(tokens: Sequence[str], m: _Mention) -> bool:
    """ "No egg biryani", "without any egg biryani", "no nuts and egg biryani"."""
    i = m.start - 1
    while i >= 0 and tokens[i].lower() in {"any", "the", "a", "and", "or", "to", "eat", "of"}:
        i -= 1
        if i >= 0 and tokens[i + 1].lower() in {"and", "or"}:
            before = " ".join(t.lower() for t in tokens[i : i + 1])
            if allergen_tags(before) is None:
                return False
            i -= 1
    if i < 0:
        return False
    t = tokens[i].lower()
    return t in (NEGATIONS - {"skip", "except"}) | {"bina"} or t.endswith(("n't", "n\u2019t"))


def read_mentions(text: str) -> Mentions:
    tokens = _TOKEN.findall(_SENTENCE_END.sub(" ; ", text))
    mentions = _find(tokens)
    if not mentions:
        return Mentions(text, frozenset())
    clause = _clauses(tokens)
    taken = {i for m in mentions for i in range(m.start, m.end)}
    # What each clause says apart from the allergens in it.
    said: dict[int, list[str]] = {}
    for i, token in enumerate(tokens):
        if i not in taken:
            said.setdefault(clause[i], []).append(token)
    avoiding = {n for n, words in said.items() if _AVOIDING.search(" ".join(words))}
    named_in = {clause[m.start] for m in mentions}
    wanted: set[int] = set()
    avoid: set[Allergen] = set()
    gone: set[int] = set()
    for m in mentions:
        here = clause[m.start]
        after = tokens[m.end].lower().removesuffix("s") if m.end < len(tokens) else ""
        before = tokens[m.start - 1].lower() if m.start else ""
        on_menu = after in _ON_MENU.get(m.name, ()) or (
            m.name == "paneer" and before in _BEFORE_IN_NAME
        )
        in_name = on_menu or (_in_dish_name(tokens, m) and here not in avoiding)
        if m.name == "paneer" and before == "," and after in ("please", "pls", "plz"):
            in_name = True  # "no nuts, paneer please"
        if in_name and not _negated_directly(tokens, m):
            wanted.add(m.start)
            continue
        if _negated_by_parser(tokens, m, taken):
            continue
        # Another part of the sentence that speaks of avoiding, and names nothing itself.
        about_this = any(n not in named_in and abs(n - here) <= 2 for n in avoiding)
        if before in ("extra", "more", "double") and here not in avoiding and not about_this:
            gone.update(range(m.start, m.end))  # a topping, not the dish
            continue
        as_food = m.name in _ASKED_FOR or (before in _BEFORE_WANTED and not avoiding)
        if as_food and here not in avoiding and not about_this:
            wanted.add(m.start)
            continue
        avoid.update(m.tags)
        gone.update(range(m.start, m.end))
    out: list[str] = []
    for i, token in enumerate(tokens):
        if i in gone:
            out.append(";")  # "allergic to" before it must not reach past it
            continue
        name = token.lower()
        out.append(WANTED + (FOOD_SYNONYMS.get(name) or name) if i in wanted else token)
    return Mentions(" ".join(out), frozenset(avoid))
