"""Wikipedia articles near a city (CC BY-SA 4.0): a second, independent source for sights, with a summary and a photo."""
from .http import mediawiki
from .osm import CITIES

API = "https://en.wikipedia.org/w/api.php"
# Geosearch returns villages, airports and districts too; keep articles whose summary names a thing a traveller visits.
WORDS = ("temple", "stupa", "monastery", "gompa", "lake", "museum", "national park", "reserve", "fort", "palace", "cave", "waterfall",
         "garden", "durbar", "square", "viewpoint", "peak", "pagoda", "shrine", "monument", "buddhist", "hindu", "heritage", "zoo", "sanctuary")


def _get(**params):
    return mediawiki(API, 2, **params)


EVENTS = ("massacre", "battle", "shooting", "murder", "attack", "election", "crash", "earthquake", "disaster", "incident", "killing", "riot")  # events at a place, not the place


def keep(extract):
    first = (extract or "").split(". ")[0].lower()  # the opening sentence says what it is; later ones only mention neighbours
    return any(w in first for w in WORDS) and not any(w in first for w in EVENTS)


def to_poi(page, city, coord):
    """Article -> Poi field dict, or None when its summary does not describe a place to visit."""
    if not keep(page.get("extract")):
        return None
    return {"city": city, "kind": "sight", "name": page["title"][:255], "latitude": coord["lat"], "longitude": coord["lon"],
            "description": " ".join(page["extract"].split())[:600], "image_url": (page.get("thumbnail") or {}).get("source", "")[:500],
            "website": f"https://en.wikipedia.org/?curid={page['pageid']}", "tags": ["wikipedia"], "notable": True,
            "source": "wikipedia", "source_id": str(page["pageid"])}


def fetch(city, radius=10000):
    lat, lng = CITIES[city]
    hits = _get(action="query", list="geosearch", gscoord=f"{lat}|{lng}", gsradius=radius, gslimit=100)["query"]["geosearch"]
    coords = {h["pageid"]: h for h in hits}
    ids, out = list(coords), []
    for i in range(0, len(ids), 20):  # the extracts API serves 20 intros per call
        pages = _get(action="query", pageids="|".join(map(str, ids[i:i + 20])), prop="extracts|pageimages", exintro=1, explaintext=1,
                     exsentences=3, exlimit="max", piprop="thumbnail", pithumbsize=480)["query"]["pages"]
        out += [p for p in (to_poi(pg, city, coords[pg["pageid"]]) for pg in pages if "pageid" in pg) if p]
    return out
