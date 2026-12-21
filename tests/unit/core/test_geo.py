import pytest

from twiggy.core.constants import CITY_CENTROIDS, MIN_TRAVEL_MINUTES
from twiggy.core.geo import haversine_km, normalize_city, travel_minutes
from twiggy.core.types import LatLng

R001 = LatLng(lat=13.04221, lng=77.61355)


def test_geo():
    assert haversine_km(CITY_CENTROIDS["Bengaluru"], R001) == pytest.approx(8.735, abs=0.01)
    assert travel_minutes(8.735) == 22
    assert travel_minutes(0.1) == 2  # MIN_TRAVEL_MINUTES
    assert normalize_city(" bangalore ") == "Bengaluru"
    assert normalize_city("New Delhi") == "Delhi"
    assert normalize_city("Kolkata") is None


def test_haversine_across_cities():
    assert haversine_km(CITY_CENTROIDS["Mumbai"], R001) == pytest.approx(838.7, abs=0.1)


def test_haversine_is_symmetric_and_zero_for_same_point():
    a, b = CITY_CENTROIDS["Pune"], CITY_CENTROIDS["Chennai"]
    assert haversine_km(a, b) == pytest.approx(haversine_km(b, a))
    assert haversine_km(a, a) == 0.0


def test_travel_minutes_floor_and_rounding_up():
    assert travel_minutes(0.0) == MIN_TRAVEL_MINUTES
    assert travel_minutes(0.8) == MIN_TRAVEL_MINUTES  # exactly 2.0 minutes
    assert travel_minutes(0.81) == 3  # 2.025 rounds up
    assert travel_minutes(10.0) == 25


@pytest.mark.parametrize(
    "value,city",
    [
        ("Bengaluru", "Bengaluru"),
        ("BENGALURU", "Bengaluru"),
        ("madras", "Chennai"),
        ("Chennai", "Chennai"),
        ("delhi", "Delhi"),
        ("  new   delhi ", "Delhi"),
        ("hyderabad", "Hyderabad"),
        ("Bombay", "Mumbai"),
        ("mumbai", "Mumbai"),
        ("pune", "Pune"),
        ("", None),
        ("Bengaluru City", None),
    ],
)
def test_normalize_city(value: str, city: str | None):
    assert normalize_city(value) == city


def test_every_city_has_a_centroid():
    assert set(CITY_CENTROIDS) == {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}
