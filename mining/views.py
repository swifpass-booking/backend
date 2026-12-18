from datetime import date, timedelta

from django.db.models import ExpressionWrapper, F, FloatField
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from accounts.throttle import throttle
from swiftpass.http import error

from catalog.models import Place

from .models import Poi, ScrapedBus, ScrapedEvent, ScrapedFlight, ScrapedStay

LIMIT = 40
FRESH_WINDOW = timedelta(hours=3)  # newest pass per search: a full pass can take over an hour, older passes are history


def _day(request):
    raw = request.GET.get("date")
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD")


def _latest(qs):
    """Rows from the newest scrape pass only, so the agent never quotes a stale fare next to a fresh one."""
    newest = qs.order_by("-scraped_at").values_list("scraped_at", flat=True).first()
    return qs.filter(scraped_at__gte=newest - FRESH_WINDOW) if newest else qs.none()


def _codes(value):
    """Airport codes for a code ("ktm") or a city name ("Pokhara"): the website sends cities, the agent sends codes."""
    if len(value) == 3 and value.isalpha():
        return [value.upper()]
    return list(Place.objects.filter(kind="airport", city__iexact=value).exclude(code=None).values_list("code", flat=True))


def _flights(g, day):
    qs = ScrapedFlight.objects.all()
    if g.get("origin"):
        qs = qs.filter(origin__in=_codes(g["origin"]))
    if g.get("destination"):
        qs = qs.filter(destination__in=_codes(g["destination"]))
    if day:
        qs = qs.filter(travel_date=day)
    return [{"airline": r.airline, "flightNumber": r.flight_number or None, "from": r.origin, "to": r.destination,
             "date": r.travel_date.isoformat(), "departs": r.depart_time, "arrives": r.arrive_time, "duration": r.duration,
             "stops": r.stops, "priceRupees": r.price, "currency": r.currency, "source": r.source, "scrapedAt": r.scraped_at}
            for r in _latest(qs).order_by("price")[:LIMIT]]


def _buses(g, day):
    qs = ScrapedBus.objects.all()
    if g.get("origin"):
        qs = qs.filter(origin__iexact=g["origin"])
    if g.get("destination"):
        qs = qs.filter(destination__iexact=g["destination"])
    if day:
        qs = qs.filter(travel_date=day)
    return [{"operator": r.operator, "busType": r.bus_type, "from": r.origin, "to": r.destination,
             "date": r.travel_date.isoformat(), "departs": r.depart_time, "arrives": r.arrive_time, "duration": r.duration,
             "priceRupees": r.price, "priceMaxRupees": r.price_max, "seatsAvailable": r.seats_available,
             "source": r.source, "scrapedAt": r.scraped_at}
            for r in _latest(qs).order_by("price")[:LIMIT]]


def _stays(g, day):
    qs = ScrapedStay.objects.all()
    if g.get("city"):
        qs = qs.filter(city__iexact=g["city"])
    if day:
        qs = qs.filter(checkin=day)
    return [{"name": r.name, "city": r.city, "checkIn": r.checkin.isoformat(), "nights": r.nights, "priceRupees": r.price,
             "currency": r.currency, "rating": r.rating, "source": r.source, "scrapedAt": r.scraped_at}
            for r in _latest(qs).order_by("price")[:LIMIT]]


def _events(g, day):
    qs = ScrapedEvent.objects.filter(starts_at__gte=(day or date.today()).isoformat())
    if g.get("city"):
        qs = qs.filter(city__iexact=g["city"])
    return [{"name": r.name, "startsAt": r.starts_at, "city": r.city, "venue": r.venue, "url": r.url,
             "source": r.source, "scrapedAt": r.scraped_at} for r in qs.order_by("starts_at")[:LIMIT]]


KINDS = {"flights": _flights, "buses": _buses, "stays": _stays, "events": _events}


@require_GET
@throttle("market", limit=300, window=60)
def market(request, kind):
    """GET /v1/market/<flights|buses|stays|events> — prices the scrapers saw recently on other sites.

    Reference data for comparing against Swiftpass offers; it is NOT bookable inventory.
    Filters: origin, destination (flights, buses), city (stays, events), date=YYYY-MM-DD.
    """
    if kind not in KINDS:
        return error(404, "not_found", f"Unknown kind. Use one of: {', '.join(KINDS)}.")
    try:
        items = KINDS[kind](request.GET, _day(request))
    except ValueError as e:
        return error(400, "validation_failed", str(e))
    return JsonResponse({"kind": kind, "count": len(items), "bookable": False,
                         "asOf": max((i["scrapedAt"] for i in items), default=None), "items": items})


@require_GET
@throttle("pois", limit=300, window=60)
def pois(request):
    """GET /v1/pois?city=&kind=restaurant|sight&tag= — places from OpenStreetMap. Prices and ratings are null unless entered by hand (priceSource="curated")."""
    g = request.GET
    qs = Poi.objects.all()
    if g.get("city"):
        qs = qs.filter(city__iexact=g["city"])
    if g.get("kind"):
        qs = qs.filter(kind=g["kind"])
    if g.get("max_price"):
        try:
            qs = qs.filter(price_min__lte=int(g["max_price"]))  # unknown price never counts as cheap
        except ValueError:
            return error(400, "validation_failed", "max_price must be a whole number of rupees")
    items = [p for p in qs.annotate(score=ExpressionWrapper((F("rating") * Coalesce(F("review_count"), 0) + 20.0) / (Coalesce(F("review_count"), 0) + 5.0), output_field=FloatField()))  # rating pulled toward 4.0 until reviews pile up: one 5.0 must not beat 4.5 from 67 people
              .order_by("-notable", F("score").desc(nulls_last=True), "name")[:500] if not g.get("tag") or g["tag"].lower() in (t.lower() for t in p.tags)][:LIMIT]
    return JsonResponse({"count": len(items), "attribution": "© OpenStreetMap contributors; Wikivoyage and Wikipedia contributors (CC BY-SA); HappyCow", "items": [
        {"name": p.name, "nameNe": p.name_ne or None, "city": p.city, "kind": p.kind, "tags": p.tags,
         "latitude": p.latitude, "longitude": p.longitude, "openingHours": p.opening_hours or None,
         "website": p.website or None, "description": p.description or None, "imageUrl": p.image_url or None, "imageCredit": p.image_credit or None, "descriptionNe": p.description_ne or None, "priceText": p.price_text or None, "rating": p.rating, "reviewCount": p.review_count, "ratingSource": p.rating_source or None, "notable": p.notable, "priceSource": p.price_source or None, "priceMinRupees": p.price_min, "priceMaxRupees": p.price_max,
         "source": p.source, "fetchedAt": p.fetched_at} for p in items]})
