"""Companies run their own listings: add trips, set prices and seat layouts, upload photos, record departures.

Every view takes `request.company_ids`: a list for company staff (they only ever touch their own rows), None for the super admin.
"""
import re
from datetime import timedelta
from functools import partial

from django.db import transaction
from django.db.models import Count, F as models_F, Q, Sum
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.views import require_admin, require_company
from carts.models import Hold
from catalog.listing import alert_waitlist
from catalog.models import InventoryZone, Occurrence, Place, Provider, Service, ServicePhoto
from swiftpass.http import error, parse_body
from swiftpass.ids import prefixed_id

MAX_PRICE = 100_000_000  # paisa
MAX_CAPACITY = 2000
MAX_ZONES = 8
MAX_PHOTOS = 5
MAX_PHOTO_BYTES = 1_000_000
ROUTE_MODES = ("air", "bus", "rail")
MAGIC = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}


def both(view, methods):
    """The same view for a company (scoped to itself) and for the super admin (everything)."""

    def as_admin(request, *args, **kwargs):
        request.company_ids = None
        return view(request, *args, **kwargs)

    wrap = lambda guard, v: csrf_exempt(require_http_methods(methods)(guard(v)))
    return wrap(require_company, view), wrap(require_admin, as_admin)


def _scoped(queryset, request, path):
    return queryset if request.company_ids is None else queryset.filter(**{f"{path}__in": request.company_ids})


def _int(value, low, high):
    return value if type(value) is int and low <= value <= high else None


