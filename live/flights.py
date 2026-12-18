"""Live aircraft over Nepal and its approaches (OpenSky Network ADS-B, free, no key)."""
from .http import fetch_json

OPENSKY = "https://opensky-network.org/api/states/all?lamin=24&lomin=79&lamax=32&lomax=89"
TTL_SECONDS = 15  # anonymous access updates at ~10 s resolution and has a daily credit limit
MAX_AIRCRAFT = 300


def normalise(payload):
    """OpenSky state vectors -> small dicts. Rows without a position are dropped."""
    out = []
    for s in (payload or {}).get("states") or []:
        if len(s) < 11 or s[5] is None or s[6] is None:
            continue
        out.append({
            "icao24": s[0],
            "callsign": (s[1] or "").strip() or None,
            "country": s[2],
            "lat": s[6],
            "lng": s[5],
            "altitudeM": s[13] if len(s) > 13 and s[13] is not None else s[7],
            "speedKmh": round(s[9] * 3.6) if s[9] is not None else None,
            "heading": s[10],
            "onGround": bool(s[8]),
        })
    return out[:MAX_AIRCRAFT]


def live_flights():
    data, stale = fetch_json(OPENSKY, TTL_SECONDS)
    if data is None:
        return {"flights": [], "source": "opensky", "available": False, "stale": True}
    return {"flights": normalise(data), "source": "opensky", "available": True, "stale": stale, "time": data.get("time")}
