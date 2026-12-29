"""Scrape domestic fares straight from airline sites with Scrapling (real browser, forms submitted like a user).

shortcut: selectors are tied to each site's current markup (Yeti `tr.flight-result-row`, Shree `.flight-block`);
the parser tests pin them. No captcha is solved: the sites' own invisible checks pass in a normal browser, and a
page that does not pass just yields no rows. Buddha Air's own site hides fares behind a login, so its flights come via `sasto` (resale price, not Buddha's own).
"""
import json
import os
import re
from datetime import date

from scrapling.parser import Selector

NUM = re.compile(r"[\d,]+(?:\.\d+)?")


def _money(text: str):
    m = NUM.search(text or "")
    return int(float(m.group().replace(",", ""))) if m else None


def _clock(t: str) -> str:
    """'08:30' -> '8:30 AM' so every source stores times the same way."""
    h, m = (int(x) for x in t.split(":")[:2])
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def parse_yeti(html: str, dest: str = "") -> list[dict]:
    out = []
    for row in Selector(html).css("tr.flight-result-row"):
        fares = []
        for inp in row.css("input[data-value]"):
            d = json.loads(inp.attrib["data-value"])
            if d.get("class_open_flag") == "1" and d.get("total_adult_fare") and dest in ("", d.get("destination_rcd")):
                fares.append(d)
        if not fares:
            continue
        best = min(fares, key=lambda d: float(d["total_adult_fare"]))
        dur = row.css(".flight_duration")
        out.append({
            "airline": "Yeti Airlines", "flight_number": f"{best['airline_rcd']}-{best['flight_number']}",
            "depart_time": _clock(best["planned_departure_time"]), "arrive_time": _clock(best["planned_arrival_time"]),
            "duration": dur[0].get_all_text().strip() if dur else "", "stops": "Nonstop",
            "price": int(float(best["total_adult_fare"])), "source": "yeti",
        })
    return out


def parse_shree(html: str) -> list[dict]:
    out = []
    for blk in Selector(html).css(".flight-block"):
        t = [x.strip() for x in blk.css(".flight-area ::text").getall() if x.strip()]
        times = [x for x in t if re.fullmatch(r"\d{1,2}:\d{2} [AP]M", x)]
        price = next((_money(x) for x in t if x.startswith("NPR")), None)
        if len(times) < 2 or price is None:
            continue
        dur = next((x for x in t if re.fullmatch(r"\d+ : \d+m", x)), "")
        h, m = (int(n) for n in re.findall(r"\d+", dur)) if dur else (0, 0)
        out.append({
            "airline": "Shree Airlines", "flight_number": f"N9-{t[0]}" if t[0].isdigit() else t[0],
            "depart_time": times[0].lstrip("0"), "arrive_time": times[1].lstrip("0"),
            "duration": (f"{h} hr " if h else "") + f"{m} min" if dur else "", "stops": "Nonstop",
            "price": price, "source": "shree",
        })
    return out


def parse_sasto(html: str) -> list[dict]:
    """Sasto Tickets resale rows: one site that lists Buddha Air, Sita, Tara, Nepal Airlines and international carriers."""
    out = []
    for it in Selector(html).css(".list-group-item[data-filter-price]"):
        times = [t.get_all_text().strip() for t in it.css("p.time")]
        if len(times) < 2:
            continue
        dur = it.css(".flight-time")
        h, m = (int(n) for n in re.findall(r"\d+", dur[0].get_all_text())[:2]) if dur else (0, 0)
        stops = int(it.attrib.get("data-filter-stops") or 0)
        out.append({
            "airline": it.attrib.get("data-filter-carrier", ""), "flight_number": "",
            "depart_time": _clock(times[0]), "arrive_time": _clock(times[1]),
            "duration": (f"{h} hr " if h else "") + f"{m} min", "stops": "Nonstop" if stops == 0 else f"{stops} stop(s)",
            "price": int(float(it.attrib["data-filter-price"])), "source": "sasto",
        })
    best = {}  # Sasto lists the same flight once per fare bundle; keep the cheapest
    for r in out:
        k = (r["airline"], r["depart_time"], r["arrive_time"])
        if k not in best or r["price"] < best[k]["price"]:
            best[k] = r
    return list(best.values())