def _zones(raw):
    """Validated seat layout [{code,label,price,capacity,reserved}], or None."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ZONES:
        return None
    zones = []
    for z in raw:
        if not isinstance(z, dict):
            return None
        code, label = str(z.get("code") or "").strip().upper(), str(z.get("label") or "").strip()
        price, capacity = _int(z.get("price"), 100, MAX_PRICE), _int(z.get("capacity"), 1, MAX_CAPACITY)
        if not re.fullmatch(r"[A-Z0-9]{1,20}", code) or not 1 <= len(label) <= 100 or price is None or capacity is None:
            return None
        zones.append({"code": code, "label": label, "price_minor": price, "capacity": capacity, "is_reserved_seating": bool(z.get("reserved"))})
    if len({z["code"] for z in zones}) != len(zones) or sum(z["capacity"] for z in zones) > MAX_CAPACITY:
        return None
    return zones


def _zone_rows(occurrence, zones):
    InventoryZone.objects.bulk_create(InventoryZone(id=prefixed_id("zon"), occurrence=occurrence, **z) for z in zones)


def _services(request):
    rows = _scoped(Service.objects.select_related("provider", "origin_place", "dest_place"), request, "provider_id")
    q = request.GET.get("q", "").strip()
    if q:
        rows = rows.filter(Q(title__icontains=q) | Q(provider__display_name__icontains=q))
    try:
        page = max(int(request.GET.get("page", 1)), 1)
    except ValueError:
        page = 1
    rows = rows.order_by("title", "id")
    shown = rows[(page - 1) * 10 : page * 10]
    mine = _scoped(Provider.objects.all(), request, "id").order_by("display_name") if request.company_ids is not None else []
    return JsonResponse(
        {
            "services": [
                {
                    "id": s.id, "title": s.title, "mode": s.mode, "providerName": s.provider.display_name,
                    "photos": [{"id": p, "url": f"/v1/photos/{p}"} for p in s.photos.values_list("id", flat=True)],
                }
                for s in shown
            ],
            "total": rows.count(),
            "pageSize": 10,
            "providers": [{"id": p.id, "name": p.display_name, "modes": p.modes} for p in mine],
        }
    )


def _new_service(request, route):
    """A route the company does not run yet."""
    if request.company_ids is None or not isinstance(route, dict):
        return None
    mode = route.get("mode")
    provider = Provider.objects.filter(pk=route.get("providerId") or request.company_ids[0]).first()
    if not provider or provider.id not in request.company_ids or mode not in provider.modes or mode not in ROUTE_MODES:
        return None
    ends = [Place.objects.filter(city__iexact=str(route.get(k) or "").strip()).order_by("id").first() for k in ("from", "to")]
    if not all(ends) or ends[0].city == ends[1].city:
        return None
    title = f"{ends[0].city} \u2192 {ends[1].city}"
    existing = Service.objects.filter(provider=provider, mode=mode, origin_place=ends[0], dest_place=ends[1]).first()
    return existing or Service.objects.create(id=prefixed_id("svc"), provider=provider, mode=mode, title=title, origin_place=ends[0], dest_place=ends[1])


def _add_trip(request):
    body = parse_body(request) or {}
    departs = parse_datetime(str(body.get("departsAt") or ""))
    arrives = parse_datetime(str(body.get("arrivesAt") or "")) if body.get("arrivesAt") else None
    price, capacity = _int(body.get("price"), 100, MAX_PRICE), _int(body.get("capacity"), 1, MAX_CAPACITY)
    if not departs or timezone.is_naive(departs) or departs <= timezone.now() or departs > timezone.now() + timedelta(days=400):
        return error(400, "validation_failed", "Choose a departure time in the future.")
    if arrives and (timezone.is_naive(arrives) or arrives <= departs):
        return error(400, "validation_failed", "Arrival must be after departure.")
    if price is None or capacity is None:
        return error(400, "validation_failed", "Enter a price and a number of seats.")
    with transaction.atomic():
        service = (
            _scoped(Service.objects, request, "provider_id").filter(pk=body.get("serviceId")).first()
            if body.get("serviceId")
            else _new_service(request, body.get("route"))
        )
        if not service:
            return error(400, "validation_failed", "Choose one of your services, or a route between two known cities.")
        if Occurrence.objects.filter(service=service, departs_at=departs, status="scheduled").exists():
            return error(409, "duplicate", "That service already has a trip at this time.")
        trip = Occurrence.objects.create(
            id=prefixed_id("occ"), service=service, mode=service.mode, departs_at=departs, arrives_at=arrives, base_price_minor=price, capacity=capacity
        )
        # Copy the layout of the last trip on this service, at the new price for its cheapest class.
        last = service.occurrences.exclude(pk=trip.pk).filter(zones__isnull=False).order_by("-departs_at").first()
        old = list(last.zones.order_by("price_minor")) if last else []
        if old and sum(z.capacity for z in old) == capacity:
            ratio = price / old[0].price_minor
            _zone_rows(trip, [{"code": z.code, "label": z.label, "price_minor": round(z.price_minor * ratio), "capacity": z.capacity, "is_reserved_seating": z.is_reserved_seating} for z in old])
        else:
            _zone_rows(trip, [{"code": "STD", "label": "Standard", "price_minor": price, "capacity": capacity, "is_reserved_seating": service.mode in ROUTE_MODES}])
        transaction.on_commit(partial(alert_waitlist, trip.id))
    return JsonResponse({"id": trip.id}, status=201)


def _trip(request, occurrence_id):
    """One trip's price and seat layout. POST {price} or {zones:[...]} to change them. Sold bookings keep what they paid."""
    with transaction.atomic():
        trip = _scoped(Occurrence.objects.select_for_update(of=("self",)).select_related("service"), request, "service__provider_id").filter(pk=occurrence_id).first()
        if not trip:
            return error(404, "not_found", "No such trip.")
        sold = trip.seats_sold > 0 or Hold.objects.filter(occurrence=trip, expires_at__gt=timezone.now()).exists()
        if request.method == "POST":
            if trip.status != "scheduled" or trip.departs_at <= timezone.now():
                return error(409, "not_editable", "Only an upcoming trip can be changed.")
            body = parse_body(request) or {}
            current = {z.code: z for z in trip.zones.all()}
            zones = _zones(body.get("zones")) if "zones" in body else None
            price = _int(body.get("price"), 100, MAX_PRICE)
            if "zones" in body and zones is None:
                return error(400, "validation_failed", "Each class needs a short code, a name, a price and a number of seats.")
            if zones:
                layout = lambda rows: sorted((r[0], r[1], r[2]) for r in rows)
                changed = layout((z["code"], z["capacity"], z["is_reserved_seating"]) for z in zones) != layout((z.code, z.capacity, z.is_reserved_seating) for z in current.values())
                if changed and sold:
                    return error(409, "seats_sold", "Seats are already sold or held: only prices and names can change now.")
                if changed:
                    trip.zones.all().delete()
                    _zone_rows(trip, zones)
                    trip.capacity = sum(z["capacity"] for z in zones)
                else:
                    for z in zones:
                        InventoryZone.objects.filter(pk=current[z["code"]].pk).update(price_minor=z["price_minor"], label=z["label"])
                trip.base_price_minor = min(z["price_minor"] for z in zones)
            elif price is not None:
                ratio = price / trip.base_price_minor
                for z in current.values():
                    InventoryZone.objects.filter(pk=z.pk).update(price_minor=round(z.price_minor * ratio))
                trip.base_price_minor = price
            else:
                return error(400, "validation_failed", "Enter a price.")
            trip.save(update_fields=["base_price_minor", "capacity"])
            transaction.on_commit(partial(alert_waitlist, trip.id))
        return JsonResponse(
            {
                "id": trip.id, "title": trip.service.title, "price": trip.base_price_minor, "seatsSold": trip.seats_sold, "layoutLocked": sold,
                "zones": [{"code": z.code, "label": z.label, "price": z.price_minor, "capacity": z.capacity, "reserved": z.is_reserved_seating} for z in trip.zones.order_by("price_minor", "code")],
            }
        )


