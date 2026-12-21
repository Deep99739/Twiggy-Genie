"""Diet and allergen rules: normalising what users type, and deciding whether a dish fits.

`check_dish` fails closed: only the exact diet `nonveg` accepts any dish. A diet it does
not recognise (including none at all) blocks every dish, and a veg type it does not
recognise is blocked for every diet except `nonveg`.
"""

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
_ALLERGEN_ALIASES: dict[str, list[Allergen]] = {
    "peanuts": ["peanut"],
    "groundnut": ["peanut"],
    "nuts": ["tree_nut", "peanut"],
    "tree nuts": ["tree_nut"],
    "treenut": ["tree_nut"],
    "cashew": ["tree_nut"],
    "almond": ["tree_nut"],
    "milk": ["dairy"],
    "lactose": ["dairy"],
    "paneer": ["dairy"],
    "wheat": ["gluten"],
    "eggs": ["egg"],
    "soya": ["soy"],
    "prawn": ["shellfish"],
    "prawns": ["shellfish"],
    "shrimp": ["shellfish"],
    "crab": ["shellfish"],
    "seafood": ["shellfish"],
}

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


def normalize_diet(value: str) -> tuple[Diet, list[Allergen]] | None:
    """Map a diet name or alias to a diet plus the allergens it implies, or None."""
    key = _clean(value)
    if key == "vegan":
        return "veg", ["dairy", "egg"]
    diet = _DIETS.get(key) or _DIET_ALIASES.get(key)
    return (diet, []) if diet else None


def _allergen_tags(key: str) -> list[Allergen] | None:
    """Tracked tags for a cleaned allergen name, or None if it maps to nothing."""
    return (
        _ALLERGENS.get(key) or _ALLERGENS.get(key.replace(" ", "_")) or _ALLERGEN_ALIASES.get(key)
    )


def _canonical_allergens(values: Iterable[str]) -> set[str]:
    """Tracked tags for every name, keeping untracked names as their cleaned string."""
    out: set[str] = set()
    for value in values:
        key = _clean(value)
        if key:
            out.update(_allergen_tags(key) or [key])
    return out


def normalize_allergens(values: Iterable[str]) -> tuple[list[Allergen], list[str]]:
    """Split allergen names into tracked tags (sorted, unique) and untracked names.

    Untracked names keep their first-seen order, lower-cased and de-duplicated; the
    caller must warn that they cannot be checked.
    """
    tracked: set[Allergen] = set()
    untracked: list[str] = []
    for value in values:
        key = _clean(value)
        if not key:
            continue
        tags = _allergen_tags(key)
        if tags:
            tracked.update(tags)
        elif key not in untracked:
            untracked.append(key)
    return sorted(tracked), untracked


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
