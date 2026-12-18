"""Foursquare Places API: ratings, price level, photos and hours for restaurants and sights, for the places OSM and HappyCow miss.

Needs FOURSQUARE_API_KEY (a Service API Key from foursquare.com/developers). Rating, price, photos and hours are Foursquare "premium"
fields: they need a plan that includes them. Without them the rows still import, just with no rating.
shortcut: written against the Places API version below from its documentation, not run against a live key: check the first import.
Foursquare's terms limit how long its data may be stored and require attribution: confirm them before a public deployment.
"""
import os
import re
import urllib.error
import urllib.parse

from .http import get_json
from .osm import CITIES

BASE = "https://places-api.foursquare.com/places/search"
VERSION = "2025-06-17"
CORE = "fsq_place_id,name,latitude,longitude,categories,website"  # free
PREMIUM = ",rating,price,hours,photos,stats"  # each costs API credits: without credits the API answers 429
# Foursquare's hex category ids (the numeric 13000-style ids answer 400): Food; Outdoors and Recreation + Arts and Entertainment + Historic sites
GROUPS = {"restaurant": "4d4b7105d754a06374d81259", "sight": "4d4b7105d754a06377d81259,4d4b7104d754a06370d81259,63be6904847c3692a84b9b9a"}
MAX_PAGES = 4


# The broad landmark categories also hold apartments, offices and NGOs; a sight must have a category that names something to visit.
VISIT = ("temple", "stupa", "monastery", "shrine", "church", "mosque", "historic", "monument", "memorial", "museum", "gallery", "scenic",
         "lookout", "viewpoint", "park", "garden", "lake", "river", "waterfall", "mountain", "hill", "trail", "cave", "zoo", "palace", "fort",
         "plaza", "square", "heritage", "wildlife", "nature", "hot spring", "reserve", "beach", "religious", "spiritual", "art", "attraction")


_VISIT = re.compile(r"\b(" + "|".join(VISIT) + r")s?\b")  # whole words: "art" must not match "apartment", "park" not "parking"


def key():
    return os.environ.get("FOURSQUARE_API_KEY", "")


def to_poi(item, city, kind):
    """API result -> Poi field dict, or None when it has no name or position."""
    name, lat, lng = item.get("name"), item.get("latitude"), item.get("longitude")
    if not (name and lat is not None and lng is not None):
        return None
    cats = [c["name"].lower() for c in item.get("categories", []) if c.get("name")]
    if kind == "sight" and not any(_VISIT.search(c) for c in cats):
        return None
    rating = item.get("rating")  # 0-10 on Foursquare
    photo = (item.get("photos") or [{}])[0]
    price = item.get("price")
    site = item.get("website") or ""
    return {"city": city, "kind": kind, "name": name[:255], "latitude": lat, "longitude": lng,
            "tags": cats[:4],
            "rating": round(rating / 2, 1) if rating else None,
            "review_count": (item.get("stats") or {}).get("total_ratings"), "rating_source": "foursquare" if rating else "",
            "price_text": "$" * price if isinstance(price, int) and 1 <= price <= 4 else "", "price_source": "foursquare" if price else "",
            "opening_hours": ((item.get("hours") or {}).get("display") or "")[:255],
            "image_url": f"{photo['prefix']}400x300{photo['suffix']}" if photo.get("prefix") and photo.get("suffix") else "",
            "website": site[:500] if site.startswith("http") else "", "source": "foursquare", "source_id": item["fsq_place_id"]}


def _next(link):
    m = re.search(r"<([^>]+)>;\s*rel=\"next\"", link or "")
    return m.group(1) if m else None


def fetch(city, radius=10000):
    lat, lng = CITIES[city]
    headers = {"Authorization": f"Bearer {key()}", "Accept": "application/json", "X-Places-Api-Version": VERSION}
    rows, fields = [], CORE + PREMIUM
    for kind, cats in GROUPS.items():
        url = BASE + "?" + urllib.parse.urlencode({"ll": f"{lat},{lng}", "radius": radius, "fsq_category_ids": cats, "limit": 50, "fields": fields})
        for _ in range(MAX_PAGES):
            try:
                body, h = get_json(url, headers=headers, with_headers=True, tries=1)
            except urllib.error.HTTPError as e:
                if e.code != 429 or fields == CORE:
                    raise
                fields = CORE  # no credits for premium fields: settle for names, positions, categories and websites
                url = BASE + "?" + urllib.parse.urlencode({"ll": f"{lat},{lng}", "radius": radius, "fsq_category_ids": cats, "limit": 50, "fields": fields})
                body, h = get_json(url, headers=headers, with_headers=True)
            rows += [p for p in (to_poi(i, city, kind) for i in body.get("results", [])) if p]
            url = _next(h.get("Link"))
            if not url:
                break
    return rows