def _departed(request, occurrence_id):
    """Record that the vehicle left just now. Written once and never edited, so the history can be trusted."""
    now = timezone.now()
    trips = _scoped(Occurrence.objects, request, "service__provider_id").filter(pk=occurrence_id)
    if not trips.filter(
        departed_at__isnull=True, status="scheduled", departs_at__lte=now + timedelta(hours=1), departs_at__gte=now - timedelta(hours=24)
    ).update(departed_at=now):
        return error(409, "not_departable", "Record it once, between one hour before and one day after the scheduled time.")
    return JsonResponse({"departedAt": now.isoformat()})


def _add_photo(request, service_id):
    service = _scoped(Service.objects, request, "provider_id").filter(pk=service_id).first()
    if not service:
        return error(404, "not_found", "No such service.")
    data = request.body if int(request.headers.get("Content-Length") or 0) <= MAX_PHOTO_BYTES else b""
    kind = next((t for magic, t in MAGIC.items() if data.startswith(magic)), None)
    if not kind and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        kind = "image/webp"
    if not kind:  # the bytes decide, not the header
        return error(400, "validation_failed", "Upload a JPEG, PNG or WebP photo under 1 MB.")
    if service.photos.count() >= MAX_PHOTOS:
        return error(409, "too_many", f"At most {MAX_PHOTOS} photos. Delete one first.")
    photo = ServicePhoto.objects.create(service=service, data=data, content_type=kind)
    return JsonResponse({"id": photo.id}, status=201)


def _delete_photo(request, photo_id):
    deleted, _ = _scoped(ServicePhoto.objects, request, "service__provider_id").filter(pk=photo_id).delete()
    return JsonResponse({}) if deleted else error(404, "not_found", "No such photo.")


def suggest(price, trips, fill):
    """(suggested price in paisa, why). A plain rule, not a forecast: nothing here knows about demand we did not see."""
    if trips < 5:
        return price, "Too few trips to judge"
    step = 1.1 if fill >= 0.8 else 0.9 if fill <= 0.3 else 1
    why = {1.1: "Sells out: try 10% more", 0.9: "Mostly empty: try 10% less", 1: "Selling well at this price"}[step]
    return (round(price * step / 1000) * 1000 if step != 1 else price), why


def _demand(request):
    """How full each service ran over the last 30 days and the next 3."""
    now = timezone.now()
    trips = _scoped(Occurrence.objects, request, "service__provider_id").filter(
        status__in=["scheduled", "completed"], departs_at__gte=now - timedelta(days=30), departs_at__lte=now + timedelta(days=3)
    )
    grouped = trips.values("service_id", "service__title", "service__provider__display_name").annotate(
        trips=Count("id"), sold=Sum("seats_sold"), seats=Sum("capacity"), price=Sum("base_price_minor"), full=Count("id", filter=Q(seats_sold__gte=models_F("capacity")))
    )
    rows = []
    for g in grouped:
        fill = g["sold"] / g["seats"] if g["seats"] else 0
        price = round(g["price"] / g["trips"])
        suggested, why = suggest(price, g["trips"], fill)
        rows.append(
            {
                "serviceId": g["service_id"], "title": g["service__title"], "providerName": g["service__provider__display_name"],
                "trips": g["trips"], "fillPercent": round(fill * 100), "soldOut": g["full"], "averagePrice": price, "suggestedPrice": suggested, "reason": why,
            }
        )
    rows.sort(key=lambda r: (-r["fillPercent"], r["title"]))
    return JsonResponse({"routes": rows})


company_services, admin_services = both(_services, ["GET"])
company_add_trip, admin_add_trip = both(_add_trip, ["POST"])
company_trip, admin_trip = both(_trip, ["GET", "POST"])
company_departed, admin_departed = both(_departed, ["POST"])
company_add_photo, admin_add_photo = both(_add_photo, ["POST"])
company_delete_photo, admin_delete_photo = both(_delete_photo, ["DELETE"])
company_demand, admin_demand = both(_demand, ["GET"])
