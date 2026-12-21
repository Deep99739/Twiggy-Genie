"""The weather in a city right now, as one word, for suggestions.

One Open-Meteo call (no key needed) for the city centroid's current temperature and
precipitation, cached per city in this process. The lookup is a nicety, never a
dependency: any error, a reading that makes no sense, or no answer within `timeout`
seconds gives `None`, and suggestions then go by the time of day alone. A failure is
remembered for a few minutes only, so a service that is down costs one timeout per city
per few minutes rather than one per request.

The cache runs on the `now` it is given, never the wall clock, so tests control it.
Set WEATHER_ENABLED=false to switch the network lookup off (tests and offline demos).
"""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx

from twiggy.config import get_settings
from twiggy.core.constants import CITY_CENTROIDS
from twiggy.core.types import City, LatLng

logger = logging.getLogger(__name__)

Weather = Literal["rainy", "hot", "cold", "pleasant"]

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
DEFAULT_TIMEOUT_SECONDS = 0.8
CACHE_TTL = timedelta(minutes=30)
FAILURE_TTL = timedelta(minutes=5)
RAINY_ABOVE_MM = 0.2
HOT_FROM_C = 32.0
COLD_TO_C = 18.0


@dataclass(frozen=True)
class Reading:
    temperature_c: float
    precipitation_mm: float


Fetch = Callable[[LatLng], Awaitable[Reading | None]]


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def parse_open_meteo(body: Any) -> Reading | None:
    """The reading in an Open-Meteo `current` answer, or None if it is not one."""
    current = body.get("current") if isinstance(body, dict) else None
    if not isinstance(current, dict):
        return None
    temperature = _number(current.get("temperature_2m"))
    precipitation = _number(current.get("precipitation"))
    if temperature is None or precipitation is None:
        return None
    return Reading(temperature_c=temperature, precipitation_mm=precipitation)


async def default_fetch(point: LatLng) -> Reading | None:
    """Current temperature and precipitation at `point` from Open-Meteo.

    None, without any request, when WEATHER_ENABLED is false.
    """
    if not get_settings().WEATHER_ENABLED:
        return None
    params = {
        "latitude": point.lat,
        "longitude": point.lng,
        "current": "temperature_2m,precipitation",
    }
    async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_SECONDS) as client:
        response = await client.get(OPEN_METEO_URL, params=params)
        response.raise_for_status()
        return parse_open_meteo(response.json())


def classify(reading: Reading) -> Weather:
    if reading.precipitation_mm > RAINY_ABOVE_MM:
        return "rainy"
    if reading.temperature_c >= HOT_FROM_C:
        return "hot"
    if reading.temperature_c <= COLD_TO_C:
        return "cold"
    return "pleasant"


@dataclass(frozen=True)
class _Cached:
    at: datetime
    weather: Weather | None

    def fresh(self, now: datetime) -> bool:
        ttl = CACHE_TTL if self.weather is not None else FAILURE_TTL
        return now - self.at < ttl


_cache: dict[City, _Cached] = {}


def clear_weather_cache() -> None:
    _cache.clear()


async def _lookup(city: City, fetch: Fetch, seconds: float) -> Weather | None:
    try:
        async with asyncio.timeout(seconds):
            reading = await fetch(CITY_CENTROIDS[city])
    except TimeoutError:
        logger.info("weather lookup for %s timed out", city)
        return None
    except Exception:
        logger.info("weather lookup for %s failed", city, exc_info=True)
        return None
    return classify(reading) if reading is not None else None


async def get_weather(
    city: City,
    now: datetime,
    *,
    fetch: Fetch = default_fetch,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,  # noqa: ASYNC109 (a bound, not a cancel scope)
) -> Weather | None:
    """The weather in `city` at `now`, or None if it cannot be had within `timeout`.

    A naive `now` is read as UTC, so naive and aware values can share the cache.
    """
    now = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    cached = _cache.get(city)
    if cached is not None and cached.fresh(now):
        return cached.weather
    weather = await _lookup(city, fetch, timeout)
    _cache[city] = _Cached(at=now, weather=weather)
    return weather
