"""The weather lookup: mapping, the timeout, the per-city cache and the off switch.

Every test uses a fake fetcher; none of them reaches Open-Meteo.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta

import pytest

from twiggy.config import get_settings
from twiggy.core.constants import CITY_CENTROIDS
from twiggy.core.types import LatLng
from twiggy.core.weather import (
    Reading,
    clear_weather_cache,
    default_fetch,
    get_weather,
    parse_open_meteo,
)

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=31)

Fetch = Callable[[LatLng], Awaitable[Reading | None]]


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    clear_weather_cache()
    yield
    clear_weather_cache()


class Fake:
    """A fetcher that answers a fixed reading and records each point it was asked for."""

    def __init__(self, temp: float, rain: float) -> None:
        self.reading = Reading(temperature_c=temp, precipitation_mm=rain)
        self.calls: list[LatLng] = []

    async def __call__(self, point: LatLng) -> Reading | None:
        self.calls.append(point)
        return self.reading


def fake(temp: float, rain: float) -> Fake:
    return Fake(temp, rain)


async def hangs_forever(point: LatLng) -> Reading | None:
    await asyncio.Event().wait()
    return None


async def breaks(point: LatLng) -> Reading | None:
    raise RuntimeError("weather service down")


async def answers_none(point: LatLng) -> Reading | None:
    return None


async def test_weather_mapping():
    assert await get_weather("Mumbai", NOW, fetch=fake(temp=29, rain=4.0)) == "rainy"
    assert await get_weather("Delhi", NOW, fetch=fake(temp=36, rain=0)) == "hot"
    assert await get_weather("Delhi", LATER, fetch=fake(temp=12, rain=0)) == "cold"
    assert await get_weather("Pune", NOW, fetch=fake(temp=25, rain=0)) == "pleasant"


@pytest.mark.parametrize(
    ("temp", "rain", "weather"),
    [
        (25, 0.2, "pleasant"),  # rain must be above 0.2 mm
        (25, 0.21, "rainy"),
        (40, 1.0, "rainy"),  # rain wins over heat
        (32, 0, "hot"),
        (31.9, 0, "pleasant"),
        (18, 0, "cold"),
        (18.1, 0, "pleasant"),
    ],
)
async def test_weather_thresholds(temp: float, rain: float, weather: str):
    assert await get_weather("Chennai", NOW, fetch=fake(temp=temp, rain=rain)) == weather


async def test_the_fetch_is_for_the_city_centroid():
    f = fake(temp=25, rain=0)
    await get_weather("Hyderabad", NOW, fetch=f)
    assert f.calls == [CITY_CENTROIDS["Hyderabad"]]


async def test_weather_failure_is_none_and_fast():  # Review Focus 2
    t0 = time.perf_counter()
    assert await get_weather("Pune", NOW, fetch=hangs_forever) is None
    assert time.perf_counter() - t0 < 1.0


async def test_the_timeout_is_the_one_given():
    t0 = time.perf_counter()
    assert await get_weather("Pune", NOW, fetch=hangs_forever, timeout=0.05) is None
    assert time.perf_counter() - t0 < 0.5


@pytest.mark.parametrize("fetch", [breaks, answers_none])
async def test_an_error_or_no_reading_is_none(fetch: Fetch):
    assert await get_weather("Pune", NOW, fetch=fetch) is None


async def test_weather_is_cached_for_thirty_minutes():
    f = fake(temp=36, rain=0)
    assert await get_weather("Delhi", NOW, fetch=f) == "hot"
    assert await get_weather("Delhi", NOW + timedelta(minutes=29), fetch=f) == "hot"
    assert len(f.calls) == 1
    f.reading = Reading(temperature_c=12, precipitation_mm=0)
    assert await get_weather("Delhi", LATER, fetch=f) == "cold"
    assert len(f.calls) == 2


async def test_the_cache_is_per_city():
    f = fake(temp=25, rain=0)
    await get_weather("Delhi", NOW, fetch=f)
    await get_weather("Mumbai", NOW, fetch=f)
    await get_weather("Delhi", NOW, fetch=f)
    assert f.calls == [CITY_CENTROIDS["Delhi"], CITY_CENTROIDS["Mumbai"]]


async def test_a_failure_is_retried_sooner_than_thirty_minutes():
    assert await get_weather("Pune", NOW, fetch=breaks) is None
    f = fake(temp=25, rain=0)
    assert await get_weather("Pune", NOW + timedelta(minutes=1), fetch=f) is None  # not yet
    assert f.calls == []
    assert await get_weather("Pune", NOW + timedelta(minutes=6), fetch=f) == "pleasant"


async def test_naive_and_aware_now_share_the_cache():
    f = fake(temp=25, rain=0)
    naive = NOW.replace(tzinfo=None)
    assert await get_weather("Delhi", naive, fetch=f) == "pleasant"
    assert await get_weather("Delhi", NOW + timedelta(minutes=1), fetch=f) == "pleasant"
    assert await get_weather("Delhi", naive + timedelta(minutes=2), fetch=f) == "pleasant"
    assert len(f.calls) == 1
    assert await get_weather("Delhi", naive + timedelta(minutes=31), fetch=f) == "pleasant"
    assert len(f.calls) == 2


def test_parse_open_meteo():
    body = {"current": {"time": "2026-12-21T10:00", "temperature_2m": 27.4, "precipitation": 0.3}}
    assert parse_open_meteo(body) == Reading(temperature_c=27.4, precipitation_mm=0.3)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"current": None},
        {"current": {"temperature_2m": 27.4}},
        {"current": {"temperature_2m": "warm", "precipitation": 0}},
        {"current": {"temperature_2m": float("nan"), "precipitation": 0}},
        {"current": {"temperature_2m": True, "precipitation": 0}},
        [],
    ],
)
def test_parse_open_meteo_rejects_anything_else(body: object):
    assert parse_open_meteo(body) is None


async def test_default_fetch_is_off_when_weather_is_disabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WEATHER_ENABLED", "false")
    get_settings.cache_clear()
    try:
        assert await default_fetch(CITY_CENTROIDS["Pune"]) is None
        assert await get_weather("Pune", NOW) is None
    finally:
        get_settings.cache_clear()
