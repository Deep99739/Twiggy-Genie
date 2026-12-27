"""Policy constants. Values come from the design spec; change them there first."""

from twiggy.core.types import City, LatLng

CONFIRMATION_TTL_SECONDS = 600  # life of a confirmation id
REASK_THRESHOLD_INR = 2000  # totals strictly above this need a second confirmation
MAX_QTY_PER_LINE = 20
MAX_CART_LINES = 30
MAX_CART_TOTAL_INR = 25000  # hard cap
DELIVERY_FEE_INR = 0
TRAVEL_MIN_PER_KM = 2.5  # 24 km/h
MIN_TRAVEL_MINUTES = 2
FAR_DISTANCE_KM = 25  # warn above this
OTHER_CITY_KM = 70  # no address of a city is this far from its restaurants, nor two cities closer
SIM_SECONDS_PER_MINUTE = 3  # real seconds per simulated minute; env overrides
EVAL_TOKEN_TTL_DAYS = 14
EVAL_TOKEN_RATE_PER_MINUTE = 60  # per IP
SESSION_TTL_DAYS = 30  # web login
LOGIN_RATE_PER_MINUTE = 10  # per IP and email
DEMO_RATE_PER_MINUTE = 20  # per IP: one-press demo accounts
CHAT_TURNS_PER_MINUTE = 20  # per user: each turn spends real model quota
MAX_CHAT_MESSAGE_CHARS = 2000

# Default address for test users in each city.
CITY_CENTROIDS: dict[City, LatLng] = {
    "Bengaluru": LatLng(lat=12.9680, lng=77.5871),
    "Chennai": LatLng(lat=13.0689, lng=80.2747),
    "Delhi": LatLng(lat=28.6225, lng=77.2146),
    "Hyderabad": LatLng(lat=17.3892, lng=78.4804),
    "Mumbai": LatLng(lat=19.0590, lng=72.8782),
    "Pune": LatLng(lat=18.5116, lng=73.8745),
}
