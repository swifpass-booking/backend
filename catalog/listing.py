"""What a listing can honestly say about itself, and the waitlist for full or missing trips."""
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Avg, Count
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.throttle import throttle
from accounts.views import is_valid_email
from swiftpass.http import error, parse_body

from .models import Occurrence, Service, ServicePhoto, Waitlist

ON_TIME_MIN = 15  # leaving within this many minutes of the timetable counts as on time


def departure_record(service_id):
    """The last 20 recorded departures. Nothing is estimated: an unrecorded trip is left out."""
    rows = list(
        Occurrence.objects.filter(service_id=service_id, departed_at__isnull=False)
        .order_by("-departs_at")
        .values_list("departs_at", "departed_at")[:20]
    )
    delays = [max(round((left - due).total_seconds() / 60), 0) for due, left in rows]
    return {
        "recorded": len(rows),
        "onTime": sum(d <= ON_TIME_MIN for d in delays),
        "averageDelayMin": round(sum(delays) / len(delays)) if delays else None,
        "recent": [{"scheduled": due.isoformat(), "departed": left.isoformat()} for due, left in rows[:5]],
    }


@require_http_methods(["GET"])
def trust(request, service_id):
    from bookings.models import Review

    if not Service.objects.filter(pk=service_id).exists():
        return error(404, "not_found", "No such service.")
    reviews = Review.objects.filter(booking__occurrence__service_id=service_id)
    totals = reviews.aggregate(count=Count("id"), average=Avg("rating"))
    return JsonResponse(
        {
            "photos": [f"/v1/photos/{pk}" for pk in ServicePhoto.objects.filter(service_id=service_id).values_list("id", flat=True)],
            "departures": departure_record(service_id),
            "reviews": {
                "count": totals["count"],
                "average": round(totals["average"], 1) if totals["average"] else None,
                "items": [r.to_public_dict() for r in reviews.order_by("-created_at")[:10]],
            },
        }
    )


@require_http_methods(["GET"])
def photo(request, photo_id):
    row = ServicePhoto.objects.filter(pk=photo_id).first()
    if not row:
        return error(404, "not_found", "No such photo.")
    response = HttpResponse(bytes(row.data), content_type=row.content_type)
    response["Cache-Control"] = "public, max-age=86400"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@csrf_exempt
@require_http_methods(["POST"])
@throttle("waitlist", limit=10, window=3600)  # anyone can type any address: this stops using us to flood it
def join_waitlist(request):
    body = parse_body(request) or {}
    email = str(body.get("email") or "").strip().lower()
    the_date = parse_date(str(body.get("date") or ""))
    mode, origin, dest = (str(body.get(k) or "").strip()[:100] for k in ("mode", "from", "to"))
    seats = body.get("seats", 1)
    if not is_valid_email(email):
        return error(400, "validation_failed", "Enter a valid email address.")
    if not the_date or the_date < timezone.localdate():
        return error(400, "validation_failed", "Choose a date from today onwards.")
    if not mode or len(mode) > 10 or not (origin or dest):
        return error(400, "validation_failed", "Choose where you want to go.")
    if not isinstance(seats, int) or not 1 <= seats <= 9:
        return error(400, "validation_failed", "Seats must be 1 to 9.")
    Waitlist.objects.update_or_create(
        email=email, mode=mode, from_city=origin, to_city=dest, date=the_date, defaults={"seats": seats, "notified_at": None}
    )
    return JsonResponse({"waiting": True}, status=201)


def alert_waitlist(occurrence_id):
    """Call after seats open up or a trip is added. Each waiting entry is mailed once."""
    occ = (
        Occurrence.objects.select_related("service__origin_place", "service__dest_place", "service__venue_place")
        .filter(pk=occurrence_id, status="scheduled", departs_at__gt=timezone.now())
        .first()
    )
    if not occ:
        return
    service = occ.service
    cities = lambda *places: {p.city.lower() for p in places if p}
    origins, dests = cities(service.origin_place, service.venue_place), cities(service.dest_place, service.venue_place)
    waiting = Waitlist.objects.filter(mode=occ.mode, date=timezone.localtime(occ.departs_at).date(), notified_at__isnull=True)
    for w in waiting:
        if (w.from_city and w.from_city.lower() not in origins) or (w.to_city and w.to_city.lower() not in dests):
            continue
        if occ.seats_available() < w.seats:
            continue
        # The update decides who sends, so two releases at once cannot mail the same person twice.
        if not Waitlist.objects.filter(pk=w.pk, notified_at__isnull=True).update(notified_at=timezone.now()):
            continue
        when = f"{timezone.localtime(occ.departs_at):%a %d %b, %H:%M}"
        send_mail(
            f"Seats open: {service.title}",
            f"{service.title} on {when} (Nepal time) now has {occ.seats_available()} seats.\n"
            f"First come, first served: {settings.FRONTEND_BASE_URL}",
            None,
            [w.email],
            fail_silently=True,
        )
