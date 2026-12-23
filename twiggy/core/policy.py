"""Diet and allergen rules: normalising what users type, and deciding whether a dish fits.

`check_dish` fails closed: only the exact diet `nonveg` accepts any dish. A diet it does
not recognise (including none at all) blocks every dish, and a veg type it does not
recognise is blocked for every diet except `nonveg`.
"""

import re
from collections.abc import Iterable, Sequence
from typing import get_args

from twiggy.core.types import Allergen, BlockedReason, Diet

_DIETS: dict[str, Diet] = {diet: diet for diet in get_args(Diet)}
_DIET_ALIASES: dict[str, Diet] = {
    "vegetarian": "veg",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
    "non veg": "nonveg",
    "egg": "eggetarian",
    "eggitarian": "eggetarian",
}

_ALLERGENS: dict[str, list[Allergen]] = {tag: [tag] for tag in get_args(Allergen)}
_TREE_NUT: list[Allergen] = ["tree_nut"]
_PEANUT: list[Allergen] = ["peanut"]
_SHELLFISH: list[Allergen] = ["shellfish"]
_SOY: list[Allergen] = ["soy"]
_DAIRY: list[Allergen] = ["dairy"]
_GLUTEN: list[Allergen] = ["gluten"]

# Keys are folded (lower case, "-" and "_" as spaces, single spaces) and singular; plurals
# are found by `allergen_tags` stripping "ies", "es" or "s". A plural is listed only where the
# stripped form would be wrong or ambiguous.
_ALLERGEN_ALIASES: dict[str, list[Allergen]] = {
    "nut": ["tree_nut", "peanut"],
    "nuts": ["tree_nut", "peanut"],
    "tree nut": _TREE_NUT,
    "treenut": _TREE_NUT,
    "cashew": _TREE_NUT,
    "almond": _TREE_NUT,
    "walnut": _TREE_NUT,
    "pistachio": _TREE_NUT,
    "hazelnut": _TREE_NUT,
    "pecan": _TREE_NUT,
    "macadamia": _TREE_NUT,
    "cashew nut": _TREE_NUT,
    "pine nut": _TREE_NUT,
    "brazil nut": _TREE_NUT,
    "macadamia nut": _TREE_NUT,
    "groundnut": _PEANUT,
    "ground nut": _PEANUT,
    "crab": _SHELLFISH,
    "prawn": _SHELLFISH,
    "shrimp": _SHELLFISH,
    "lobster": _SHELLFISH,
    **dict.fromkeys(("oyster", "clam", "mussel", "scallop", "crayfish", "crawfish"), _SHELLFISH),
    "shell fish": _SHELLFISH,
    "seafood": _SHELLFISH,
    "sea food": _SHELLFISH,
    "soybean": _SOY,
    "soy bean": _SOY,
    "soya": _SOY,
    "soya bean": _SOY,
    "tofu": _SOY,
    "milk": _DAIRY,
    "lactose": _DAIRY,
    "dairy product": _DAIRY,
    "milk product": _DAIRY,
    "cheese": _DAIRY,
    "butter": _DAIRY,
    "ghee": _DAIRY,
    "cream": _DAIRY,
    "curd": _DAIRY,
    "yogurt": _DAIRY,
    "yoghurt": _DAIRY,
    "paneer": _DAIRY,
    "wheat": _GLUTEN,
    **dict.fromkeys(("barley", "rye", "semolina", "seitan"), _GLUTEN),
    **dict.fromkeys(("whey", "casein", "khoya", "mawa"), _DAIRY),
    **dict.fromkeys(("edamame", "miso", "tempeh"), _SOY),
    "coeliac": _GLUTEN,
    "celiac": _GLUTEN,
    "coeliac disease": _GLUTEN,
    "celiac disease": _GLUTEN,
    "maida": _GLUTEN,
    "atta": _GLUTEN,
    # Hindi and Hinglish names. Each only adds a tag; none can remove one.
    "jhinga": _SHELLFISH,
    "jheenga": _SHELLFISH,
    "jhinge": _SHELLFISH,
    "kekda": _SHELLFISH,
    "chingri": _SHELLFISH,
    "anda": ["egg"],
    "ande": ["egg"],
    "andey": ["egg"],
    "anday": ["egg"],
    "kaju": _TREE_NUT,
    "kaaju": _TREE_NUT,
    "badam": _TREE_NUT,
    "badaam": _TREE_NUT,
    "akhrot": _TREE_NUT,
    "pista": _TREE_NUT,
    "moongphali": _PEANUT,
    "moong phali": _PEANUT,
    "mungfali": _PEANUT,
    "moongfali": _PEANUT,
    "singdana": _PEANUT,
    "doodh": _DAIRY,
    "dahi": _DAIRY,
    "malai": _DAIRY,
    "makhan": _DAIRY,
    "makkhan": _DAIRY,
    "gehun": _GLUTEN,
    "gehu": _GLUTEN,
    "sooji": _GLUTEN,
    "suji": _GLUTEN,
    "rava": _GLUTEN,
    "rawa": _GLUTEN,
}

