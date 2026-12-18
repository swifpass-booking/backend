"""OpenStreetMap POIs through the Overpass API. Data is ODbL: keep the source and credit "© OpenStreetMap contributors"."""
import urllib.parse

from .http import get_json

OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]  # the main server often answers 502 under load
CITIES = {  # centre lat, lng
    "Kathmandu": (27.7048, 85.3076), "Pokhara": (28.2096, 83.9856), "Chitwan": (27.5780, 84.4990),  # national park town: OSM is sparse, so fetch() widens its radius
    "Lumbini": (27.4840, 83.2760), "Nagarkot": (27.7172, 85.5200),
}
QUERY = """[out:json][timeout:60];(
nwr(around:{r},{lat},{lng})[amenity~"^(restaurant|cafe)$"][name];
nwr(around:{r},{lat},{lng})[tourism~"^(attraction|viewpoint|museum|gallery|zoo)$"][name];
nwr(around:{r},{lat},{lng})[historic~"^(monument|temple|castle|ruins|archaeological_site)$"][name];
nwr(around:{r},{lat},{lng})[amenity=place_of_worship][tourism][name];
);out center tags;"""


def parse_element(el, city):
    """Overpass element -> Poi field dict, or None when it has no name, no position or no usable kind."""
    t = el.get("tags") or {}
    lat = el.get("lat") or (el.get("center") or {}).get("lat")
    lng = el.get("lon") or (el.get("center") or {}).get("lon")
    if not (t.get("name") and lat and lng):
        return None
    if t.get("amenity") in ("restaurant", "cafe"):
        kind = "restaurant"
        tags = [t["amenity"], *t.get("cuisine", "").replace("_", " ").split(";")]
        if t.get("diet:vegetarian") in ("yes", "only"):
            tags.append("vegetarian")
    elif t.get("tourism") or t.get("historic"):
        kind = "sight"
        tags = [t.get("tourism") or t["historic"]]
    else:
        return None
    return {"city": city, "kind": kind, "name": t["name"][:255], "name_ne": t.get("name:ne", "")[:255],
            "latitude": lat, "longitude": lng, "tags": [x.strip() for x in tags if x.strip()],
            "notable": bool(t.get("wikidata") or t.get("wikipedia")),
            "opening_hours": t.get("opening_hours", "")[:255], "website": (t.get("website") or "")[:500],
            "source": "osm", "source_id": f"{el['type']}/{el['id']}"}


def fetch(city, radius=12000):
    radius = max(radius, 30000) if city == "Chitwan" else radius
    lat, lng = CITIES[city]
    body = urllib.parse.urlencode({"data": QUERY.format(r=radius, lat=lat, lng=lng)}).encode()
    for i, url in enumerate(OVERPASS):  # a mirror that keeps failing hands over to the next
        try:
            els = get_json(url, body, tries=2)["elements"]
            break
        except Exception:
            if i == len(OVERPASS) - 1:
                raise
    return [p for p in (parse_element(e, city) for e in els) if p]
