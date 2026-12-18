"""Turn scraped international flights (Sasto, from Kathmandu) into bookable catalog trips for the next 30 days.

shortcut: one-way KTM -> X only (return legs were not scraped), and a daily schedule at the scraped departure time.
Routes the seed already covers keep their seeded airline/time rows; this only adds airlines and destinations that are missing.
"""
import hashlib
import random
import re
import statistics
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from catalog.management.commands.seed_real_data import KTM_TZ, Command as Seed, _utc
from catalog.models import Occurrence, Place, Provider, Service
from mining.models import ScrapedFlight

# IATA -> (place id, airport name, city, country, timezone, lat, lon). Only airports the seed does not already have.
AIRPORTS = {
    "AUH": ("auh", "Zayed International Airport", "Abu Dhabi", "AE", "Asia/Dubai", 24.4330, 54.6511),
    "HKG": ("hkg", "Hong Kong International Airport", "Hong Kong", "HK", "Asia/Hong_Kong", 22.3080, 113.9185),
    "NRT": ("nrt", "Narita International Airport", "Tokyo", "JP", "Asia/Tokyo", 35.7720, 140.3929),
    "SYD": ("syd", "Sydney Kingsford Smith Airport", "Sydney", "AU", "Australia/Sydney", -33.9399, 151.1753),
    "MEL": ("mel", "Melbourne Airport", "Melbourne", "AU", "Australia/Melbourne", -37.6690, 144.8410),
    "YVR": ("yvr", "Vancouver International Airport", "Vancouver", "CA", "America/Vancouver", 49.1967, -123.1815),
    "LHR": ("lhr", "Heathrow Airport", "London", "GB", "Europe/London", 51.4700, -0.4543),
    "SGN": ("sgn", "Tan Son Nhat International Airport", "Ho Chi Minh City", "VN", "Asia/Ho_Chi_Minh", 10.8188, 106.6520),
    "MCT": ("mct", "Muscat International Airport", "Muscat", "OM", "Asia/Muscat", 23.5933, 58.2844),
    "KWI": ("kwi", "Kuwait International Airport", "Kuwait City", "KW", "Asia/Kuwait", 29.2266, 47.9689),
    "JED": ("jed", "King Abdulaziz International Airport", "Jeddah", "SA", "Asia/Riyadh", 21.6796, 39.1565),
    "CMB": ("cmb", "Bandaranaike International Airport", "Colombo", "LK", "Asia/Colombo", 7.1808, 79.8841),
}
SEEDED_PLACE = {"DEL": "del", "CCU": "ccu", "BOM": "bom", "DXB": "dxb", "DOH": "doh", "BKK": "bkk", "KUL": "kul", "SIN": "sin", "ICN": "icn",
                "IST": "ist", "DAC": "dac", "SHJ": "shj"}


# Ticketing carriers (Hahn Air) and Nepali domestic airlines that Sasto lists on international fares but do not fly them.
NOT_AIRLINES = {"Hahn Air", "Buddha Air", "Yeti Airlines", "Shree Airlines", "Sita Air", "Tara Air", "Summit Air", "Saurya Airlines"}  # last seven are domestic-only


def minutes(text: str) -> int:
    h = re.search(r"(\d+) hr", text or "")
    m = re.search(r"(\d+) min", text or "")
    return (int(h.group(1)) * 60 if h else 0) + (int(m.group(1)) if m else 0)


def hhmm(t: str) -> str:
    """'9:45 PM' -> '21:45'."""
    clock, ap = t.split()
    h, m = (int(x) for x in clock.split(":"))
    return f"{h % 12 + (12 if ap == 'PM' else 0):02d}:{m:02d}"


