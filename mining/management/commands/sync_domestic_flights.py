"""Make bookable flights (domestic; international too with --intl) match the scraped ones: same times, same fares. Run after `mine_flights`.

A scraped flight is created (or repriced) as a trip; any other scheduled trip on that route and day is set to "unlisted",
which hides it from search and booking without cancelling anyone's ticket. Route-days with no recent scrape are left as they are.

shortcut: Sasto rows count as the full list for a route-day. Without them, only the airlines that answered are changed.
"""
import hashlib
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from catalog.management.commands.seed_real_data import KTM_TZ
from catalog.models import InventoryZone, Occurrence, Place, Provider, Service
from mining.models import ScrapedFlight

from .import_scraped_intl import NOT_AIRLINES, minutes

PASS = timedelta(minutes=10)  # rows of one scrape are inserted together


def _digest(*parts) -> str:
    return hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:12]


def _at(day, clock, tz=KTM_TZ):
    return datetime.combine(day, datetime.strptime(clock, "%I:%M %p").time(), tzinfo=tz)


def _provider(airline, mode="air"):
    return (Provider.objects.filter(display_name__iexact=airline).first()
            or Provider.objects.get_or_create(id=f"prv_live_{_digest(airline)}", defaults=dict(
                legal_name=airline, display_name=airline, modes=[mode], adapter_key="scraped"))[0])


def _itineraries(rows):
    """International: nonstop flights; where a route has none, one-stop ones under a day and within 1.5x the cheapest."""
    rows = [r for r in rows if r.airline not in NOT_AIRLINES]
    direct = [r for r in rows if r.stops == "Nonstop"]
    if direct:
        return direct
    one = [r for r in rows if r.stops.startswith("1 ") and 0 < minutes(r.duration) <= 1440]
    cap = 1.5 * min((r.price for r in one), default=0)
    return [r for r in one if r.price <= cap]


def _latest_rows(origin, dest, day, since, intl=False):
    """(rows, has_sasto): newest recent pass of each source; an airline's own row beats Sasto's resale row."""
    qs = ScrapedFlight.objects.filter(origin=origin, destination=dest, travel_date=day, scraped_at__gte=since,
                                      source__in=["sasto", "yeti", "shree"], currency="NPR", price__gt=0)
    if not intl:
        qs = qs.filter(stops="Nonstop")
    found, has_sasto = {}, False
    for source in ("sasto", "yeti", "shree"):  # later sources overwrite
        mine = qs.filter(source=source)
        newest = mine.values_list("scraped_at", flat=True).order_by("-scraped_at").first()
        if not newest:
            continue
        has_sasto |= source == "sasto"
        for r in mine.filter(scraped_at__gte=newest - PASS):
            found[(r.airline.lower(), r.depart_time)] = r
    rows = list(found.values())
    return (_itineraries(rows) if intl else rows), has_sasto


@transaction.atomic
def sync_route_day(origin: Place, dest: Place, day, since):
    intl = (origin.country, dest.country) != ("NP", "NP")
    tz = ZoneInfo(origin.timezone)
    rows, complete = _latest_rows(origin.code, dest.code, day, since, intl)
    if not rows:
        return None
    now = timezone.now()
    start = datetime.combine(day, datetime.min.time(), tzinfo=tz)
    trips = Occurrence.objects.filter(mode="air", service__origin_place=origin, service__dest_place=dest,
                                      departs_at__gte=start, departs_at__lt=start + timedelta(days=1))
    keep, airlines = set(), set()
    for r in rows:
        departs = _at(day, r.depart_time, tz)
        if intl and minutes(r.duration):  # arrival clock is in another timezone, the duration is not
            arrives = departs + timedelta(minutes=minutes(r.duration))
        else:
            arrives = _at(day, r.arrive_time, tz)
        provider = _provider(r.airline)
        airlines.add(provider.id)
        if departs <= now:
            continue
        price = r.price * 100
        occ = (trips.filter(service__provider=provider, departs_at=departs, status__in=["scheduled", "unlisted"])
               .order_by("status", "id").first())  # "scheduled" sorts first
        if occ:
            occ.base_price_minor, occ.arrives_at, occ.status = price, arrives, "scheduled"
            occ.save(update_fields=["base_price_minor", "arrives_at", "status"])
            occ.zones.filter(code="ECON").update(price_minor=price)
            # shortcut: business fares are not scraped; keeps the seed's 2.8x of economy
            occ.zones.filter(code="BIZ").update(price_minor=round(price * 2.8 / 100) * 100)
        else:
            number = r.flight_number
            stops = 0 if r.stops in ("", "Nonstop") else int(r.stops.split()[0])
            seats = 180 if intl else 68
            service, _ = Service.objects.get_or_create(
                id=f"svc_live_{_digest(provider.id, origin.id, dest.id, number or r.depart_time)}",
                defaults=dict(provider=provider, mode="air", code=number or None,
                              title=f"{origin.city} → {dest.city}" + (f" ({r.stops})" if stops else ""),
                              origin_place=origin, dest_place=dest,
                              attributes={"cabin": "economy", "baggageKg": 30 if intl else 15, "stops": stops, "international": intl}))
            # shortcut: the sources give no aircraft or seat count: 68-seat ATR at home, 180 seats abroad
            occ = Occurrence.objects.create(
                id=f"occ_live_{_digest(service.id, departs.isoformat())}", service=service, mode="air",
                departs_at=departs, arrives_at=arrives, gates_open_at=departs - timedelta(minutes=60),
                base_price_minor=price, capacity=seats, provider_ref=number or None)
            InventoryZone.objects.create(id=f"z_live_{_digest(occ.id)}", occurrence=occ, code="ECON", label="Economy",
                                         price_minor=price, capacity=seats, is_reserved_seating=True)
        keep.add(occ.id)
    stale = trips.filter(status="scheduled", departs_at__gt=now).exclude(id__in=keep)
    if not complete:
        stale = stale.filter(service__provider_id__in=airlines)
    return len(keep), stale.update(status="unlisted")


class Command(BaseCommand):
    help = "Match bookable domestic flights (times and fares) to the latest scraped ones."

    def add_arguments(self, p):
        p.add_argument("--days", type=int, default=8, help="days to sync, today included")
        p.add_argument("--max-age", type=int, default=12, help="ignore scraped rows older than this many hours")
        p.add_argument("--intl", action="store_true", help="also sync routes to and from foreign airports")
        p.add_argument("--interval", type=int, default=0, help="seconds between passes; 0 = run once")

    def handle(self, *a, days, max_age, interval, intl=False, **kw):
        while True:
            since = timezone.now() - timedelta(hours=max_age)
            places = Place.objects.filter(kind="airport").exclude(code=None)
            airports = {p.code: p for p in (places if intl else places.filter(country="NP"))}
            today = timezone.now().astimezone(KTM_TZ).date()
            routes = (ScrapedFlight.objects.filter(scraped_at__gte=since, origin__in=airports, destination__in=airports,
                                                   travel_date__gte=today, travel_date__lt=today + timedelta(days=days))
                      .values_list("origin", "destination", "travel_date").order_by("origin", "destination", "travel_date").distinct())
            for o, d, day in list(routes):
                done = sync_route_day(airports[o], airports[d], day, since)
                if done:
                    self.stdout.write(f"{o}-{d} {day}: {done[0]} flights matched, {done[1]} unlisted")
            if not interval:
                return
            time.sleep(interval)
