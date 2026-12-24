"""Hinglish and misspelt food words, rewritten to the dataset's spelling before search.

`normalize_query` runs before the diet parser (`query_diet.parse_query_diet`) and speaks
its language: it tokenises the same way (lower-case words plus "," "&" "/" "+") and
returns the tokens joined by single spaces, so for plain English the parser reads exactly
what it read before. On the way it:

- maps spelling variants and Hindi food words to the dataset's spelling (`FOOD_SYNONYMS`:
  "biriyani" -> "biryani", "anda" -> "egg", "jhinga" -> "prawn");
- maps Hindi connectives to the parser's words ("bina" -> "without", "aur" -> "and",
  "ya" -> "or", "kam teekha" -> "less spicy");
- drops filler words (`FILLER`: "mujhe", "chahiye", "ek", "do"...). Search ignores
  quantity, and "do" ("two", or "please do") is a prefix of "dosa", so it must go. The
  intent parser never sees this text, so "do" still means two there;
- turns a trailing negation ("anda nahi", "anda nhi", "jhinga mat dalna", "anda ke bina",
  "jhinga se allergy") into the parser's leading one, moved to the end of the query so it
  cannot swallow the words that followed it: "anda ke bina biryani" -> "biryani without
  egg". "lekin", "par" and "magar" (but) end a clause; a negation never reaches past one;
- reads "allergy to peanut", which already leads, as "allergic to peanut" (both words are
  the negation, so "to" is never doubled);
- reads the list after a leading Hinglish negation ("bina anda jhinga") the same way, so
  adjacent allergens are all negated: "without egg + prawn".

A trailing negation covers the word before it, any words joined to it by "and", "or",
"n", "plus", "nor", "&", "/" or "+", and any allergen joined by a comma or written right
next to it. Adjacent items are joined with commas, so every one is negated: allergens are
excluded, other words are reported as not applied. Words before the list that are not
allergens stay search words ("chicken anda nahi" -> "chicken no egg"). With nothing
before it, a negation stays where it is and negates what follows ("nahi anda" -> "no egg").

Spelling help only ever finds more of what the profile already allows: every allergen and
diet check runs on dish tags, never on names.
"""

import re

from twiggy.core.policy import allergen_tags
from twiggy.core.query_diet import DISH_HEADS, spell_out_not

FOOD_SYNONYMS: dict[str, str] = {
    **dict.fromkeys(("biriyani", "briyani", "biryanee", "biriani", "biryaani"), "biryani"),
    **dict.fromkeys(("panner", "paner", "panir", "paneeer"), "paneer"),
    **dict.fromkeys(("dosai", "dosha", "dossa", "dosaa"), "dosa"),
    **dict.fromkeys(("chiken", "chikken", "chicken", "chikan", "murgh", "murg"), "chicken"),
    **dict.fromkeys(("jhinga", "jheenga", "jhinge", "jhingha"), "prawn"),
    **dict.fromkeys(("kekda", "kekra"), "crab"),
    **dict.fromkeys(("anda", "ande", "anday", "andey", "andaa"), "egg"),
    **dict.fromkeys(("machli", "machhli", "machi", "macchi", "machhi"), "fish"),
    **dict.fromkeys(("chawal", "chaawal", "chaval"), "rice"),
    **dict.fromkeys(("meetha", "mitha", "mithai", "sweets"), "dessert"),
    **dict.fromkeys(("roti", "chapati", "chapatti", "phulka"), "roti"),
    **dict.fromkeys(("kari", "curri"), "curry"),
    **dict.fromkeys(("gosht", "gosh"), "mutton"),
    **dict.fromkeys(("idly", "iddli"), "idli"),
    **dict.fromkeys(("sambhar",), "sambar"),
    **dict.fromkeys(("parantha", "prantha", "parotha"), "paratha"),
    **dict.fromkeys(("chhole", "cholle"), "chole"),
    **dict.fromkeys(("bhatura", "bhatoore"), "bhature"),
    **dict.fromkeys(("khichri", "khichadi", "khichdee"), "khichdi"),
    **dict.fromkeys(("szechuan", "schezuan", "sichuan"), "schezwan"),
    # "something sweet" is in _PHRASES: ten restaurants are called "Sweet ...".
    **dict.fromkeys(("poori", "pooris", "poories"), "puri"),
    # Allergen words, so "bina dahi" excludes dairy.
    "dahi": "curd",
    "doodh": "milk",
    **dict.fromkeys(("makhan", "makkhan"), "butter"),
    **dict.fromkeys(("moongphali", "mungfali", "moongfali"), "peanut"),
    "kaju": "cashew",
    "badam": "almond",
    **dict.fromkeys(("gehun", "gehu"), "wheat"),
}

