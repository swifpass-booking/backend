"""Make bookable buses match the scraped BusSewa ones: same operators, times, fares and free seats. Run after `mine_services`.

Only routes the catalog already has are synced. Other scheduled trips on a synced route and day are set to "unlisted",
which hides them from search and booking without cancelling anyone's ticket.
"""
import re
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from catalog.management.commands.seed_real_data import KTM_TZ
from catalog.models import InventoryZone, Occurrence, Service
from mining.models import ScrapedBus

from .sync_domestic_flights import PASS, _at, _digest, _provider


@transaction.atomic
def sync_route_day(origin, dest, day, since):
    qs = ScrapedBus.objects.filter(origin=origin.city, destination=dest.city, travel_date=day, source="bussewa",
                                   scraped_at__gte=since, price__gt=0)
    newest = qs.values_list("scraped_at", flat=True).order_by("-scraped_at").first()
    if not newest:
        return None
    now, keep = timezone.now(), set()
    for r in qs.filter(scraped_at__gte=newest - PASS):
        departs = _at(day, r.depart_time)
        if departs <= now:
            continue
        hours = re.search(r"\d+(\.\d+)?", r.duration)
        arrives = departs + timedelta(hours=float(hours.group())) if hours else None
        price = r.price * 100
        provider = _provider(r.operator, "bus")
        service, _ = Service.objects.get_or_create(
            id=f"svc_live_{_digest(provider.id, origin.id, dest.id, r.bus_type, r.depart_time)}",
            defaults=dict(provider=provider, mode="bus", title=f"{origin.city} → {dest.city}", origin_place=origin, dest_place=dest,
                          attributes={"coachType": r.bus_type or "deluxe", "amenities": [],
                                      "hasAc": bool(re.search(r"\bA/?C\b", r.bus_type, re.I)) and "non" not in r.bus_type.lower()}))
        occ_id = f"occ_live_{_digest(service.id, departs.isoformat())}"
        occ = Occurrence.objects.filter(id=occ_id).first() or Occurrence(
            id=occ_id, service=service, mode="bus", departs_at=departs, capacity=30)
        occ.arrives_at, occ.base_price_minor, occ.status = arrives, price, "scheduled"
        if r.seats_available is not None:  # free seats on their site, plus the ones already sold here
            occ.capacity = r.seats_available + occ.seats_sold
        occ.save()
        InventoryZone.objects.update_or_create(
            id=f"z_live_{_digest(occ.id)}",
            defaults=dict(occurrence=occ, code="DELUXE", label=(r.bus_type or "Seat")[:100], price_minor=price,
                          capacity=occ.capacity, is_reserved_seating=True))
        keep.add(occ.id)
    if not keep:
        return None
    start = _at(day, "12:00 AM")
    stale = Occurrence.objects.filter(mode="bus", status="scheduled", service__origin_place__city=origin.city,
                                      service__dest_place__city=dest.city, departs_at__gt=now,
                                      departs_at__gte=start, departs_at__lt=start + timedelta(days=1)).exclude(id__in=keep)
    return len(keep), stale.update(status="unlisted")


class Command(BaseCommand):
    help = "Match bookable buses (operators, times, fares, seats) to the latest scraped ones."

    def add_arguments(self, p):
        p.add_argument("--days", type=int, default=31, help="days to sync, today included")
        p.add_argument("--max-age", type=int, default=24, help="ignore scraped rows older than this many hours")

    def handle(self, *a, days, max_age, **kw):
        since = timezone.now() - timedelta(hours=max_age)
        routes = {}
        for s in Service.objects.filter(mode="bus").select_related("origin_place", "dest_place").order_by("id"):
            routes.setdefault((s.origin_place.city, s.dest_place.city), (s.origin_place, s.dest_place))
        today = timezone.now().astimezone(KTM_TZ).date()
        for origin, dest in routes.values():
            for n in range(days):
                day = today + timedelta(days=n)
                done = sync_route_day(origin, dest, day, since)
                if done:
                    self.stdout.write(f"{origin.city}-{dest.city} {day}: {done[0]} buses matched, {done[1]} unlisted")
