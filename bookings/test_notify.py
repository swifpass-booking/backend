from django.core import mail
from django.test import TestCase
from django.utils import timezone

from catalog.models import Occurrence, Provider, Service

from .models import Booking, Passenger, Ticket
from .notify import notify


class NotifyTests(TestCase):
    def setUp(self):
        provider = Provider.objects.create(id="p1", legal_name="P", display_name="P", adapter_key="x")
        service = Service.objects.create(id="s1", provider=provider, mode="bus", title="KTM-PKR")
        trip = Occurrence.objects.create(id="o1", service=service, mode="bus", departs_at=timezone.now(), base_price_minor=1, capacity=2)
        self.booking = Booking.objects.create(
            occurrence=trip, offer_id="f", mode="bus", title="KTM-PKR", provider_name="P", contact_phone="+9779800000000",
            contact_email="t@example.com", payment_method="card", subtotal_minor=1, fees_minor=0, total_minor=1,
        )
        self.ticket = Ticket.objects.create(booking=self.booking, passenger=Passenger.objects.create(booking=self.booking, full_name="A"), occurrence=trip)

    def test_sends_reference_but_never_the_ticket_code(self):
        notify([self.booking], "cancelled")
        self.assertEqual(mail.outbox[0].to, ["t@example.com"])
        self.assertIn(self.booking.reference, mail.outbox[0].body)
        self.assertNotIn(self.ticket.code, mail.outbox[0].body)

    def test_no_address_sends_nothing(self):
        self.booking.contact_email = None
        notify([self.booking], "confirmed")
        self.assertEqual(mail.outbox, [])

    def test_late_trip_mails_once(self):
        from unittest import mock

        from catalog.views import _alert_if_late

        with mock.patch("live.status.delay_minutes", return_value=45):
            self.booking.status = "confirmed"
            self.booking.save()
            for _ in range(2):
                _alert_if_late(self.booking.occurrence, {})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("45 minutes", mail.outbox[0].body)