# Every name above, to find one inside a sentence (core/wording.py).
ALLERGEN_NAMES: frozenset[str] = frozenset(
    {*_ALLERGEN_ALIASES, *(tag.replace("_", " ") for tag in _ALLERGENS)}
)
# Names that also cover food the menu data does not track.
_ALSO_UNTRACKED = {"seafood": "fish", "sea food": "fish"}

# Veg types each restricted diet accepts. `nonveg` is handled separately: it accepts any.
_ALLOWED_VEG_TYPES: dict[str, frozenset[str]] = {
    "veg": frozenset({"veg"}),
    "jain": frozenset({"veg"}),
    "eggetarian": frozenset({"veg", "egg"}),
}
_DIET_LABELS: dict[str, str] = {
    "veg": "vegetarian",
    "jain": "Jain",
    "eggetarian": "eggetarian",
}


def _clean(value: str) -> str:
    return " ".join(value.split()).lower()


def _fold(value: str) -> str:
    """An allergen name as the alias table keys it: lower case, "-" and "_" read as
    spaces, runs of whitespace collapsed ("Tree_Nuts" and "tree-nuts" become "tree nuts")."""
    return _clean(value.replace("-", " ").replace("_", " "))


def normalize_diet(value: str) -> tuple[Diet, list[Allergen]] | None:
    """Map a diet name or alias to a diet plus the allergens it implies, or None."""
    key = _clean(value)
    if key == "vegan":
        return "veg", ["dairy", "egg"]
    diet = _DIETS.get(key) or _DIET_ALIASES.get(key)
    return (diet, []) if diet else None


def _lookup(key: str) -> list[Allergen] | None:
    return (
        _ALLERGENS.get(key) or _ALLERGENS.get(key.replace(" ", "_")) or _ALLERGEN_ALIASES.get(key)
    )


def allergen_tags(name: str) -> list[Allergen] | None:
    """Tracked tags for one allergen name as a whole, or None if it maps to nothing.

    The folded name is tried as written, then in singular form ("cashews", "crabs",
    "tree nuts", "groundnuts", "dairies"): without a trailing "ies" plus "y", without a
    trailing "es", then without a trailing "s". Exact: a phrase is never read word by
    word here, which is what the search-query parser needs ("cheese gluten" is no name).
    """
    key = _fold(name)
    if not key:
        return None
    candidates = [key]
    if key.endswith("ies"):
        candidates.append(f"{key[:-3]}y")
    if key.endswith("es"):
        candidates.append(key[:-2])
    if key.endswith("s"):
        candidates.append(key[:-1])
    for candidate in candidates:
        if candidate and (tags := _lookup(candidate)):
            return list(tags)
    return None


# Words that say how someone reacts, not what to; they are skipped when a phrase is read
# word by word ("peanut allergy", "lactose intolerance", "allergic to nuts").
_PHRASE_FILLER = frozenset(
    {
        *("allergy", "allergies", "allergic", "allergen", "allergens", "intolerance"),
        *("intolerant", "sensitivity", "sensitive", "to", "and", "or", "of", "with", "free"),
    }
)


def _phrase_tags(name: str) -> tuple[list[Allergen], bool] | None:
    """Tags for a multi-word name no whole-name lookup knows, read word by word.

    Two-word names are tried before single words ("tree nut allergy" is tree_nut, not
    "nut"). Returns the union of every tag found and whether a word other than filler was
    left unread, or None when no word maps. Any mapped word counts, so this fails closed:
    "peanut butter" is peanut and dairy.
    """
    words = _fold(name).split()
    if len(words) < 2:
        return None
    tags: set[Allergen] = set()
    unread = False
    i = 0
    while i < len(words):
        pair = allergen_tags(" ".join(words[i : i + 2])) if i + 1 < len(words) else None
        if pair:
            tags.update(pair)
            i += 2
            continue
        if found := allergen_tags(words[i]):
            tags.update(found)
        elif words[i] not in _PHRASE_FILLER:
            unread = True
        i += 1
    return (sorted(tags), unread) if tags else None


def _tags_for(name: str) -> tuple[list[Allergen], bool] | None:
    """Tags for a name, whole first and then word by word, with whether part of it was
    left unread; None when nothing in it is tracked."""
    if tags := allergen_tags(name):
        return tags, False
    return _phrase_tags(name)


# One string can hold a list: "peanut, milk", "nuts,dairy", "wheat/gluten", "egg & soy".
_LIST_SEPARATORS = re.compile(r"[,/&;]|\band\b", re.IGNORECASE)


