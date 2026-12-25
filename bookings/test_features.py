"""Split payment, verified reviews, waitlist, departure record and company self-service."""
import json
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.jwt import issue_token
from accounts.models import User
from adminapi.selfserve import suggest
from catalog.listing import alert_waitlist, departure_record
from catalog.models import InventoryZone, Occurrence, Place, Provider, Service, Waitlist

from .models import Booking, Review, Share, SharePayment
from .views import _release_stale_pending


@override_settings(DEMO_INSTANT_PAYMENT=True, KHALTI_SECRET_KEY="", CACHES={"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}})
class Features(TestCase):
    def setUp(self):
        ktm, pkr = (Place.objects.create(id=c, kind="city", name=c, city=c, country="NP", timezone="Asia/Kathmandu") for c in ("Kathmandu", "Pokhara"))
        self.provider = Provider.objects.create(id="p1", legal_name="P", display_name="P", adapter_key="x", modes=["bus"])
        self.service = Service.objects.create(id="s1", provider=self.provider, mode="bus", title="KTM-PKR", origin_place=ktm, dest_place=pkr)
        self.trip = Occurrence.objects.create(id="o1", service=self.service, mode="bus", departs_at=timezone.now() + timedelta(days=2), base_price_minor=100000, capacity=4)
        InventoryZone.objects.create(id="z1", occurrence=self.trip, code="STD", label="Standard", price_minor=100000, capacity=4, is_reserved_seating=True)
        self.user = User.objects.create(email="t@example.com", full_name="Asha Rai", password_hash="x")

    def post(self, url, body, user=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {issue_token(user)}"} if user else {}
        return self.client.post(url, json.dumps(body), content_type="application/json", **headers)

    def split_booking(self):
        body = {"offer": {"occurrenceId": "o1"}, "names": ["Asha", "Bina"], "phone": "+9779800000000", "email": "t@example.com",
                "payment": "khalti", "split": True, "total": {"amount": 210000}}
        res = self.post("/v1/bookings", body, self.user)
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()

    def pay(self, share):
        pidx = self.post(f"/v1/shares/{share['token']}/pay", {"method": "khalti"}).json()["gateway"]["pidx"]
        return self.post("/v1/payments/verify", {"provider": "khalti", "pidx": pidx})

    def test_tickets_appear_only_when_every_share_is_paid(self):
        booking = self.split_booking()
        first, second = booking["shares"]
        self.assertEqual(first["amount"]["amount"], 105000)  # own seat plus own fee
        self.assertEqual(self.pay(first).json()["share"]["status"], "pending_payment")
        row = Booking.objects.get(pk=booking["bookingId"])
        self.assertEqual(row.tickets.count(), 0)
        self.assertEqual(self.pay(second).json()["share"]["status"], "confirmed")
        self.assertEqual(row.tickets.count(), 2)

    def test_deadline_frees_seats_and_marks_the_money_refund_due(self):
        booking = self.split_booking()
        self.pay(booking["shares"][0])
        Booking.objects.update(created_at=timezone.now() - timedelta(hours=1))
        _release_stale_pending()
        self.assertEqual(Booking.objects.get().status, "pending_payment")  # an hour old, but the group has two
        Booking.objects.update(hold_until=timezone.now() - timedelta(minutes=1))
        _release_stale_pending()
        row = Booking.objects.get()
        self.assertEqual((row.status, bool(row.paid_at), Occurrence.objects.get().seats_sold), ("cancelled", True, 0))
        self.assertEqual(self.post(f"/v1/shares/{booking['shares'][1]['token']}/pay", {"method": "khalti"}).status_code, 409)

    def test_review_needs_a_scanned_ticket_and_only_once(self):
        booking = self.split_booking()
        for share in booking["shares"]:
            self.pay(share)
        body = {"reference": booking["reference"], "rating": 4, "comment": "Fine"}
        self.assertEqual(self.post("/v1/reviews", body, self.user).status_code, 409)
        Booking.objects.get().tickets.update(status="redeemed")
        self.assertEqual(self.post("/v1/reviews", body, self.user).status_code, 409)  # scanned, but not left yet
        Booking.objects.update(departs_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(self.post("/v1/reviews", body, self.user).status_code, 201)
        self.assertEqual(self.post("/v1/reviews", body, self.user).status_code, 409)
        data = self.client.get("/v1/services/s1/trust").json()
        self.assertEqual((data["reviews"]["average"], data["reviews"]["items"][0]["name"]), (4, "Asha"))

    def test_waitlist_is_mailed_once_when_seats_exist(self):
        Occurrence.objects.update(seats_sold=4)
        day = timezone.localtime(self.trip.departs_at).date().isoformat()
        body = {"email": "w@example.com", "mode": "bus", "from": "Kathmandu", "to": "Pokhara", "date": day, "seats": 2}
        self.assertEqual(self.post("/v1/waitlist", body).status_code, 201)
        alert_waitlist("o1")
        self.assertEqual(len(mail.outbox), 0)
        Occurrence.objects.update(seats_sold=2)
        alert_waitlist("o1")
        alert_waitlist("o1")
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(Waitlist.objects.get().notified_at)

    def test_departure_record_counts_only_recorded_trips(self):
        self.assertEqual(departure_record("s1")["recorded"], 0)
        Occurrence.objects.update(departed_at=self.trip.departs_at + timedelta(minutes=40))
        self.assertEqual((departure_record("s1")["onTime"], departure_record("s1")["averageDelayMin"]), (0, 40))

    def test_a_company_edits_only_its_own_trips(self):
        url = "/v1/company/trips/o1"
        with mock.patch("accounts.authz.operator_provider_ids", return_value=["someone-else"]):
            self.assertEqual(self.post(url, {"price": 120000}, self.user).status_code, 404)
        with mock.patch("accounts.authz.operator_provider_ids", return_value=["p1"]):
            self.assertEqual(self.post(url, {"price": 120000}, self.user).status_code, 200)
            self.assertEqual(InventoryZone.objects.get().price_minor, 120000)
            Occurrence.objects.update(seats_sold=1)
            smaller = {"zones": [{"code": "STD", "label": "Standard", "price": 120000, "capacity": 2, "reserved": True}]}
            self.assertEqual(self.post(url, smaller, self.user).status_code, 409)
            when = (timezone.now() + timedelta(days=3)).isoformat()
            made = self.post("/v1/company/trips", {"serviceId": "s1", "departsAt": when, "price": 90000, "capacity": 4}, self.user)
            self.assertEqual(made.status_code, 201, made.content)
            self.assertEqual(InventoryZone.objects.filter(occurrence_id=made.json()["id"]).count(), 1)

    def test_price_suggestion(self):
        self.assertEqual(suggest(100000, 10, 0.9)[0], 110000)
        self.assertEqual(suggest(100000, 10, 0.1)[0], 90000)
        self.assertEqual(suggest(100000, 2, 1.0)[0], 100000)
