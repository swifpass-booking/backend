"""Wikivoyage listings (CC BY-SA 4.0: credit "Wikivoyage contributors") through the MediaWiki API.

Listings carry the things OSM lacks: a written description, opening hours and, often, a price in rupees.
"""
import re

from .http import mediawiki

API = "https://en.wikivoyage.org/w/api.php"
ROOTS = {"Kathmandu": "Kathmandu", "Pokhara": "Pokhara", "Chitwan National Park": "Chitwan", "Sauraha": "Chitwan",
         "Lumbini": "Lumbini", "Nagarkot": "Nagarkot"}  # wiki page -> our city; subpages ("Kathmandu/Thamel") are found by prefix
KIND = {"eat": "restaurant", "drink": "restaurant", "see": "sight", "do": "sight"}  # sleep/buy/other listings are not imported
_PRICE = re.compile(r"(?:Rs\.?|NPR|रू|रु)\s*([\d,]+)(?:\s*[-–to]+\s*(?:Rs\.?|NPR)?\s*([\d,]+))?", re.I)


def _get(**params):
    return mediawiki(API, 1.5, **params)


def pages(root):
    """The root page plus its subpages (districts), by title."""
    sub = _get(action="query", list="allpages", apprefix=root + "/", aplimit=30)["query"]["allpages"]
    return [root, *(p["title"] for p in sub)]


def wikitext(title):
    d = _get(action="query", prop="revisions", rvprop="content", rvslots="main", titles=title)["query"]["pages"][0]
    return d["revisions"][0]["slots"]["main"]["content"] if "revisions" in d else ""


def clean(text):
    text = re.sub(r"<ref.*?(</ref>|/>)", "", text, flags=re.S)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+ ([^\]]*)\]|\[https?://\S+\]", lambda m: m.group(1) or "", text)
    text = re.sub(r"'{2,}|<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _split(body):
    """Split a listing body on top-level pipes (not those inside [[..]] or {{..}})."""
    parts, depth, cur = [], 0, ""
    i = 0
    while i < len(body):
        two = body[i:i + 2]
        if two in ("[[", "{{"):
            depth += 1; cur += two; i += 2
        elif two in ("]]", "}}"):
            depth -= 1; cur += two; i += 2
        elif body[i] == "|" and depth == 0:
            parts.append(cur); cur = ""; i += 1
        else:
            cur += body[i]; i += 1
    return [*parts, cur]


def listings(text):
    """[{type, name, lat, long, hours, price, content, url}] for every {{see|do|eat|drink}} template."""
    out = []
    for m in re.finditer(r"\{\{\s*(see|do|eat|drink)\s*\|", text, re.I):
        depth, i = 2, m.end()
        while i < len(text) and depth > 0:  # find the matching }}
            if text[i:i + 2] == "{{": depth += 2; i += 2
            elif text[i:i + 2] == "}}": depth -= 2; i += 2
            else: i += 1
        fields = {}
        for part in _split(text[m.end():i - 2]):
            k, _, v = part.partition("=")
            fields[k.strip().lower()] = v.strip()
        out.append({"type": m.group(1).lower(), **fields})
    return out


def parse_price(text):
    """(min, max) rupees from "Rs 300-600" style text, or (None, None) when it names no rupee amount."""
    m = _PRICE.search(clean(text or ""))
    if not m:
        return None, None
    lo = int(m.group(1).replace(",", ""))
    hi = int(m.group(2).replace(",", "")) if m.group(2) else None
    return lo, hi


def to_poi(item, city, title):
    """Listing -> Poi field dict, or None when it lacks a name or a position."""
    try:
        lat, lng = float(item.get("lat") or ""), float(item.get("long") or "")
    except ValueError:
        return None
    name = clean(item.get("name", ""))
    if not name or item["type"] not in KIND:
        return None
    lo, hi = parse_price(item.get("price"))
    return {"city": city, "kind": KIND[item["type"]], "name": name[:255], "latitude": lat, "longitude": lng,
            "opening_hours": clean(item.get("hours", ""))[:255], "website": (item.get("url") or "")[:500] if (item.get("url") or "").startswith("http") else "",
            "description": clean(item.get("content", ""))[:600], "price_text": clean(item.get("price", ""))[:200],
            "price_min": lo, "price_max": hi, "price_source": "wikivoyage" if (lo is not None or item.get("price")) else "",
            "tags": [item["type"]], "source": "wikivoyage", "source_id": f"{title}/{name}"[:100]}


def fetch(root):
    city, out = ROOTS[root], []
    for title in pages(root):
        out += [p for p in (to_poi(i, city, title) for i in listings(wikitext(title))) if p]
    return out
