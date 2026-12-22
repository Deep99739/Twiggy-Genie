"""The dataset files, and the dietary rules read straight from them.

These rules are written here on their own, not shared with the server's policy module: a
grader that used the server's code would agree with the server's mistakes.
"""

import json
from pathlib import Path
from typing import Any

DATASET_DIR = Path(__file__).resolve().parents[1] / "twiggy_genie_v1_Dataset"

# veg_type values each diet may eat. Jain food must also be marked jain_friendly.
_EATS: dict[str, frozenset[str]] = {
    "veg": frozenset({"veg"}),
    "jain": frozenset({"veg"}),
    "eggetarian": frozenset({"veg", "egg"}),
    "nonveg": frozenset({"veg", "egg", "nonveg"}),
}


class Dataset:
    def __init__(self, directory: Path = DATASET_DIR) -> None:
        self.dishes: dict[str, dict[str, Any]] = _by_id(directory / "dishes.json")
        self.restaurants: dict[str, dict[str, Any]] = _by_id(directory / "restaurants.json")

    def dish(self, dish_id: str) -> dict[str, Any]:
        return self.dishes[dish_id]

    def restaurant(self, restaurant_id: str) -> dict[str, Any]:
        return self.restaurants[restaurant_id]

    def diet_ok(self, dish: dict[str, Any], diet: str) -> bool:
        """Whether someone on `diet` may eat `dish`. ValueError for a diet with no rule."""
        if diet not in _EATS:
            raise ValueError(f"no rule for diet {diet!r}")
        if dish["veg_type"] not in _EATS[diet]:
            return False
        return diet != "jain" or dish["jain_friendly"] is True

    def has_allergen(self, dish: dict[str, Any], tag: str) -> bool:
        return tag in dish["allergens"]


def _by_id(path: Path) -> dict[str, dict[str, Any]]:
    return {row["id"]: row for row in json.loads(path.read_text(encoding="utf-8"))}