class Command(BaseCommand):
    help = "Create catalog trips from scraped international flights (run mine_flights --sources sasto first)."

    def add_arguments(self, p):
        p.add_argument("--days", type=int, default=30)
        p.add_argument("--reset", action="store_true", help="delete the trips this command made before importing again")
        p.add_argument("--min-start", type=int, default=7, help="only use scraped fares for dates at least this many days ahead (nearer ones are last-minute prices)")

    def handle(self, *a, days, min_start, reset, **kw):
        if reset:
            Service.objects.filter(id__startswith="svc_ix_").delete()
            Provider.objects.filter(id__startswith="prv_ix_").delete()
        horizon = timezone.localdate() + timedelta(days=min_start)
        rows = ScrapedFlight.objects.filter(source="sasto", origin="KTM", travel_date__gte=horizon, price__isnull=False) \
            .exclude(destination__in=["PKR", "BWA", "BIR", "BDP", "JKR", "KEP", "DHI", "SIF"])
        seed = Seed()
        seed.rng = random.Random(7)
        seed.existing = set(Occurrence.objects.values_list("id", flat=True))
        today = timezone.now().astimezone(KTM_TZ).date()
        dates = [today + timedelta(days=i) for i in range(days)]
        for code, (pid, name, city, cc, tz, lat, lon) in AIRPORTS.items():
            Place.objects.update_or_create(id=f"plc_{pid}", defaults=dict(kind="airport", code=code, name=name, city=city, country=cc, timezone=tz, latitude=lat, longitude=lon))

        rows = [r for r in rows if r.airline not in NOT_AIRLINES]
        # Sasto also lists long multi-stop itineraries at silly prices. Keep nonstop flights; where a destination has none,
        # keep one-stop flights that are under a day long and within 1.5x the cheapest one-stop fare.
        kept = []
        for dest in {r.destination for r in rows}:
            mine = [r for r in rows if r.destination == dest]
            direct = [r for r in mine if r.stops == "Nonstop"]
            if direct:
                kept += direct
                continue
            one = [r for r in mine if r.stops.startswith("1 ") and 0 < minutes(r.duration) <= 1440]
            if one:
                cap = 1.5 * min(r.price for r in one)
                kept += [r for r in one if r.price <= cap]
        groups = {}
        for r in kept:
            groups.setdefault((r.destination, r.airline, r.depart_time, r.stops), []).append(r)
        made = skipped = 0
        for (dest, airline, depart, stops), rs in sorted(groups.items()):
            pid = AIRPORTS.get(dest, (SEEDED_PLACE.get(dest),))[0]
            if pid and Service.objects.filter(mode="air", origin_place_id="plc_ktm", dest_place_id=f"plc_{pid}").exclude(id__startswith="svc_ix_").exists():
                skipped += 1  # the seed already sells this route, with fares checked against the same sites
                continue
            if not pid or not Place.objects.filter(id=f"plc_{pid}").exists():
                continue
            provider = Provider.objects.filter(display_name__iexact=airline).first()
            if provider and Service.objects.filter(provider=provider, mode="air", dest_place_id=f"plc_{pid}", origin_place_id="plc_ktm").exclude(id__startswith="svc_ix_").exists():
                skipped += 1  # the seed already sells this airline on this route
                continue
            if not provider:
                provider = Provider.objects.create(id=f"prv_ix_{hashlib.md5(airline.encode()).hexdigest()[:8]}", legal_name=airline, display_name=airline, modes=["air"], adapter_key="scraped", is_self_serve=False)
            base = round(statistics.median(r.price for r in rs) / 50) * 50
            dur = statistics.median(minutes(r.duration) for r in rs) or 360
            h = hashlib.md5(f"{airline}{depart}{stops}".encode()).hexdigest()[:6]
            svc = seed._service(f"svc_ix_{dest.lower()}_{h}", provider.id[4:], "air", f"Kathmandu → {Place.objects.get(id=f'plc_{pid}').city}" + ("" if "Nonstop" in stops else f" ({stops})"),
                                origin="ktm", dest=pid, attrs={"aircraft": None, "cabin": "economy", "baggageKg": 30, "stops": 0 if "Nonstop" in stops else int(re.search(r"\d+", stops).group()),
                                                               "international": True, "source": "sasto"})
            for day in dates:
                price = seed._price(base, day, hhmm(depart))
                seed._emit(svc, "air", _utc(day, hhmm(depart)), int(dur), price, 192,
                           [("ECON", "Economy", price, 180, True), ("BIZ", "Business", round(price * 2.8 / 100) * 100, 12, True)], gates_before=120)
            made += 1
        self.stdout.write(self.style.SUCCESS(f"Added {made} international services ({skipped} already in the seed)."))