FILLER: frozenset[str] = frozenset(
    {
        *("mujhe", "muje", "chahiye", "chahie", "chaiye", "chahiya", "do", "dedo", "de"),
        *("dena", "ek", "please", "plz", "pls", "wala", "wali", "wale", "kuch", "kuchh"),
        *("khana", "ke", "ki", "ka", "hai", "hain", "ho", "hoon", "hu", "mein", "me", "se"),
        *("bhi", "koi", "kar", "karo", "kardo", "mangwa", "mangwao", "mangao", "mangwado"),
        *("bhejo", "thoda", "zara", "bahut", "zyada", "jyada", "yaar", "bhai", "andar"),
        *("tak", "sirf", "abhi", "jo", "acha", "accha", "achha", "wo", "woh", "ye", "yeh"),
        *("dalna", "daalna", "dalo", "daalo", "dale", "daale", "lekin", "par", "magar"),
        *("khaane", "khaana", "khaani", "khaya", "mann", "man", "karta", "karti", "karne"),
        *("liye", "liy", "khani", "khane", "khilao", "khila", "lagi", "ekdum", "cheez", "cheezein"),
        *("achi", "acchi", "achhi", "ache", "acche", "achhe", "badhiya", "mast", "sab", "sabse"),
        *("btao", "bta", "btado", "krdo", "kr", "krna", "krde", "chlo", "chalo", "arey", "are"),
        *("h", "k", "bht", "bhut", "zor", "lgi", "lga", "pls", "mood", "mera", "meri", "mere"),
        *("batao", "bata", "batana", "dikhao", "dikha", "na"),
    }
)

# Fillers that end a clause ("biryani chahiye, anda nahi"): a trailing negation never
# reaches back past one of them.
_CLAUSE_END = frozenset(
    {"chahiye", "chahie", "chaiye", "chahiya", "do", "dedo", "de", "dena", "hai", "hain"}
    | {"ho", "hoon", "hu", "mangwa", "mangwao", "mangao", "mangwado", "bhejo", "kardo"}
    | {"dalna", "daalna", "dalo", "daalo", "dale", "daale", "lekin", "par", "magar"}
)

# Trailing negations: "anda nahi", "jhinga mat (dalna)".
_TRAILING_NO = frozenset({"nahi", "nahin", "nahii", "nhi", "nai", "mat"})

# Hindi connectives in the parser's words. "bina" is handled with the negations below.
_CONNECTIVES: dict[str, str] = {
    "aur": "and",
    "ya": "or",
    **dict.fromkeys(("teekha", "teekhi", "teekhe", "tikha", "tikhi", "theekha"), "spicy"),
    **dict.fromkeys(("chatpata", "chatpati", "chatpate", "chatpatta", "chatpatti"), "spicy"),
    **dict.fromkeys(("masaledar", "masaledaar", "mirchidar", "spicey"), "spicy"),
    **dict.fromkeys(("halka", "halki", "halke"), "light"),
    "nashta": "breakfast",
    **dict.fromkeys(("shakahari", "shaakahari"), "vegetarian"),
    **dict.fromkeys(("mansahari", "maansahari"), "nonveg"),
}

_DIETS = frozenset(
    {"veg", "vegetarian", "vegan", "jain", "eggetarian", "nonveg", "non", "pure", "shuddh"}
)
_MEATS = frozenset({"meat", "chicken", "mutton", "fish", "lamb", "beef", "pork"})
_HOT = ("teekha", "teekhi", "tikha", "chatpata", "chatpati", "masaledar")
_VERY = ("bahut", "bohot", "bohat", "zyada", "jyada", "ekdum", "khoob")
# "kam teekha" = less spicy. Two-word phrases, read before single words.
_PHRASES: dict[tuple[str, str], tuple[str, ...]] = (
    {("kam", w): ("less", "spicy") for w in (*_HOT, "spicy", "mirch", "mirchi")}
    | {(v, w): ("very", "spicy") for v in _VERY for w in (*_HOT, "spicy")}
    | {("bina", w): ("mild",) for w in ("mirch", "mirchi", "teekha", "masala")}
    | {(w, "sweet"): ("dessert",) for w in ("something", "anything", "some", "kuch", "little")}
    | {("sweet", w): ("dessert",) for w in ("dish", "dishes", "tooth", "treat", "treats")}
    | {("sweet", w): ("dessert",) for w in ("dessert", "desserts")}
)