def _browse(url, action):
    from scrapling.fetchers import StealthyFetcher  # lazy: Django and tests start without a browser

    return StealthyFetcher.fetch(url, headless=True, network_idle=True, page_action=action).html_content


def _obscura(url, action):
    """Same as _browse, on a running `obscura serve` (OBSCURA_CDP is its address)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["OBSCURA_CDP"])
        try:
            page = browser.new_context().new_page()
            page.goto(url, wait_until="load", timeout=60000)
            action(page)
            page.wait_for_selector(".list-group-item[data-filter-price]", state="attached", timeout=30000)
            return page.content()
        finally:
            browser.close()


def scrape_yeti(origin: str, dest: str, day: date) -> list[dict]:
    def act(page):
        page.wait_for_timeout(4000)  # lets the page's own bot check finish before submitting
        page.evaluate(
            """([o,d,dt])=>{const f=document.querySelector('#search-flight');
            const s=(n,v)=>{const e=f.querySelector(`[name=${n}]`);e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))};
            s('departure',o);}""", [origin])
        page.wait_for_timeout(1500)  # destination options reload after the origin changes
        page.evaluate(
            """([o,d,dt])=>{const f=document.querySelector('#search-flight');
            const s=(n,v)=>{const e=f.querySelector(`[name=${n}]`);e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))};
            s('destination',d);s('departureDate',dt);s('nationality','NP');s('adult','1');}""",
            [origin, dest, day.strftime("%m/%d/%Y")])
        page.wait_for_timeout(3000)
        page.evaluate("()=>document.querySelector('#search-flight').submit()")
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(5000)

    return parse_yeti(_browse("https://www.yetiairlines.com", act), dest)  # dest check drops a wrongly pre-selected route


def scrape_shree(origin: str, dest: str, day: date) -> list[dict]:
    def act(page):
        page.wait_for_timeout(3000)
        page.evaluate(
            """([o,d])=>{const f=document.querySelector('#searchFlight');f.querySelector('#way').checked=true;
            const s=(n,v)=>{const e=f.querySelector(`[name=${n}]:not([type=radio])`);e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))};
            s('from',o);s('to',d);s('nationality','NP');}""", [origin, dest])
        page.fill("#departureDate", day.isoformat())
        page.wait_for_timeout(1500)
        page.evaluate("()=>document.querySelector('#searchFlight').requestSubmit()")
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(6000)

    return parse_shree(_browse("https://www.shreeairlines.com", act))


def scrape_sasto(origin: str, dest: str, day: date) -> list[dict]:
    def act(page):
        page.wait_for_timeout(2500)
        page.evaluate(
            """([o,d,dt])=>{const f=document.querySelector('#form-search-flights');
            const s=(n,v)=>{const e=f.querySelector(`[name="${n}"]`);e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))};
            s('depart_city',o);s('dest_city',d);s('depart_date',dt);s('nationality','123');}""", [origin, dest, day.isoformat()])
        page.evaluate("()=>document.querySelector('#form-search-flights').submit()")
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(9000)

    # Only Sasto works on Obscura: Yeti and Shree return no rows there. Chromium stays as the retry.
    first = _obscura if os.environ.get("OBSCURA_CDP") else _browse
    error = None
    for browse in (first, _browse, _browse):  # the results page often comes back half-loaded; an empty day costs two extra tries
        try:
            rows = parse_sasto(browse("https://www.sastoticket.com", act))
        except Exception as e:  # Obscura down or page still navigating: the next try covers it
            error = e
            continue
        if rows:
            return rows
        error = None
    if error:
        raise error
    return []


AIRLINES = {"yeti": scrape_yeti, "shree": scrape_shree, "sasto": scrape_sasto}
