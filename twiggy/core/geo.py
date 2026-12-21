import math

from twiggy.core.constants import CITY_CENTROIDS, MIN_TRAVEL_MINUTES, TRAVEL_MIN_PER_KM
from twiggy.core.types import City, LatLng

EARTH_RADIUS_KM = 6371.0088  # mean Earth radius

_CITY_ALIASES: dict[str, City] = {
    "bangalore": "Bengaluru",
    "madras": "Chennai",
    "new delhi": "Delhi",
    "bombay": "Mumbai",
}
_CITY_LOOKUP: dict[str, City] = {
    **{city.lower(): city for city in CITY_CENTROIDS},
    **_CITY_ALIASES,
}


def haversine_km(a: LatLng, b: LatLng) -> float:
    """Great-circle distance between two points, in kilometres."""
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    dlat = lat2 - lat1
    dlng = math.radians(b.lng - a.lng)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def travel_minutes(km: float) -> int:
    """Delivery travel time for a distance, rounded up, never below the minimum."""
    return max(MIN_TRAVEL_MINUTES, math.ceil(km * TRAVEL_MIN_PER_KM))


def normalize_city(value: str) -> City | None:
    """Map a city name or alias to its canonical name, ignoring case and extra spaces."""
    return _CITY_LOOKUP.get(" ".join(value.split()).lower())
