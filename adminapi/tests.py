from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from accounts.views import issue_token
from bookings.models import Booking
from catalog.models import Occurrence, Provider, Service


class CompanyDashboardTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(email="air@example.com", full_name="Air", password_hash="x")
        for pid in ("mine", "other"):
            provider = Provider.objects.create(id=pid, legal_name=pid, display_name=pid, modes=["air"], adapter_key="x")
            service = Service.objects.create(id=f"s_{pid}", provider=provider, mode="air", title=pid)
            trip = Occurrence.objects.create(
                id=f"o_{pid}", service=service, mode="air", departs_at=timezone.now() + timezone.timedelta(days=1),
                base_price_minor=100, capacity=10,
            )
            Booking.objects.create(
                occurrence=trip, offer_id="f", mode="air", title=pid, provider_name=pid, contact_phone="+9779800000000",
                payment_method="card", subtotal_minor=100, fees_minor=5, total_minor=105,
            )

    def get(self, company_ids, url="/v1/company/dashboard"):
        with patch("accounts.authz.operator_provider_ids", return_value=company_ids):
            return self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {issue_token(self.user)}")

    def test_only_own_company(self):
        self.assertEqual(self.get(["mine"]).json()["stats"]["totalRevenue"]["amount"], 100)
        data = self.get(["mine"], "/v1/company/bookings").json()
        self.assertEqual(([b["title"] for b in data["bookings"]], data["total"]), (["mine"], 1))
        self.assertNotIn("tickets", data["bookings"][0])
        other = Booking.objects.get(title="other")
        self.assertEqual(self.get(["mine"], f"/v1/company/bookings/{other.id}").status_code, 404)
        self.assertEqual(self.get(["mine"], "/v1/company/bookings?q=other").json()["total"], 0)

    def test_no_company_is_refused(self):
        self.assertEqual(self.get([]).status_code, 403)

    def test_schedule_filters_stay_inside_the_company(self):
        day = timezone.localtime(Occurrence.objects.get(id="o_mine").departs_at, ZoneInfo("Asia/Kathmandu")).date()
        with patch("accounts.authz.operator_provider_ids", return_value=["mine"]):
            def get(query):
                return self.client.get(f"/v1/company/occurrences?{query}", HTTP_AUTHORIZATION=f"Bearer {issue_token(self.user)}")

            def ids(query):
                return [o["id"] for o in get(query).json()["occurrences"]]

            self.assertEqual(ids(f"from={day}"), ["o_mine"])
            self.assertEqual(ids(f"from={day}&provider=other"), [])
            self.assertEqual(ids(f"from={day}&q=other"), [])
            self.assertEqual(ids(f"from={day}&minPrice=2"), [])  # base price is 100 paisa
            self.assertEqual(ids(f"from={day}&maxPrice=1&seats=available&mode=air"), ["o_mine"])
            self.assertEqual(ids(f"from={day + timezone.timedelta(days=1)}"), [])
            self.assertEqual(get("from=nope").status_code, 400)
