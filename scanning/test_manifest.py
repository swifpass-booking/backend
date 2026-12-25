import hashlib
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from accounts.views import issue_token
from bookings.models import Booking, Passenger, Ticket
from catalog.models import Occurrence, Provider, Service


class ManifestTests(TestCase):
    def setUp(self):
        provider = Provider.objects.create(id="p1", legal_name="P", display_name="P", adapter_key="x")
        service = Service.objects.create(id="s1", provider=provider, mode="bus", title="KTM-PKR")
        trip = Occurrence.objects.create(id="o1", service=service, mode="bus", departs_at=timezone.now(), base_price_minor=1, capacity=2)
        booking = Booking.objects.create(
            occurrence=trip, offer_id="f", mode="bus", title="t", provider_name="P", contact_phone="+9779800000000",
            payment_method="card", subtotal_minor=1, fees_minor=0, total_minor=1,
        )
        self.ticket = Ticket.objects.create(booking=booking, passenger=Passenger.objects.create(booking=booking, full_name="A"), occurrence=trip)
        self.user = User.objects.create(email="g@example.com", full_name="G", password_hash="x")

    def get(self, allowed):
        with patch("accounts.authz.staff_provider_ids", return_value=["p1"]), patch("accounts.authz.can_scan", return_value=allowed):
            return self.client.get("/v1/scan/manifest?occurrenceId=o1", HTTP_AUTHORIZATION=f"Bearer {issue_token(self.user)}")

    def test_gives_hashes_not_codes(self):
        response = self.get(True)
        self.assertEqual(response.json()["tickets"][0]["hash"], hashlib.sha256(self.ticket.code.encode()).hexdigest())
        self.assertNotIn(self.ticket.code, response.content.decode())

    def test_refused_for_an_event_the_gate_does_not_run(self):
        self.assertEqual(self.get(False).status_code, 403)