_TOKEN = re.compile(r"[a-z0-9]+|[,&/+;]")
_SENTENCE_END = re.compile(r"[.;!?]+(?=\s|$)")
_PUNCTUATION = frozenset({",", "&", "/", "+", ";"})
# Joiners that make an explicit list; a comma joins allergens only (see the docstring).
_LIST_JOINERS = frozenset({"&", "/", "+", "and", "or", "n", "plus", "nor"})
_NEGATIONS = frozenset({"no", "not", "without", "allergic", "neither", "to"})
_MARKERS = frozenset({"free", "less"})


class _Trailing:
    """A trailing negation ("nahi"), not yet moved in front of what it negates."""

    def __init__(self, *words: str) -> None:
        self.words = words


class _Leading:
    """A leading Hinglish negation ("bina anda"), before the list it negates is read."""

    def __init__(self, *words: str) -> None:
        self.words = words


class _Stop:
    """A dropped clause-ending filler: a trailing negation never reaches past it."""


_STOP = _Stop()
type _Token = str | _Trailing | _Leading | _Stop


def _refusal_goes_on(tokens: list[str], i: int) -> bool:
    """Whether tokens[i], after "bina mirchi", joins one more thing to leave out to it: "ya
    gosht", ", moongfali". Not a diet ("aur veg thali"), another refusal (", eggless cake"), or,
    after a comma, the dish itself (", chicken biryani")."""
    if i + 1 >= len(tokens) or tokens[i] not in _LIST_JOINERS | {",", "aur", "ya"}:
        return False
    item = FOOD_SYNONYMS.get(tokens[i + 1]) or _CONNECTIVES.get(tokens[i + 1]) or tokens[i + 1]
    after = tokens[i + 2] if i + 2 < len(tokens) else ""
    refused = item in _NEGATIONS | _TRAILING_NO | {"bina", "avoid"}
    if item in _DIETS or refused or item.endswith(("less", "free")) or after in _MARKERS:
        return False
    if after.removesuffix("s") in DISH_HEADS or item.removesuffix("s") in DISH_HEADS:
        return False
    return tokens[i] != "," or _is_allergen([item]) or item in _MEATS


def _read(tokens: list[str]) -> list[_Token]:
    """Phrases, synonyms, connectives and negations; fillers dropped or kept as stops."""
    out: list[_Token] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        after = tokens[i + 1] if i + 1 < len(tokens) else None
        if after is not None and (phrase := _PHRASES.get((t, after))):
            out += phrase
            i += 2
            if t == "bina" and _refusal_goes_on(tokens, i):
                out.append(_Leading("without"))  # "bina mirchi ya gosht"
                i += 1
            continue
        if t in ("ke", "ki", "ka") and after == "bina":
            out.append(_Trailing("without"))
            i += 2
            continue
        if t == "se" and after in ("allergy", "allergies", "allergic"):
            out.append(_Trailing("allergic", "to"))
            i += 2
            continue
        if t in ("allergy", "allergies") and after == "to":
            # "allergy to peanut" leads, like "allergic to": both words are the negation.
            out += ["allergic", "to"]
            i += 2
            continue
        if t in _TRAILING_NO or (t == "na" and _na_negates(out, after)):
            out.append(_Trailing("no"))
        elif t in ("allergy", "allergies"):
            out.append(_Trailing("allergic", "to"))
        elif t == "bina":
            # "bina anda" leads; "anda bina" (then only fillers, a comma or the end) trails.
            rest = [w for w in tokens[i + 1 :] if w not in FILLER]
            leads = rest and rest[0] not in _PUNCTUATION
            out.append(_Leading("without") if leads else _Trailing("without"))
        elif t in _CLAUSE_END:
            out.append(_STOP)
        elif t not in FILLER:
            out.append(FOOD_SYNONYMS.get(t) or _CONNECTIVES.get(t) or t)
        i += 1
    return out


def _is_allergen(words: list[str]) -> bool:
    return allergen_tags(" ".join(words)) is not None