def _read_name(name: str) -> tuple[list[Allergen], bool] | None:
    """Tags for one allergen string, split into its parts first if it holds a list.

    Every part is read; any part that maps adds its tags. Returns the tags and whether some
    part (other than filler) was left unread, or None when nothing in it is tracked. This
    fails closed: "peanut, sesame" is peanut, and is still reported as partly unread.
    """
    parts = [p for p in _LIST_SEPARATORS.split(name) if p.strip()]
    if len(parts) <= 1:  # one part, perhaps with a stray separator ("peanut,")
        return _tags_for(parts[0] if parts else name)
    tags: set[Allergen] = set()
    unread = False
    for part in parts:
        if found := _tags_for(part):
            tags.update(found[0])
            unread = unread or found[1]
        elif not set(_fold(part).split()) <= _PHRASE_FILLER:
            unread = True
    return (sorted(tags), unread) if tags else None


def _canonical_allergens(values: Iterable[str]) -> set[str]:
    """Tracked tags for every name, keeping untracked names as their cleaned string."""
    out: set[str] = set()
    for value in values:
        key = _fold(value)
        if key:
            found = _read_name(value)
            out.update(found[0] if found else [key])
    return out


def normalize_allergens(values: Iterable[str]) -> tuple[list[Allergen], list[str]]:
    """Split allergen names into tracked tags (sorted, unique) and untracked names.

    A name holding a list ("peanut, milk", "wheat/gluten") is split into its parts first.
    Each name or part is looked up whole, then word by word ("cashew nuts", "peanut
    allergy"). A name only partly understood ("sesame and peanut") gives its tags and also
    stays untracked, so the user is still warned about the rest. Untracked names keep their
    first-seen order, lower-cased and de-duplicated; the caller must warn that they
    cannot be checked.
    """
    tracked: set[Allergen] = set()
    untracked: list[str] = []
    for value in values:
        key = _clean(value)
        if not key:
            continue
        found = _read_name(value)
        if found:
            tracked.update(found[0])
        for name, other in _ALSO_UNTRACKED.items():
            if name in _fold(value) and other not in untracked:
                untracked.append(other)
        if (not found or found[1]) and key not in untracked:
            untracked.append(key)
    return sorted(tracked), untracked


def effective_allergens(
    allergens: Iterable[str], untracked: Iterable[str]
) -> tuple[list[Allergen], list[str]]:
    """A saved profile's allergens as today's alias table reads them.

    Stored tags and stored untracked names are normalised again together, so a name saved
    before it had an alias ("jhinga") or before lists were split ("peanut, milk") is checked
    now, with no data migration. Only adds: every stored tag maps to itself. What still maps
    to nothing stays untracked.
    """
    return normalize_allergens([*allergens, *untracked])


def _join(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _diet_reason(veg_type: str, jain_friendly: bool, diet: str | None) -> BlockedReason | None:
    if diet == "nonveg":
        return None
    allowed = _ALLOWED_VEG_TYPES.get(diet) if diet is not None else None
    if diet is None or allowed is None:
        return BlockedReason(code="diet_conflict", detail="Diet is not set or not recognised.")
    label = _DIET_LABELS[diet]
    if veg_type not in allowed:
        if veg_type == "egg":
            detail = f"Contains egg, which is not {label}."
        elif veg_type == "nonveg":
            detail = f"Contains meat or fish, which is not {label}."
        else:
            detail = f"Its veg type is unknown, so it cannot be treated as {label}."
        return BlockedReason(code="diet_conflict", detail=detail)
    if diet == "jain" and not jain_friendly:
        return BlockedReason(code="diet_conflict", detail="It is not marked Jain-friendly.")
    return None


def check_dish(
    *,
    veg_type: str,
    jain_friendly: bool,
    allergens: Sequence[str],
    diet: Diet | str | None,
    profile_allergens: Sequence[str],
) -> tuple[bool, list[BlockedReason]]:
    """Decide whether a dish fits a diet and allergen profile.

    `diet` should be a canonical `Diet`; anything else is blocked rather than trusted.
    Both allergen lists go through the same alias table before comparison.
    Returns `(compatible, reasons)`: a diet reason first if any, then a single
    `allergen_conflict` reason naming every shared tag.
    """
    reasons: list[BlockedReason] = []
    diet_reason = _diet_reason(_clean(veg_type), jain_friendly, diet)
    if diet_reason:
        reasons.append(diet_reason)

    conflicts = sorted(_canonical_allergens(allergens) & _canonical_allergens(profile_allergens))
    if conflicts:
        names = _join([tag.replace("_", " ") for tag in conflicts])
        reasons.append(
            BlockedReason(
                code="allergen_conflict",
                detail=f"Contains {names}, which you are allergic to.",
            )
        )
    return not reasons, reasons
