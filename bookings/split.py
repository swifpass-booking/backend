"""A group pays one booking in parts: each traveller pays their own seat by eSewa or Khalti.

The seats are held until a deadline. Tickets are issued only when every share is paid. If the deadline
passes, the seats are released and whatever was paid shows as refund due.
"""
import logging
import secrets
from datetime import timedelta
from types import SimpleNamespace

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.throttle import throttle
from swiftpass.http import error, parse_body

from . import gateways
from .models import Booking, Share, SharePayment
from .notify import notify

log = logging.getLogger(__name__)

METHODS = ("esewa", "khalti")
HOLD = timedelta(hours=2)
CLOSE_BEFORE = timedelta(hours=1)  # everyone must have paid this long before departure
MIN_HOLD = timedelta(minutes=15)


def deadline(departs_at):
    """When a split booking made now must be fully paid, or None when the trip is too close."""
    now = timezone.now()
    until = min(now + HOLD, departs_at - CLOSE_BEFORE)
    return until if until - now >= MIN_HOLD else None


def create_shares(booking, passengers, amounts):
    Share.objects.bulk_create(
        Share(booking=booking, name=p.full_name, amount_minor=a, order=p.order) for p, a in zip(passengers, amounts)
    )


def public(share):
    """What anyone holding the link may see: no phone, no email, no ticket codes."""
    b = share.booking
    shares = list(b.shares.all())
    return {
        **share.to_dict(),
        "title": b.title,
        "providerName": b.provider_name,
        "departsAt": b.departs_at.isoformat() if b.departs_at else None,
        "status": b.status,
        "payBy": b.hold_until.isoformat() if b.hold_until else None,
        "paidCount": sum(bool(s.paid_at) for s in shares),
        "shareCount": len(shares),
    }


@require_http_methods(["GET"])
def share_detail(request, token):
    share = Share.objects.select_related("booking").filter(token=token).first()
    if not share:
        return error(404, "not_found", "No such payment link.")
    return JsonResponse(public(share))


@csrf_exempt
@require_http_methods(["POST"])
@throttle("share-pay", limit=20, window=600)
def share_pay(request, token):
    method = (parse_body(request) or {}).get("method")
    if method not in METHODS:
        return error(400, "validation_failed", "Choose eSewa or Khalti.")
    share = Share.objects.select_related("booking").filter(token=token).first()
    if not share:
        return error(404, "not_found", "No such payment link.")
    b = share.booking
    if share.paid_at:
        return error(409, "already_paid", "This share is already paid.")
    if b.status != "pending_payment" or b.hold_until <= timezone.now():
        return error(409, "booking_closed", "The time to pay for this booking has ended.")

    ref = f"{b.reference}-{share.order}{secrets.token_hex(3)}"
    # The gateways read these fields off a booking; for a share they see only this person's part.
    part = SimpleNamespace(
        total_minor=share.amount_minor, reference=ref, title=b.title, passengers=b.passengers,
        contact_email=b.contact_email, contact_phone=b.contact_phone,
    )
    try:
        info = (gateways.esewa_start(part, ref) if method == "esewa" else gateways.khalti_start(part))
    except gateways.GatewayError as e:
        return error(502, "gateway_unavailable", str(e))
    SharePayment.objects.create(share=share, method=method, ref=info.get("pidx", ref), gateway_info=info)
    return JsonResponse({"gateway": info})


def settle(payment, paid_minor):
    """The gateway says `paid_minor` was paid for one attempt. Confirms the booking once every share is in."""
    if paid_minor != payment.share.amount_minor:
        return error(409, "amount_mismatch", "The paid amount does not match your share.")
    from .views import _issue_tickets  # views imports this module

    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=payment.share.booking_id)
        payment = SharePayment.objects.select_related("share").get(pk=payment.pk)
        share = payment.share
        if not payment.paid_at:
            payment.paid_at = timezone.now()
            payment.save(update_fields=["paid_at"])
            if share.paid_at:
                log.error("Share paid twice on %s: refund %s (%s)", booking.reference, paid_minor, payment.ref)
            else:
                share.paid_at = payment.paid_at
                share.save(update_fields=["paid_at"])
        if booking.status == "pending_payment" and not booking.shares.filter(paid_at__isnull=True).exists():
            booking.status, booking.paid_at = "confirmed", timezone.now()
            booking.save(update_fields=["status", "paid_at"])
            _issue_tickets(booking)
            transaction.on_commit(lambda: notify([booking], "confirmed"))
        elif booking.status == "cancelled" and not booking.paid_at:
            booking.paid_at = timezone.now()  # cancelled + paid_at = refund due
            booking.save(update_fields=["paid_at"])
    share.booking = booking
    return JsonResponse({"share": public(share)})


def paid_minor_of(payment):
    """For reconcile: what the gateway says about an attempt whose payer never came back."""
    amount = payment.share.amount_minor
    if payment.method == "esewa":
        return amount if gateways.esewa_status(payment.ref, gateways._rupees(amount)) == "COMPLETE" else None
    if payment.ref.startswith("demo-"):
        return None
    status, paid = gateways.khalti_check(payment.ref)
    return paid if status == "Completed" else None