def _na_negates(before: list["_Token"], after: str | None) -> bool:
    """Whether "na" is "no" here, not the tag particle ("dal makhani na yaar").

    Only right after an allergen word ("anda na", "tree nut na") or before a clause-end
    verb ("anda na dalna"); anywhere else it is filler.
    """
    if after in _CLAUSE_END:
        return True
    last = [w for w in before[-2:] if isinstance(w, str)]
    return (
        bool(last)
        and isinstance(before[-1], str)
        and (_is_allergen(last[-1:]) or (len(last) == 2 and _is_allergen(last)))
    )


def _item(words: list[_Token], end: int) -> tuple[int, bool] | None:
    """The item ending just before `end`: (its start, whether it is an allergen)."""
    if end < 1:
        return None
    last = words[end - 1]
    if not isinstance(last, str) or last in _PUNCTUATION | _LIST_JOINERS | _NEGATIONS | _MARKERS:
        return None
    pair = [w for w in words[end - 2 : end] if isinstance(w, str)]
    if len(pair) == 2 and _is_allergen(pair):  # "tree nut", "shell fish"
        return end - 2, True
    return end - 1, _is_allergen([last])


def _negated_list(words: list[_Token]) -> list[list[str]] | None:
    """The trailing list a trailing negation covers, removed from `words`, or None.

    Returned as items, each with the joiner that came after it (none for the last).
    """
    found = _item(words, len(words))
    if found is None:
        return None
    start = found[0]
    items: list[list[str]] = [[str(w) for w in words[start:]]]
    while start > 0:
        before = words[start - 1]
        if isinstance(before, str) and before in _LIST_JOINERS | {","}:
            prev = _item(words, start - 1)
            if prev is None or (before == "," and not prev[1]):
                break
            items.insert(0, [*(str(w) for w in words[prev[0] : start - 1]), before])
            start = prev[0]
        elif (prev := _item(words, start)) is not None and prev[1]:
            items.insert(0, [*(str(w) for w in words[prev[0] : start]), ","])
            start = prev[0]
        else:
            break
    del words[start:]
    return items


def _item_at(tokens: list[_Token], i: int) -> tuple[int, bool] | None:
    """The item starting at tokens[i]: (its length, whether it is an allergen), or None."""
    first = tokens[i]
    if not isinstance(first, str) or first in _PUNCTUATION | _LIST_JOINERS | _NEGATIONS:
        return None
    if first in _MARKERS:
        return None
    pair = [w for w in tokens[i : i + 2] if isinstance(w, str)]
    if len(pair) == 2 and _is_allergen(pair):  # "tree nut", "shell fish"
        return 2, True
    return 1, _is_allergen([first])


def _expand_leading(tokens: list[_Token]) -> list[_Token]:
    """Each leading Hinglish negation, with its list read the way a trailing one is.

    The list goes on across joiners, and across an adjacent allergen, which gets a "+"
    so the parser negates it too: "bina anda jhinga" -> "without egg + prawn". It ends at
    the first adjacent word that is not an allergen, which stays a search word ("bina anda
    biryani"). English negations are never marked, so the parser reads them unchanged.
    """
    out: list[_Token] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not isinstance(token, _Leading):
            out.append(token)
            continue
        out += token.words
        joined = True  # right after the negation or a joiner, any item belongs to the list
        while i < len(tokens):
            t = tokens[i]
            if isinstance(t, str) and t in _LIST_JOINERS | {","}:
                out.append(t)
                i += 1
                joined = True
                continue
            found = _item_at(tokens, i)
            if found is None:
                break
            size, allergen = found
            if not joined:
                if not allergen:
                    break
                out.append("+")  # not a comma, after which a dish may start
            out += tokens[i : i + size]
            i += size
            joined = False
    return out


def normalize_query(text: str) -> str:
    """The query in the dataset's spelling and the diet parser's words (see the docstring)."""
    out: list[_Token] = []
    moved: list[str] = []
    for token in _read(_TOKEN.findall(_SENTENCE_END.sub(" ; ", spell_out_not(text)))):
        if not isinstance(token, _Trailing):
            out.append(token)
        elif (items := _negated_list(out)) is not None:
            moved += [*token.words, *(w for item in items for w in item)]
        else:
            out.append(_Leading(*token.words))  # nothing before it: it negates what follows
    words = [w for w in _expand_leading(out) if isinstance(w, str)] + moved
    while words and words[0] in _PUNCTUATION:
        words.pop(0)
    while words and words[-1] in _PUNCTUATION:
        words.pop()
    return " ".join(words)
