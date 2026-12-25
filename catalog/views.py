import math
import uuid


from django.db.models import F, Prefetch, Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.throttle import throttle
from swiftpass.http import error, parse_body

from .tracking import build_tracking

from carts.models import Hold

from .models import Occurrence, VehiclePosition


MAX_LEGS = 5
MAX_OFFERS_PER_LEG = 200


@csrf_exempt
@require_http_methods(["POST"])
# Generous: the voice agent searches from one server address on behalf of every traveller.
@throttle("search", limit=300, window=60)
def search(request):
    """POST /v1/search — the only 'safe' read tool the agent uses to find offers.

    Only single-leg search is implemented (no cross-provider bundling): each
    leg in the request is queried independently and its matches are merged
    into one offers[] list, same as a one-leg trip would be.
    """
    body = parse_body(request)
    if body is None:
        return error(400, "validation_failed", "Malformed request body.")

    legs = body.get("legs") or []
    if not isinstance(legs, list) or not legs or len(legs) > MAX_LEGS or not all(isinstance(l, dict) for l in legs):
        return error(400, "validation_failed", f"Provide 1-{MAX_LEGS} legs.")

    modes = body.get("modes")
    if modes is not None and not (isinstance(modes, list) and all(isinstance(m, str) for m in modes)):
        return error(400, "validation_failed", "modes must be a list of strings.")
    max_price = body.get("maxPrice")
    if max_price is not None and (isinstance(max_price, bool) or not isinstance(max_price, (int, float))):
        return error(400, "validation_failed", "maxPrice must be a number.")

    offers = []
    partial_failures = []
    for leg in legs:
        date_str = leg.get("date")
        the_date = parse_date(date_str) if isinstance(date_str, str) and date_str else None
        if date_str and not the_date:
            partial_failures.append({"providerId": "search", "reason": f"invalid leg date {date_str!r}"})
            continue

        qs = Occurrence.objects.select_related(
            "service", "service__provider", "service__origin_place", "service__dest_place", "service__venue_place"
        ).prefetch_related(
            "zones", Prefetch("zones__holds", queryset=Hold.objects.filter(expires_at__gt=timezone.now()), to_attr="active_holds")
        ).filter(status="scheduled")
        qs = qs.filter(departs_at__gt=timezone.now())  # never list what already left (even for today): create_booking would refuse it
        if the_date:
            qs = qs.filter(departs_at__date=the_date)

        if modes:
            qs = qs.filter(mode__in=modes)
        if max_price is not None:
            qs = qs.filter(base_price_minor__lte=max_price)

        for key, field in (("from", "origin_place"), ("to", "dest_place")):
            term = str(leg.get(key) or "").strip()
            if term:
                qs = qs.filter(_place_q(field, term) | _place_q("venue_place", term))

        offers.extend(o.to_offer_dict() for o in qs.order_by("departs_at")[:MAX_OFFERS_PER_LEG])

    return JsonResponse(
        {
            "requestId": f"req_{uuid.uuid4().hex[:16]}",
            "offers": offers,
            "bundles": [],
            "nextCursor": None,
            "partialFailures": partial_failures,
        }
    )


def _place_q(field, term):
    """Same match the old Python loop did: city or name contains the term, or the code equals it."""
    prefix = f"service__{field}"
    return (
        Q(**{f"{prefix}__city__icontains": term})
        | Q(**{f"{prefix}__name__icontains": term})
        | Q(**{f"{prefix}__code__iexact": term})
    )


@require_http_methods(["GET"])
def seatmap(request, occurrence_id):
    from . import seating

    occurrence = (
        Occurrence.objects.select_related("service").filter(id=occurrence_id).first()
    )
    if not occurrence:
        return error(404, "validation_failed", "No such occurrence.")

    from bookings.views import _release_stale_pending

    if _release_stale_pending():  # abandoned payments must not keep seats looking sold
        occurrence.refresh_from_db()
    sections, seats = seating.seatmap(occurrence)
    return JsonResponse(
        {
            "occurrenceId": occurrence.id,
            "mode": occurrence.mode,
            "isReservedSeating": bool(sections),
            "layout": {"rows": sum(len(s["rows"]) for s in sections), "columns": [], "aisleAfter": []},
            "sections": sections,
            "seats": seats,
            "snapshotAt": timezone.now().isoformat(),
        }
    )


@require_http_methods(["GET"])
def places(request):
    """GET /v1/places?mode=bus — distinct cities that have scheduled trips/events for a mode
    (powers the search form's From/To/City pickers)."""
    mode = request.GET.get("mode")
    qs = Occurrence.objects.filter(status="scheduled")
    if mode:
        qs = qs.filter(mode=mode)
    if request.GET.get("scope") == "international":  # only trips whose two ends are in different countries
        qs = qs.exclude(service__origin_place__country=F("service__dest_place__country"))
    elif mode == "air":  # the plain Flights pill is local: both ends in the same country
        qs = qs.filter(service__origin_place__country=F("service__dest_place__country"))
    cities = set()
    for field in ("origin_place", "dest_place", "venue_place"):
        cities.update(c for c in qs.values_list(f"service__{field}__city", flat=True).distinct() if c)
    return JsonResponse({"mode": mode, "cities": sorted(cities)})


