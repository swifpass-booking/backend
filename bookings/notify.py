"""Traveller alerts by email. Sending never breaks the action that caused it: a failure is only logged.

Ticket codes are never put in an email: whoever holds one can get in.
shortcut: sent inside the request, one connection per batch. Move to a task queue when a trip holds hundreds of bookings.
"""
import logging

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.utils import timezone

log = logging.getLogger(__name__)

TEXT = {
    "confirmed": ("Booking confirmed", "Your booking is confirmed."),
    "cancelled": ("Your trip was cancelled", "The operator cancelled this trip. Open My tickets to move to another one at no extra charge."),
    "rebooked": ("Your new tickets", "Your booking moved to a new trip. Your old QR codes no longer work."),
    "delayed": ("Your trip is running late", "The vehicle is running behind the timetable."),
}


def _message(booking, kind, extra):
    to = booking.contact_email or (booking.user.email if booking.user else None)
    if not to:
        return None
    subject, line = TEXT[kind]
    when = f"{timezone.localtime(booking.departs_at):%a %d %b %Y, %H:%M} (Nepal time)" if booking.departs_at else ""
    origin = booking.occurrence and booking.occurrence.service.origin_place
    body = "\n".join(
        part
        for part in (
            line, extra, "",
            f"{booking.title} with {booking.provider_name}",
            when,
            f"Boarding: {origin.name}" if origin else "",
            f"Reference: {booking.reference}", "",
            f"My tickets: {settings.FRONTEND_BASE_URL}/tickets",
        )
        if part is not None
    )
    return EmailMessage(f"{subject}: {booking.reference}", body, to=[to])


def notify(bookings, kind, extra=""):
    try:
        messages = [m for m in (_message(b, kind, extra) for b in bookings) if m]
        if messages:
            get_connection().send_messages(messages)
    except Exception:  # a mail server being down must not undo a booking or a cancellation
        log.exception("Could not send %s emails", kind)
