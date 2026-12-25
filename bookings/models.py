import hashlib
import hmac
import secrets
from functools import partial

from django.conf import settings
from django.db import models

from catalog.models import Occurrence
from swiftpass.ids import prefixed_id

REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I — matches the frontend's QR mock


def new_reference():
    return "SWP-" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(6))


def new_ticket_code():
    # Opaque bearer credential encoded in the QR. Online-only: the gate looks
    # this up against the DB rather than verifying a signature on-device —
    # see the Flutter GateValidator for the offline, signed version of this.
    return f"SWP1.{secrets.token_urlsafe(16)}"


class Booking(models.Model):
    STATUS_CHOICES = [
        ("pending_payment", "Pending payment"),
        ("confirmed", "Confirmed"),
        ("cancelled", "Cancelled"),
        ("refunded", "Refunded"),
    ]

    id = models.CharField(primary_key=True, max_length=32, default=partial(prefixed_id, "bkg"), editable=False)
    reference = models.CharField(max_length=12, unique=True, default=new_reference, editable=False)
    user = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings"
    )
    occurrence = models.ForeignKey(
        Occurrence, null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings"
    )

    # Set when a count-based (unseated) zone was bought, so its sold counter can be given back.
    zone = models.ForeignKey("catalog.InventoryZone", null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings")

    # Snapshot of the offer at purchase time — kept even if the occurrence changes later.
    offer_id = models.CharField(max_length=64)
    mode = models.CharField(max_length=10)
    title = models.CharField(max_length=255)
    provider_name = models.CharField(max_length=255)
    departs_at = models.DateTimeField(null=True, blank=True)

    contact_phone = models.CharField(max_length=20)
    contact_email = models.CharField(max_length=255, null=True, blank=True)
    payment_method = models.CharField(max_length=20)

    passenger_count = models.PositiveSmallIntegerField(default=1)
    subtotal_minor = models.IntegerField()
    fees_minor = models.IntegerField()
    total_minor = models.IntegerField()
    currency = models.CharField(max_length=3, default="NPR")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="confirmed")
    # Gateway session id: eSewa transaction_uuid or Khalti pidx (set while payment is pending).
    payment_ref = models.CharField(max_length=100, null=True, blank=True, db_index=True)
    # The redirect instructions sent to the browser, kept so a retry after a lost reply can send the traveller to the same payment.
    gateway_info = models.JSONField(null=True, blank=True, editable=False)
    paid_at = models.DateTimeField(null=True, blank=True)
    hold_until = models.DateTimeField(null=True, blank=True)  # set only for split payments: the group's deadline
    created_via = models.CharField(max_length=10, default="web")
    # "<user id or anon>:<client Idempotency-Key>" — a retried POST returns the original booking.
    idempotency_key = models.CharField(max_length=140, unique=True, null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]  # the stale-pending sweep runs on every seat-map view

    def __str__(self):
        return self.reference

    def to_dict(self):
        return {
            "bookingId": self.id,
            "reference": self.reference,
            "status": self.status,
            "offerId": self.offer_id,
            "occurrenceId": self.occurrence_id,
            "zoneId": self.zone_id,
            "mode": self.mode,
            "title": self.title,
            "providerName": self.provider_name,
            "departsAt": self.departs_at.isoformat() if self.departs_at else None,
            "contact": {"phoneE164": self.contact_phone, "email": self.contact_email},
            "payment": {"method": self.payment_method},
            "passengers": [p.to_dict() for p in self.passengers.all()],
            "tickets": [t.to_dict() for t in self.tickets.all()],
            "subtotal": {"amount": self.subtotal_minor, "currency": self.currency},
            "fees": {"amount": self.fees_minor, "currency": self.currency},
            "total": {"amount": self.total_minor, "currency": self.currency},
            "paidAt": self.paid_at.isoformat() if self.paid_at else None,
            # cancelled + paid_at set = the money arrived after the seats were released: it must be refunded by hand
            "refundDue": self.status == "cancelled" and self.paid_at is not None,
            "createdVia": self.created_via,
            "payBy": self.hold_until.isoformat() if self.hold_until else None,
            "createdAt": self.created_at.isoformat(),
        }


