"""HappyCow vegan/vegetarian restaurant listings, read with Scrapling's stealth browser: rating, review count, price range, photo, map position.

shortcut: reads the listing page's current markup (`.venue-list-item`), so a redesign breaks it; a test pins the shape.
HappyCow's terms forbid scraping: demo use only, like the other scrapers here. Tripadvisor, Viator, GetYourGuide and Restaurant Guru
answer even the stealth browser with a bot check (403/503); they are not used, and nothing here tries to get past a check.
"""
import re
import time

from scrapling.parser import Selector

BASE = "https://www.happycow.net"
CITY_PATHS = {"Kathmandu": "asia/nepal/kathmandu", "Pokhara": "asia/nepal/pokhara", "Chitwan": "asia/nepal/chitwan",
              "Lumbini": "asia/nepal/lumbini", "Nagarkot": "asia/nepal/nagarkot"}
MAX_PAGES = 6
_RATING = re.compile(r"(\d(?:\.\d)?)\s*\((\d+)\)")
_MAPS = re.compile(r"maps\?q=(-?\d+\.\d+),(-?\d+\.\d+)")


def parse_cards(html, city):
    """Listing page HTML -> Poi field dicts. A card without a name or map position is skipped."""
    out = []
    for c in Selector(html).css(".venue-list-item"):
        img = c.css("img.card-listing-image")
        alt = img[0].attrib.get("alt", "") if img else ""
        name = alt[len("Image of "):].strip() if alt.startswith("Image of ") else ""
        maps = _MAPS.search(c.html_content)
        link = c.css("a.venue-item-link")
        if not (name and maps and link):
            continue
        m = _RATING.search(c.get_all_text())
        coins = len(c.css(".card-listing-price svg.text-yellow-500"))  # filled coins on HappyCow's relative 1-3 scale
        src = img[0].attrib.get("src", "")
        out.append({"city": city, "kind": "restaurant", "name": name[:255], "latitude": float(maps.group(1)), "longitude": float(maps.group(2)),
                    "tags": [c.attrib.get("data-type", "vegetarian")], "rating": float(m.group(1)) if m else None,
                    "review_count": int(m.group(2)) if m else None, "rating_source": "happycow" if m else "",
                    "price_text": "$" * coins, "price_source": "happycow" if coins else "",
                    "image_url": src if src.startswith("https://") else "", "website": BASE + link[0].attrib["href"],
                    "source": "happycow", "source_id": c.attrib.get("data-id", link[0].attrib["href"])[:100]})
    return out


def fetch(city, sleep=time.sleep):
    from scrapling.fetchers import StealthyFetcher  # lazy: Django and tests start without a browser

    rows = []
    for page in range(1, MAX_PAGES + 1):
        r = StealthyFetcher.fetch(f"{BASE}/{CITY_PATHS[city]}/?page={page}", headless=True, network_idle=True, timeout=90000)
        if r.status == 404:
            break  # HappyCow has no page for this city
        if r.status != 200:
            raise RuntimeError(f"HappyCow answered {r.status} for {city} page {page}")
        rows += parse_cards(r.html_content, city)
        if not Selector(r.html_content).css("link[rel=next]"):
            break
        sleep(4)
    return rows
