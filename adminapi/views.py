from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, F, Q, Sum
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.models import User
from accounts.views import require_admin, require_company
from bookings.models import Booking
from bookings.notify import notify
from bookings.views import refund_booking
from carts.models import Hold
from catalog.models import Occurrence, Provider
from swiftpass.http import error

TABLE_PAGE = 10
MODE_ORDER = ["air", "bus", "rail", "event", "hotel", "resort", "hall"]


def _occurrence_row(o):
    return {
        "id": o.id,
        "title": o.service.title,
        "mode": o.mode,
        "providerName": o.service.provider.display_name,
        "departsAt": o.departs_at.isoformat(),
        "status": o.status,
        "departedAt": o.departed_at.isoformat() if o.departed_at else None,
        "capacity": o.capacity,
        "seatsSold": o.seats_sold,
        "basePrice": {"amount": o.base_price_minor, "currency": "NPR"},
    }


PAGE_SIZE = 50
SCHEDULE_SORTS = {"time": "departs_at", "-time": "-departs_at", "price": "base_price_minor", "-price": "-base_price_minor", "-sold": "-seats_sold"}


def _nepal_day(value):
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=ZoneInfo("Asia/Kathmandu"))


def _schedule(request, trips):
    """Without a query: the next 200 departures (dashboard and fleet). With one: a filtered, paged search.
    Query: from, to (Nepal days, inclusive), q, mode, provider, status, minPrice, maxPrice (rupees), seats, sort, page."""
    params = request.GET
    trips = trips.select_related("service", "service__provider")
    if params.get("fleet"):  # every vehicle leaving within a day, uncapped: the fleet page filters them itself
        now = timezone.now()
        rows = trips.filter(mode__in=["air", "bus", "rail"], status="scheduled", departs_at__gte=now, departs_at__lt=now + timedelta(days=1)).order_by("departs_at")
        return JsonResponse({"occurrences": [_occurrence_row(o) for o in rows]})
    if not params:
        rows = trips.filter(departs_at__gte=timezone.now()).order_by("departs_at")[:200]
        return JsonResponse({"occurrences": [_occurrence_row(o) for o in rows]})

    try:
        start = _nepal_day(params["from"])
        end = _nepal_day(params.get("to") or params["from"]) + timedelta(days=1)
        page = max(int(params.get("page", 1)), 1)
        prices = {
            lookup: int(params[name]) * 100
            for name, lookup in (("minPrice", "base_price_minor__gte"), ("maxPrice", "base_price_minor__lte"))
            if params.get(name)
        }
    except (KeyError, ValueError, OverflowError):
        return error(400, "validation_failed", "Give from and to as YYYY-MM-DD, prices and page as whole numbers.")

    trips = trips.filter(departs_at__gte=start, departs_at__lt=end, **prices)
    if params.get("q"):
        trips = trips.filter(Q(service__title__icontains=params["q"]) | Q(service__provider__display_name__icontains=params["q"]))
    if params.get("provider"):
        trips = trips.filter(service__provider_id=params["provider"])
    if params.get("status"):
        trips = trips.filter(status=params["status"])
    if params.get("seats") == "available":
        trips = trips.filter(seats_sold__lt=F("capacity"))
    elif params.get("seats") == "soldout":
        trips = trips.filter(seats_sold__gte=F("capacity"))

    # Counted before the type filter, so every type keeps its number while one is selected.
    mode_counts = {row["mode"]: row["n"] for row in trips.values("mode").annotate(n=Count("id")).order_by()}
    if params.get("mode"):
        trips = trips.filter(mode=params["mode"])
    total = trips.count()
    rows = trips.order_by(SCHEDULE_SORTS.get(params.get("sort"), "departs_at"), "id")[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    return JsonResponse(
        {"occurrences": [_occurrence_row(o) for o in rows], "total": total, "pageSize": PAGE_SIZE, "modeCounts": mode_counts}
    )


@require_http_methods(["GET"])
@require_admin
def stats(request):
    confirmed = Booking.objects.filter(status="confirmed")
    revenue = confirmed.aggregate(total=Sum("total_minor"))["total"] or 0

    by_mode = {row["mode"]: row["n"] for row in confirmed.values("mode").annotate(n=Count("id"))}
    bookings_by_mode = [{"mode": m, "count": by_mode.get(m, 0)} for m in MODE_ORDER]

    recent = confirmed.order_by("-created_at").select_related("zone").prefetch_related("passengers", "tickets__passenger")[:6]

    return JsonResponse(
        {
            "totalUsers": User.objects.count(),
            "totalBookings": confirmed.count(),
            "totalRevenue": {"amount": revenue, "currency": "NPR"},
            "upcomingOccurrences": Occurrence.objects.filter(
                status="scheduled", departs_at__gte=timezone.now()
            ).count(),
            "bookingsByMode": bookings_by_mode,
            "recentBookings": [b.to_dict() for b in recent],
        }
    )


def _page(request, rows):
    """One page of an ordered queryset: (rows, total). `?page=N`, 10 a page."""
    try:
        page = max(int(request.GET.get("page", 1)), 1)
    except ValueError:
        page = 1
    return rows[(page - 1) * TABLE_PAGE : page * TABLE_PAGE], rows.count()


def _booking_rows(rows):
    """Booking dicts without ticket codes: a console never needs them."""
    rows = rows.select_related("zone").prefetch_related("passengers", "tickets__passenger")
    return [{k: v for k, v in b.to_dict().items() if k != "tickets"} for b in rows]


def _bookings(request, scope):
    """`?q=` (reference, trip, traveller, phone, email) and `?status=` (a booking status, or refund_due)."""
    q, status = request.GET.get("q", "").strip(), request.GET.get("status")
    if q:
        matches = scope.filter(
            Q(reference__icontains=q) | Q(title__icontains=q) | Q(contact_phone__icontains=q)
            | Q(contact_email__icontains=q) | Q(passengers__full_name__icontains=q)
        )
        scope = scope.filter(pk__in=matches.values("pk"))  # the join on passengers would repeat rows
    if status == "refund_due":
        scope = scope.filter(status="cancelled", paid_at__isnull=False)
    elif status:
        scope = scope.filter(status=status)
    rows, total = _page(request, scope.order_by("-created_at", "id"))
    return JsonResponse({"bookings": _booking_rows(rows), "total": total, "pageSize": TABLE_PAGE})


def _booking(scope, booking_id):
    rows = _booking_rows(scope.filter(pk=booking_id))
    return JsonResponse(rows[0]) if rows else error(404, "not_found", "No such booking.")


@require_http_methods(["GET"])
@require_admin
def users(request):
    q = request.GET.get("q", "").strip()
    scope = User.objects.annotate(booking_count=Count("bookings")).order_by("-created_at", "id")
    if q:
        scope = scope.filter(Q(full_name__icontains=q) | Q(email__icontains=q) | Q(phone_e164__icontains=q))
    rows, total = _page(request, scope)
    return JsonResponse(
        {
            "users": [{**u.to_public_dict(), "createdAt": u.created_at.isoformat(), "bookingCount": u.booking_count} for u in rows],
            "total": total,
            "pageSize": TABLE_PAGE,
        }
    )


@require_http_methods(["GET"])
@require_admin
def occurrences(request):
    return _schedule(request, Occurrence.objects.all())


@require_http_methods(["GET"])
@require_admin
def bookings(request):
    return _bookings(request, Booking.objects.all())


@require_http_methods(["GET"])
@require_admin
def booking_detail(request, booking_id):
    return _booking(Booking.objects.all(), booking_id)


@require_http_methods(["GET"])
@require_company
def company_bookings(request):
    return _bookings(request, Booking.objects.filter(occurrence__service__provider_id__in=request.company_ids))


@require_http_methods(["GET"])
@require_company
def company_booking_detail(request, booking_id):
    return _booking(Booking.objects.filter(occurrence__service__provider_id__in=request.company_ids), booking_id)


@csrf_exempt
@require_http_methods(["POST"])
@require_admin
def refund(request, booking_id):
    booking = Booking.objects.filter(pk=booking_id).first()
    if not booking:
        return error(404, "not_found", "No such booking.")
    return refund_booking(booking)


@require_http_methods(["GET"])
@require_admin
def companies(request):
    """Every company on the platform with what it has sold (its fare revenue, without the platform fee)."""
    sales = {
        row["occurrence__service__provider_id"]: row
        for row in Booking.objects.filter(status="confirmed")
        .values("occurrence__service__provider_id")
        .annotate(n=Count("id"), revenue=Sum("subtotal_minor"))
    }
    rows = [
        {
            "id": p.id,
            "name": p.display_name,
            "modes": p.modes,
            "services": p.service_count,
            "bookings": sales.get(p.id, {}).get("n", 0),
            "revenue": {"amount": sales.get(p.id, {}).get("revenue", 0), "currency": "NPR"},
        }
        for p in Provider.objects.annotate(service_count=Count("services"))
    ]
    return JsonResponse({"companies": sorted(rows, key=lambda r: (-r["revenue"]["amount"], r["name"]))})


@require_http_methods(["GET"])
@require_company
def company_dashboard(request):
    """Everything one company's console shows, filtered to that company. Ticket codes are left out."""
    mine = Booking.objects.filter(occurrence__service__provider_id__in=request.company_ids)
    confirmed = mine.filter(status="confirmed")
    trips = Occurrence.objects.filter(service__provider_id__in=request.company_ids).select_related("service__provider")
    by_mode = {row["mode"]: row["n"] for row in confirmed.values("mode").annotate(n=Count("id"))}

    return JsonResponse(
        {
            "companies": [
                {"id": p.id, "name": p.display_name, "modes": p.modes}
                for p in Provider.objects.filter(id__in=request.company_ids).order_by("display_name")
            ],
            "stats": {
                "totalBookings": confirmed.count(),
                "totalRevenue": {"amount": confirmed.aggregate(total=Sum("subtotal_minor"))["total"] or 0, "currency": "NPR"},
                "upcomingOccurrences": trips.filter(status="scheduled", departs_at__gte=timezone.now()).count(),
                "bookingsByMode": [{"mode": m, "count": by_mode[m]} for m in MODE_ORDER if m in by_mode],
                "recentBookings": _booking_rows(confirmed.order_by("-created_at")[:6]),
            },
        }
    )


@require_http_methods(["GET"])
@require_company
def company_occurrences(request):
    return _schedule(request, Occurrence.objects.filter(service__provider_id__in=request.company_ids))


def _cancel(trips, occurrence_id):
    """Cancel one upcoming trip. Its travellers are offered other trips on My tickets (bookings/rescue.py)."""
    if not trips.filter(pk=occurrence_id, status="scheduled", departs_at__gt=timezone.now()).update(status="cancelled"):
        return error(409, "not_cancellable", "Only an upcoming scheduled trip can be cancelled.")
    Hold.objects.filter(occurrence_id=occurrence_id).delete()
    affected = list(Booking.objects.filter(occurrence_id=occurrence_id, status="confirmed").select_related("user", "occurrence__service__origin_place"))
    notify(affected, "cancelled")
    return JsonResponse({"affectedBookings": len(affected)})


@csrf_exempt
@require_http_methods(["POST"])
@require_admin
def cancel_occurrence(request, occurrence_id):
    return _cancel(Occurrence.objects.all(), occurrence_id)


@csrf_exempt
@require_http_methods(["POST"])
@require_company
def company_cancel_occurrence(request, occurrence_id):
    return _cancel(Occurrence.objects.filter(service__provider_id__in=request.company_ids), occurrence_id)
