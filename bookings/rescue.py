"""Disruption rescue: when a trip is cancelled, its travellers move to another trip on the same route in one step.

Policy: the move is free and only offered to trips that cost the same or less than what was paid. A cheaper
trip does not pay back the difference. Delays are not a trigger: a delay is only known once the vehicle moves.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from carts.models import Hold
from catalog import seating
from catalog.models import InventoryZone, Occurrence

from .models import Booking, new_ticket_code

WINDOW = timedelta(hours=72)
MIN_NOTICE = timedelta(hours=1)
MAX_OPTIONS = 6


class RescueError(Exception):
    pass


def is_disrupted(booking):
    return bool(booking.status == "confirmed" and booking.occurrence and booking.occurrence.status == "cancelled")


def _seats_for(booking, trip):
    """(seat labels, zone, subtotal) the party would get on `trip`, or None if it cannot take them."""
    n = booking.passenger_count
    held = Hold.objects.filter(occurrence=trip, expires_at__gt=timezone.now()).aggregate(q=Sum("qty"))["q"] or 0
    if trip.seats_available() - held < n:
        return None
    sections = seating.build_sections(trip)
    if sections:
        labels = seating.pick_default(trip, n)
        if not labels:
            return None
        index = seating.seat_index(sections)
        return labels, None, sum(index[label][0]["price"]["amount"] for label in labels)
    zone = trip.zones.filter(price_minor=trip.base_price_minor).order_by("id").first()
    if zone and zone.seats_left() < n:
        return None
    return [None] * n, zone, (zone.price_minor if zone else trip.base_price_minor) * n


def _passports_cover(booking, trip):
    from .views import is_international  # views imports this module

    if not is_international(trip):
        return True
    day = trip.departs_at.date()
    return all(p.passport_hash and p.passport_expiry and p.passport_expiry > day for p in booking.passengers.all())


def options(booking):
    """Trips this booking can move to for free, soonest first: [(occurrence, seats, zone, subtotal)]."""
    if not is_disrupted(booking):
        return []
    old = booking.occurrence
    origin, dest = old.service.origin_place, old.service.dest_place
    if not origin or not dest:  # events and stays have no route to match
        return []
    now = timezone.now()
    trips = (
        Occurrence.objects.select_related("service", "service__provider")
        .filter(
            status="scheduled",
            service__origin_place__city=origin.city,
            service__dest_place__city=dest.city,
            departs_at__gt=now + MIN_NOTICE,
            departs_at__lte=max(now, old.departs_at) + WINDOW,
        )
        .exclude(pk=old.pk)
        .order_by("departs_at")[:60]
    )
    found = []
    for trip in trips:
        seats = _seats_for(booking, trip)
        if seats and seats[2] <= booking.subtotal_minor and _passports_cover(booking, trip):
            found.append((trip, *seats))
            if len(found) == MAX_OPTIONS:
                break
    return found


def rebook(booking_id, occurrence_id):
    """Move the booking onto the chosen trip. Old QR codes stop working; the money paid stays as it was."""
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking_id)
        if not is_disrupted(booking):
            raise RescueError("This booking does not need a new trip.")
        if booking.tickets.filter(status="redeemed").exists():
            raise RescueError("A ticket on this booking was already used.")
        Occurrence.objects.select_for_update().filter(pk=occurrence_id).first()  # no one else sells these seats meanwhile
        chosen = next((o for o in options(booking) if o[0].id == occurrence_id), None)
        if not chosen:
            raise RescueError("That trip is no longer available. Pick another.")
        trip, labels, zone, _ = chosen
        n = booking.passenger_count

        Occurrence.objects.filter(pk=booking.occurrence_id).update(seats_sold=F("seats_sold") - n)
        if booking.zone_id:
            InventoryZone.objects.filter(pk=booking.zone_id).update(seats_sold=F("seats_sold") - n)
        Occurrence.objects.filter(pk=trip.pk).update(seats_sold=F("seats_sold") + n)
        if zone:
            InventoryZone.objects.filter(pk=zone.pk).update(seats_sold=F("seats_sold") + n)

        booking.occurrence, booking.zone, booking.offer_id = trip, zone, f"ofr_{trip.id}"
        booking.mode, booking.title, booking.departs_at = trip.mode, trip.service.title, trip.departs_at
        booking.provider_name = trip.service.provider.display_name
        booking.save(update_fields=["occurrence", "zone", "offer_id", "mode", "title", "departs_at", "provider_name"])
        for passenger, label in zip(booking.passengers.all(), labels):
            passenger.seat_label = label
            passenger.save(update_fields=["seat_label"])
            booking.tickets.filter(passenger=passenger).update(occurrence=trip, seat_label=label, code=new_ticket_code())
    return Booking.objects.get(pk=booking_id)
