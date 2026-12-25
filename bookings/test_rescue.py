import json

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from accounts.views import issue_token
from catalog.models import Occurrence, Place, Provider, Service

from .models import Booking, Passenger, Ticket


class RescueTests(TestCase):
    def setUp(self):
        provider = Provider.objects.create(id="p1", legal_name="P", display_name="P", adapter_key="x")
        places = [Place.objects.create(id=c, kind="city", name=c, city=c, country="NP", timezone="Asia/Kathmandu") for c in ("KTM", "PKR")]
        service = Service.objects.create(id="s1", provider=provider, mode="hall", title="KTM-PKR", origin_place=places[0], dest_place=places[1])

        def trip(tid, hours, price, seats_sold=0, status="scheduled"):
            return Occurrence.objects.create(
                id=tid, service=service, mode="hall", departs_at=timezone.now() + timezone.timedelta(hours=hours),
                base_price_minor=price, capacity=2, seats_sold=seats_sold, status=status,
            )

        self.old = trip("old", 24, 1000, seats_sold=1, status="cancelled")
        trip("same", 30, 1000)
        trip("dearer", 31, 2000)
        trip("full", 32, 500, seats_sold=2)
        self.user = User.objects.create(email="t@example.com", full_name="T", password_hash="x")
        self.booking = Booking.objects.create(
            user=self.user, occurrence=self.old, offer_id="f", mode="hall", title="KTM-PKR", provider_name="P",
            contact_phone="+9779800000000", payment_method="card", subtotal_minor=1000, fees_minor=50, total_minor=1050,
        )
        passenger = Passenger.objects.create(booking=self.booking, full_name="T")
        self.ticket = Ticket.objects.create(booking=self.booking, passenger=passenger, occurrence=self.old)

    def call(self, method="get", user=None, **body):
        kwargs = {"HTTP_AUTHORIZATION": f"Bearer {issue_token(user or self.user)}"}
        if method == "post":
            kwargs.update(data=json.dumps(body), content_type="application/json")
        return getattr(self.client, method)(f"/v1/bookings/{self.booking.id}/rescue", **kwargs)

    def test_offers_only_trips_that_cost_no_more_and_have_room(self):
        self.assertEqual([o["occurrenceId"] for o in self.call().json()["options"]], ["same"])

    def test_rebook_moves_seats_and_replaces_the_qr(self):
        old_code = self.ticket.code
        self.assertEqual(self.call("post", occurrenceId="same").status_code, 200)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.occurrence_id, "same")
        self.assertNotEqual(self.ticket.code, old_code)
        self.assertEqual([Occurrence.objects.get(id=i).seats_sold for i in ("old", "same")], [0, 1])
        self.assertEqual(self.call("post", occurrenceId="same").status_code, 409)  # already moved

    def test_refuses_dearer_trip_and_other_peoples_bookings(self):
        self.assertEqual(self.call("post", occurrenceId="dearer").status_code, 409)
        other = User.objects.create(email="o@example.com", full_name="O", password_hash="x")
        self.assertEqual(self.call(user=other).status_code, 404)
