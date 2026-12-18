"""Scrape Google Flights result rows with Scrapling.

shortcut: parses the visible text of each result row (class `pIav2d`), so a Google markup change breaks it; the
tests pin the row shape. Upgrade to a paid flight API if this is ever used past a demo.
"""
import re
from datetime import date
from urllib.parse import quote

TIME = re.compile(r"^\d{1,2}:\d{2}\s?[AP]M$")
PRICE = re.compile(r"^(?:[A-Z]{3}|[₹$€£¥])\s?([\d,]+)$")
DURATION = re.compile(r"^\d+ hr( \d+ min)?$|^\d+ min$")
STOPS = re.compile(r"^(Nonstop|\d+ stops?)\b")


def url(origin: str, dest: str, day: date, currency: str = "NPR") -> str:
    q = quote(f"Flights to {dest} from {origin} on {day.isoformat()} one way")
    return f"https://www.google.com/travel/flights?q={q}&curr={currency}&hl=en"


def parse_row(texts: list[str]):
    """Visible text pieces of one result row -> dict, or None when it is not a flight row."""
    times = [t.replace("\xa0", " ") for t in texts if TIME.match(t.replace("\xa0", " "))]
    if len(times) < 2:
        return None
    airline = next((t for t in texts if t not in times and not TIME.match(t) and not DURATION.match(t)
                    and not STOPS.match(t) and "on" not in t.split("\xa0") and re.search(r"[A-Za-z]{3}", t)
                    and not t.isupper() and "CO2" not in t and "emissions" not in t and "Airport" not in t
                    and "Price" not in t and t not in ("Departure", "Arrival")), "")
    price = None
    for t in texts:
        m = PRICE.match(t.replace("\xa0", ""))
        if m and not TIME.match(t):
            price = int(m.group(1).replace(",", ""))
            break
    return {
        "depart_time": times[0], "arrive_time": times[1], "airline": airline,
        "duration": next((t for t in texts if DURATION.match(t)), ""),
        "stops": next((t for t in texts if STOPS.match(t)), ""), "price": price,
    }


def scrape(origin: str, dest: str, day: date, currency: str = "NPR") -> list[dict]:
    from scrapling.fetchers import StealthyFetcher  # imported here so tests and Django start without a browser

    page = StealthyFetcher.fetch(url(origin, dest, day, currency), headless=True, network_idle=True)
    rows = (parse_row([t.strip() for t in li.css("::text").getall() if t.strip()]) for li in page.css("li.pIav2d"))
    return [r for r in rows if r]
