"""Live weather along a route (Open-Meteo, free, no key) turned into a plain delay-risk level with reasons."""
from datetime import datetime, timezone

from .http import fetch_json

OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
TTL_SECONDS = 600
LEVELS = {"unknown": -1, "ok": 0, "caution": 1, "high": 2}
THUNDER = {95, 96, 99}
FOG = {45, 48}
SNOW = {71, 73, 75, 77, 85, 86}


def fetch_point(lat, lng):
    """Current conditions near a point, or None when the feed is unreachable. Coordinates are rounded to ~1 km so
    nearby trips share one cached call."""
    url = (
        f"{OPEN_METEO}?latitude={lat:.2f}&longitude={lng:.2f}"
        "&current=temperature_2m,precipitation,weather_code,wind_gusts_10m&hourly=visibility&forecast_hours=1&timezone=UTC"
    )
    data, _ = fetch_json(url, TTL_SECONDS)
    if not data or "current" not in data:
        return None
    cur = data["current"]
    vis = (data.get("hourly") or {}).get("visibility") or [None]
    return {
        "tempC": cur.get("temperature_2m"),
        "precipitationMm": cur.get("precipitation"),
        "weatherCode": cur.get("weather_code"),
        "windGustKmh": cur.get("wind_gusts_10m"),
        "visibilityM": vis[0],
    }


def assess(mode, samples):
    """samples: [(label, conditions-or-None)]. Returns {"level": ok|caution|high|unknown, "reasons": [...], ...}.

    Thresholds are rules of thumb, not a forecast of the delay itself; the reasons say what drove the level."""
    reasons, level, seen = [], "ok", 0
    air = mode == "air"

    def bump(to, text):
        nonlocal level
        reasons.append(text)
        if LEVELS[to] > LEVELS[level]:
            level = to

    for label, c in samples:
        if not c:
            continue
        seen += 1
        code, rain, gust, vis = c.get("weatherCode"), c.get("precipitationMm") or 0, c.get("windGustKmh") or 0, c.get("visibilityM")
        if code in THUNDER:
            bump("high", f"Thunderstorm near {label}")
        if rain >= 7.6:
            bump("high", f"Heavy rain near {label} ({rain:g} mm/h)")
        elif rain >= 2.5:
            bump("caution", f"Rain near {label} ({rain:g} mm/h)")
        if gust >= 60 or (air and gust >= 45):
            bump("high", f"Strong gusts near {label} ({round(gust)} km/h)")
        elif gust >= 40:
            bump("caution", f"Gusty near {label} ({round(gust)} km/h)")
        if vis is not None and vis < 1000:
            bump("high" if air else "caution", f"Poor visibility near {label} ({int(vis)} m)")
        elif code in FOG or (vis is not None and air and vis < 3000):
            bump("caution", f"Fog or low visibility near {label}")
        if code in SNOW:
            bump("caution", f"Snow near {label}")
    if not seen:
        return {"level": "unknown", "reasons": [], "source": "open-meteo", "available": False}
    return {
        "level": level,
        "reasons": reasons,
        "source": "open-meteo",
        "available": True,
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
    }


def route_weather(mode, origin, dest, midpoint=None):
    """Risk along a route from live conditions at both ends (and the midpoint when given)."""
    points = [(origin["city"], origin["lat"], origin["lng"]), (dest["city"], dest["lat"], dest["lng"])]
    if midpoint:
        points.insert(1, ("the route", midpoint[0], midpoint[1]))
    return assess(mode, [(label, fetch_point(lat, lng)) for label, lat, lng in points])
