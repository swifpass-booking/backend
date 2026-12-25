"""Reviews from people who actually travelled: a ticket on the booking must have been scanned at the gate."""
import re

from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.throttle import throttle
from swiftpass.http import error, parse_body

from .models import Booking, Review


@csrf_exempt
@require_http_methods(["POST"])
@throttle("review", limit=10, window=3600)
def create_review(request):
    from .views import optional_user

    body = parse_body(request) or {}
    reference = str(body.get("reference") or "").strip().upper()
    phone = re.sub(r"[\s\-()]", "", str(body.get("phone") or ""))
    rating, comment = body.get("rating"), str(body.get("comment") or "").strip()
    if type(rating) is not int or not 1 <= rating <= 5 or len(comment) > 500:
        return error(400, "validation_failed", "Give 1 to 5 stars and at most 500 characters.")
    booking = Booking.objects.filter(reference=reference).first()
    user = optional_user(request)
    owns = booking and ((user and booking.user_id == user.id) or (phone and booking.contact_phone == phone))
    if not owns:
        return error(404, "not_found", "No booking of yours has that reference.")
    if not booking.tickets.filter(status="redeemed").exists():
        return error(409, "not_travelled", "You can review after your ticket is scanned at the gate.")
    if booking.departs_at and booking.departs_at > timezone.now():  # boarding is not the trip yet
        return error(409, "not_travelled", "You can review once the trip has started.")
    try:
        with transaction.atomic():  # a duplicate must not poison the surrounding transaction
            Review.objects.create(booking=booking, rating=rating, comment=comment)
    except IntegrityError:
        return error(409, "already_reviewed", "You have already reviewed this trip.")
    return JsonResponse({"reviewed": True}, status=201)
