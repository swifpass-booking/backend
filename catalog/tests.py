import json

from django.test import TestCase
from django.utils import timezone

from catalog.models import Occurrence, Provider, Service


class SearchHidesDepartedTests(TestCase):
    def setUp(self):
        provider = Provider.objects.create(id="p1", legal_name="P", display_name="P", adapter_key="x")
        service = Service.objects.create(id="s1", provider=provider, mode="event", title="Walk")
        now = timezone.now()
        for oid, delta in (("occ_gone", -1), ("occ_soon", 1)):  # one started an hour ago, one starts in an hour
            Occurrence.objects.create(
                id=oid, service=service, mode="event", departs_at=now + timezone.timedelta(hours=delta), base_price_minor=1000, capacity=5,
            )

    def _ids(self, leg):
        res = self.client.post("/v1/search", data=json.dumps({"legs": [leg]}), content_type="application/json")
        return {o["occurrenceId"] for o in res.json()["offers"]}

    def test_started_events_hidden_with_and_without_date(self):
        today = timezone.localdate(timezone.now() + timezone.timedelta(hours=1)).isoformat()
        for leg in ({}, {"date": today}):
            self.assertNotIn("occ_gone", self._ids(leg))
        self.assertIn("occ_soon", self._ids({}))


class NepaliNamesCoverageTests(TestCase):
    def test_every_seeded_provider_and_event_has_a_devanagari_name(self):
        """A new seed entry with no Nepali name would be read out in English inside a Nepali reply: fail here, not in a demo."""
        from django.core.management import call_command

        call_command("seed_real_data", verbosity=0)
        call_command("seed_stays", verbosity=0)
        call_command("seed_nepali_names", verbosity=0)
        missing = list(Provider.objects.filter(display_name_ne__isnull=True).values_list("display_name", flat=True))
        missing += list(Service.objects.filter(mode="event", title_ne__isnull=True).values_list("title", flat=True))
        self.assertEqual(missing, [], "Add these to catalog/nepali_names.py")


    def test_nepali_names_are_devanagari_only(self):
        """A stray Latin letter in a Nepali name means a typo or an untranslated word."""
        import re

        from catalog.nepali_names import PROVIDERS, TITLES

        bad = [v for v in [*PROVIDERS.values(), *TITLES.values()] if re.search(r"[A-Za-z]", v)]
        self.assertEqual(bad, [])


class BusSewaFareTests(TestCase):
    def test_real_fare_by_class_and_fallback(self):
        from catalog.management.commands.seed_real_data import real_bus_fare
        self.assertEqual(real_bus_fare(1000, "deluxe", "Kathmandu", "Pokhara"), 1150)
        self.assertEqual(real_bus_fare(1000, "luxury", "Pokhara", "Kathmandu"), 1600)  # either direction
        self.assertEqual(real_bus_fare(2200, "deluxe", "Kathmandu", "Kakarbhitta"), 2200)  # not scraped: keep the estimate


class InternationalPlacesTests(TestCase):
    def test_international_scope_lists_only_cross_border_flight_cities(self):
        from datetime import timedelta
        from catalog.models import Place
        mk = lambda i, city, cc: Place.objects.create(id=i, kind="airport", code=i[-3:].upper(), name=city, city=city, country=cc, timezone="UTC")  # noqa: E731
        ktm, pkr, dxb = mk("plc_ktm", "Kathmandu", "NP"), mk("plc_pkr", "Pokhara", "NP"), mk("plc_dxb", "Dubai", "AE")
        p = Provider.objects.create(id="prv_t", legal_name="T", display_name="T", modes=["air"], adapter_key="x")
        for sid, a, b in (("s1", ktm, pkr), ("s2", ktm, dxb)):
            s = Service.objects.create(id=sid, provider=p, mode="air", title=sid, origin_place=a, dest_place=b)
            Occurrence.objects.create(id="o" + sid, service=s, mode="air", departs_at=timezone.now() + timedelta(days=2), status="scheduled",
                                      base_price_minor=1, capacity=1)
        self.assertEqual(self.client.get("/v1/places?mode=air").json()["cities"], ["Kathmandu", "Pokhara"])  # the plain Flights pill is domestic only
        self.assertEqual(self.client.get("/v1/places?mode=air&scope=international").json()["cities"], ["Dubai", "Kathmandu"])
