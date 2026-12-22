import math

# The dataset scatters each city's restaurants around these points.
CITY_CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai"}

RIDER_SPEED_KMH = 25
MAX_KM_FROM_CENTRE = 40


def normalise_city(value: str) -> str:
    key = value.strip().lower()
    city = CITY_ALIASES.get(key, key.title())
    if city not in CITY_CENTRES:
        raise ValueError(f"Twiggy delivers only in: {', '.join(CITY_CENTRES)}")
    return city


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance over the earth's surface (haversine formula)."""
    lat1, lng1, lat2, lng2 = map(math.radians, (lat1, lng1, lat2, lng2))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def travel_minutes(user, restaurant) -> int:
    km = distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    return math.ceil(km / RIDER_SPEED_KMH * 60)
