"""Hotels (Booking.com), buses (BusSewa) and events (Bandsintown) scraped with Scrapling.

shortcut: each parser reads the site's current markup (Booking `data-testid`, BusSewa `.trip-*` classes, Bandsintown
JSON-LD) so a redesign breaks it; tests pin the shapes. Booking.com and Bandsintown terms forbid scraping: demo use only.
Bandsintown lists only a few events per city page in JSON-LD, so event coverage is thin.
"""
import json
import re
from datetime import date, timedelta

from scrapling.parser import Selector


def _int(text: str):
    m = re.search(r"\d[\d,]*", text or "")
    return int(m.group().replace(",", "")) if m else None


def _fetch(url, **kw):
    from scrapling.fetchers import StealthyFetcher  # lazy: Django and tests start without a browser

    return StealthyFetcher.fetch(url, headless=True, network_idle=True, **kw).html_content


def parse_hotels(html: str) -> list[dict]:
    out = []
    for c in Selector(html).css('[data-testid="property-card"]'):
        title = c.css('[data-testid="title"]')
        if not title:
            continue
        price = c.css('[data-testid="price-and-discounted-price"]')
        score = c.css('[data-testid="review-score"]')
        m = re.search(r"Scored (\d+(?:\.\d+)?)", score[0].get_all_text()) if score else None
        out.append({"name": title[0].get_all_text().strip(), "price": _int(price[-1].get_all_text()) if price else None,
                    "rating": float(m.group(1)) if m else None})
    return out


def scrape_hotels(city: str, checkin: date, nights: int = 1, currency: str = "NPR") -> list[dict]:
    url = (f"https://www.booking.com/searchresults.html?ss={city}&checkin={checkin}&checkout={checkin + timedelta(days=nights)}"
           f"&group_adults=2&no_rooms=1&selected_currency={currency}&lang=en-us")
    return parse_hotels(_fetch(url))


def parse_buses(html: str) -> list[dict]:
    """BusSewa renders each trip into a card; the first card of every list is an empty template, so empties are skipped."""
    seen, out = set(), []
    for st in Selector(html).css(".trip-starttime"):
        depart = st.get_all_text().strip()
        if not depart:
            continue
        card = st
        for _ in range(8):  # climb to the card that also holds the price and seat count
            card = card.parent
            if "Seats Available" in card.get_all_text() and card.css(".trip-operator"):
                break
        op = next((e.get_all_text().strip() for e in card.css(".trip-operator")
                   if e.get_all_text().strip() not in ("", "Flash Sale")), "")
        btype = next((e.get_all_text().strip() for e in card.css(".trip-bustype") if e.get_all_text().strip()), "")
        key = (op, depart, btype)
        if not op or key in seen:
            continue
        seen.add(key)
        text = " ".join(t.strip() for t in card.css("::text").getall() if t.strip())
        fare = re.search(r"Rs\.\s?(\d[\d,]*)(?:\s*-\s*Rs\.\s?(\d[\d,]*))?", text)
        seats = re.search(r"(\d+)\s+Seats Available", text)
        dur = re.search(r"Approx:\s?(\d+(?:\.\d+)?) Hours", text)
        end = card.css(".trip-endtime")
        out.append({
            "operator": op, "bus_type": btype, "depart_time": depart,
            "arrive_time": end[0].get_all_text().strip() if end else "",
            "duration": f"{dur.group(1)} hr" if dur else "",
            "price": _int(fare.group(1)) if fare else None,
            "price_max": _int(fare.group(2)) if fare and fare.group(2) else None,
            "seats_available": int(seats.group(1)) if seats else None,
        })
    return out


def scrape_buses(origin: str, dest: str, day: date) -> list[dict]:
    import nepali_datetime  # the site only accepts Nepali (BS) dates

    bs = nepali_datetime.date.from_datetime_date(day)
    return parse_buses(_fetch(f"https://www.bussewa.com/trips?from={origin}&to={dest}&date={bs}&tripType=oneway"))


def parse_events(html: str, city: str = "") -> list[dict]:
    out = []
    for raw in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, flags=re.S):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        for d in data if isinstance(data, list) else [data]:
            if not str(d.get("@type", "")).endswith("Event") or not d.get("url") or not d.get("startDate"):
                continue
            loc = d.get("location") or {}
            out.append({"name": d.get("name", ""), "starts_at": d["startDate"], "city": city,
                        "venue": loc.get("name", "") if isinstance(loc, dict) else "", "url": d["url"].split("?")[0],
                        "image": d["image"] if isinstance(d.get("image"), str) else ""})
    return out


def scrape_events(city_slug: str) -> list[dict]:
    return parse_events(_fetch(f"https://www.bandsintown.com/c/{city_slug}"), city_slug.split("-")[0].title())


def parse_12go(html: str) -> list[dict]:
    """12Go resells many Nepali bus operators with public NPR prices. Cards come in two layouts, so fields are found by shape."""
    out = []
    for c in Selector(html).css(".trip-card"):
        t = [x.strip().replace("\xa0", " ") for x in c.css("::text").getall() if x.strip()]
        text = " ".join(t)
        times = [x for x in t if re.fullmatch(r"\d{1,2}:\d{2}", x)]
        price = re.findall(r"NPR (\d[\d,]*)", text)
        if len(times) < 2 or not price or "Bus" not in t:
            continue  # not a bus card (flights and taxis share the list)
        m = re.search(r"\| ([^|]+?) \| Bus \| ([^|]+?)(?: \d\.\d|\s*\+|$)", text)
        if m:
            operator, btype = m.group(1).strip(), m.group(2).strip()
        else:  # second layout: "Sleeper | Koili Vip Sofa With Sleeper"
            combo = next((x for x in t if " | " in x and x.split(" | ")[0] in ("Sleeper", "Seater", "Sofa", "AC", "Non-AC")), "")
            btype, _, operator = combo.partition(" | ")
        dur = next((x for x in t if re.fullmatch(r"(?:\d+h)?\s?(?:\d+m)?", x) and x), "")
        out.append({"operator": operator or "Unknown", "bus_type": btype, "depart_time": times[0], "arrive_time": times[1],
                    "duration": dur, "price": int(price[-1].replace(",", "")), "source": "12go"})
    return out


def scrape_12go_buses(origin: str, dest: str, day: date) -> list[dict]:
    def act(page):
        page.wait_for_timeout(6000)  # results render after the page settles

    html = _fetch(f"https://12go.asia/en/travel/{origin.lower()}/{dest.lower()}?date={day}&currency=NPR", page_action=act)
    return parse_12go(html)