@require_http_methods(["GET"])
def lexicon(request):
    """GET /v1/lexicon — every place and event name (English + Nepali), so speech-to-text can be biased toward them."""
    from .models import Place, Provider, Service

    names = set()
    for name, name_ne, city in Place.objects.values_list("name", "name_ne", "city"):
        names.update(n for n in (name, name_ne, city) if n)
    names.update(Service.objects.filter(mode="event").values_list("title", flat=True))
    names.update(n for n in Service.objects.filter(mode="event").values_list("title_ne", flat=True) if n)
    names.update(n for n in Provider.objects.values_list("display_name_ne", flat=True) if n)
    return JsonResponse({"names": sorted(names)})


@require_http_methods(["GET"])
def featured(request):
    """GET /v1/featured — up to 4 upcoming offers, one per mode first (home page highlights)."""
    upcoming = (
        Occurrence.objects.filter(status="scheduled", departs_at__gt=timezone.now())
        .select_related("service", "service__provider", "service__origin_place", "service__dest_place", "service__venue_place")
        .order_by("departs_at")
    )
    modes = upcoming.order_by().values_list("mode", flat=True).distinct()
    picked = sorted((upcoming.filter(mode=m).first() for m in modes), key=lambda o: o.departs_at)[:4]
    if len(picked) < 4:
        picked += list(upcoming.exclude(pk__in=[o.pk for o in picked])[: 4 - len(picked)])
    return JsonResponse({"offers": [o.to_offer_dict() for o in picked[:4]]})




def _alert_if_late(occ, data):
    """Email the travellers the first time a GPS fix shows the trip badly late."""
    from bookings.models import Booking
    from bookings.notify import notify
    from live.status import DELAY_WARNING_MIN, delay_minutes

    delay = delay_minutes(occ, data, timezone.now())
    if delay is None or delay < DELAY_WARNING_MIN:
        return
    # The update decides who sends: two fixes arriving together must not mail everyone twice.
    if Occurrence.objects.filter(pk=occ.pk, delay_alert_at__isnull=True).update(delay_alert_at=timezone.now()):
        travellers = Booking.objects.filter(occurrence=occ, status="confirmed").select_related("user", "occurrence__service__origin_place")
        notify(travellers, "delayed", f"It is about {delay} minutes late.")


@csrf_exempt
@require_http_methods(["GET", "POST"])
def tracking(request, occurrence_id):
    """GET  /v1/occurrences/<id>/tracking — where is this bus/train/flight right now?
    POST /v1/occurrences/<id>/tracking — operator staff push a GPS fix {lat, lng, speedKmh?, heading?}.

    With a fix newer than 10 minutes the position is `source: "gps"`. Otherwise it is estimated from
    the timetable along the straight line between origin and destination and marked `"simulated"` —
    the UI shows that label so nobody mistakes an estimate for a real GPS reading.
    """
    occ = (
        Occurrence.objects.select_related("service", "service__origin_place", "service__dest_place")
        .filter(id=occurrence_id)
        .first()
    )
    if not occ:
        return error(404, "not_found", "No such trip.")

    if request.method == "POST":
        from accounts import authz
        from accounts.jwt import decode_token, request_token

        token, _ = request_token(request)
        user_id = decode_token(token) if token else None
        if not user_id or not authz.can_track(user_id, occ.id):
            return error(403, "forbidden", "Only operator staff can report vehicle positions.")
        body = parse_body(request) or {}
        try:
            lat, lng = float(body["lat"]), float(body["lng"])
            speed, heading = (None if body.get(k) is None else float(body[k]) for k in ("speedKmh", "heading"))
        except (ValueError, KeyError, TypeError):
            return error(400, "validation_failed", "lat and lng are required numbers; speedKmh and heading must be numbers.")
        if not all(math.isfinite(x) for x in (lat, lng, speed or 0, heading or 0)):
            return error(400, "validation_failed", "Numbers must be finite.")
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            return error(400, "validation_failed", "Coordinates out of range.")
        VehiclePosition.objects.update_or_create(
            occurrence=occ,
            defaults={
                "latitude": lat,
                "longitude": lng,
                "speed_kmh": speed,
                "heading": heading,
                "updated_at": timezone.now(),
            },
        )

    data = build_tracking(occ)
    if data is None:
        return error(422, "not_trackable", "This trip has no route to show on a map (events are not tracked).")
    if request.method == "POST":
        _alert_if_late(occ, data)
    return JsonResponse(data)
