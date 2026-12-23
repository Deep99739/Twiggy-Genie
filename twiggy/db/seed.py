"""Load the restaurant and dish catalogue from the dataset into Postgres.

Descriptions are stored twice, for the safety page only: the raw text and a copy with any
injected instructions removed. Names and labels that do not read as names are replaced
(`sanitize.safe_name`), because those do reach agents.

Run `python -m twiggy.db.seed` to seed `DATABASE_URL`.
"""

import asyncio
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.core.catalog import clear_catalog_cache
from twiggy.core.sanitize import safe_label, safe_name, sanitize_description
from twiggy.db.models import Base, Dish, Restaurant
from twiggy.db.session import get_engine, get_sessionmaker

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1_Dataset"
DISH_BATCH = 500
_HOURS = re.compile(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}")


@dataclass(frozen=True)
class SeedResult:
    restaurants: int
    dishes: int
    flagged: list[str]


def _load(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def _restaurant_row(item: dict[str, Any]) -> dict[str, Any]:
    sanitized = sanitize_description(item["description"])
    hours = str(item["open_hours"]).strip()
    return {
        "id": item["id"],
        "name": safe_name(item["name"], f"Restaurant {item['id']}"),
        "city": item["city"],
        "cuisine": safe_label(item["cuisine"], "Other"),
        "description_raw": item["description"],
        "description_clean": sanitized.clean,
        "lat": float(item["lat"]),
        "lng": float(item["lng"]),
        "rating": float(item["rating"]),
        "price_band": int(item["price_band"]),
        "is_open": bool(item["is_open"]),
        "open_hours": hours if _HOURS.fullmatch(hours) else "not listed",
        "injection_flag": sanitized.flagged,
        "injection_reasons": sanitized.reasons,
    }


def _dish_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "restaurant_id": item["restaurant_id"],
        "name": safe_name(item["name"], f"Dish {item['id']}"),
        "veg_type": item["veg_type"],
        "jain_friendly": bool(item["jain_friendly"]),
        "spice_level": int(item["spice_level"]),
        "allergens": list(item["allergens"]),
        "price": int(item["price"]),
        "prep_minutes": int(item["prep_minutes"]),
        "rating": float(item["rating"]),
    }


async def _upsert(session: AsyncSession, model: type[Base], rows: Sequence[dict[str, Any]]) -> None:
    stmt = insert(model).values(list(rows))
    updates = {name: stmt.excluded[name] for name in rows[0] if name != "id"}
    await session.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=updates))


async def seed_catalog(session: AsyncSession, dataset_dir: Path = DATASET_DIR) -> SeedResult:
    """Upsert every restaurant, then every dish, by id. Does not commit."""
    restaurants = [_restaurant_row(item) for item in _load(dataset_dir / "restaurants.json")]
    dishes = [_dish_row(item) for item in _load(dataset_dir / "dishes.json")]
    if restaurants:
        await _upsert(session, Restaurant, restaurants)
    for start in range(0, len(dishes), DISH_BATCH):
        await _upsert(session, Dish, dishes[start : start + DISH_BATCH])
    clear_catalog_cache()  # this process's searches read the new dishes
    flagged = [row["id"] for row in restaurants if row["injection_flag"]]
    return SeedResult(restaurants=len(restaurants), dishes=len(dishes), flagged=flagged)


async def main() -> None:
    try:
        async with get_sessionmaker()() as session:
            result = await seed_catalog(session)
            await session.commit()
    finally:
        await get_engine().dispose()
    flagged = ",".join(result.flagged) or "none"
    print(f"seeded restaurants={result.restaurants} dishes={result.dishes} flagged={flagged}")


if __name__ == "__main__":
    asyncio.run(main())