class Passenger(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="passengers")
    full_name = models.CharField(max_length=255)
    is_lead = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)
    seat_label = models.CharField(max_length=12, null=True, blank=True)

    # International flights only. The full passport number is never stored:
    # last 4 for display/support, a keyed hash so the same passport can be matched.
    passport_last4 = models.CharField(max_length=4, blank=True, default="")
    passport_hash = models.CharField(max_length=64, blank=True, default="", editable=False)
    nationality = models.CharField(max_length=3, blank=True, default="")
    birth_date = models.DateField(null=True, blank=True)
    passport_expiry = models.DateField(null=True, blank=True)
    sex = models.CharField(max_length=1, blank=True, default="")

    class Meta:
        ordering = ["order"]

    def set_passport(self, number, nationality, birth_date, expiry, sex):
        self.passport_last4 = number[-4:]
        self.passport_hash = hmac.new(settings.SECRET_KEY.encode(), number.encode(), hashlib.sha256).hexdigest()
        self.nationality = nationality
        self.birth_date = birth_date
        self.passport_expiry = expiry
        self.sex = sex

    def to_dict(self):
        data = {"fullName": self.full_name, "isLead": self.is_lead, "seatLabel": self.seat_label}
        if self.passport_last4:
            data["passport"] = {"numberLast4": self.passport_last4, "nationality": self.nationality}
        return data

    def __str__(self):
        return self.full_name


class Ticket(models.Model):
    STATUS_CHOICES = [
        ("issued", "Issued"),
        ("redeemed", "Redeemed"),
        ("void", "Void"),
    ]

    id = models.CharField(primary_key=True, max_length=32, default=partial(prefixed_id, "tkt"), editable=False)
    code = models.CharField(max_length=64, unique=True, default=new_ticket_code, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="tickets")
    passenger = models.OneToOneField(Passenger, on_delete=models.CASCADE, related_name="ticket")
    occurrence = models.ForeignKey(
        Occurrence, null=True, blank=True, on_delete=models.SET_NULL, related_name="tickets"
    )
    seat_label = models.CharField(max_length=12, null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="issued")
    redeemed_at = models.DateTimeField(null=True, blank=True)
    redeemed_gate = models.CharField(max_length=50, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def to_dict(self):
        return {
            "ticketId": self.id,
            "code": self.code,
            "passengerName": self.passenger.full_name,
            "seatLabel": self.seat_label,
            "zoneLabel": self.booking.zone.label if self.booking.zone_id else None,
            "status": self.status,
        }

    def __str__(self):
        return self.code


def new_share_token():
    return secrets.token_urlsafe(18)


class Share(models.Model):
    """One traveller's part of a split booking. The token is the link sent to that person."""

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="shares")
    token = models.CharField(max_length=40, unique=True, default=new_share_token, editable=False)
    name = models.CharField(max_length=255)
    amount_minor = models.IntegerField()
    order = models.PositiveSmallIntegerField(default=0)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["order"]

    def to_dict(self):
        return {"token": self.token, "name": self.name, "amount": {"amount": self.amount_minor, "currency": "NPR"}, "paid": bool(self.paid_at)}


class SharePayment(models.Model):
    """Every gateway attempt for a share, so money from an earlier attempt is never lost."""

    share = models.ForeignKey(Share, on_delete=models.CASCADE, related_name="payments")
    method = models.CharField(max_length=10)
    ref = models.CharField(max_length=100, unique=True)
    gateway_info = models.JSONField()
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Review(models.Model):
    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="review")
    rating = models.PositiveSmallIntegerField()
    comment = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def to_public_dict(self):
        lead = self.booking.passengers.first()
        return {
            "name": lead.full_name.split()[0] if lead else "Traveller",  # first name only: this is public
            "rating": self.rating,
            "comment": self.comment,
            "date": self.created_at.isoformat(),
        }
