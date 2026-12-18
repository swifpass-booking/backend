from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from catalog.models import Occurrence, Place, Provider, Service, VehiclePosition

from . import flights, weather
from .status import build_alerts, trip_status


class WeatherTests(TestCase):
    def test_thunderstorm_is_high_and_clear_sky_is_ok(self):
        storm = {"weatherCode": 95, "precipitationMm": 0, "windGustKmh": 10, "visibilityM": 9000}
        clear = {"weatherCode": 0, "precipitationMm": 0, "windGustKmh": 5, "visibilityM": 20000}
        self.assertEqual(weather.assess("bus", [("Pokhara", storm)])["level"], "high")
        self.assertEqual(weather.assess("bus", [("Pokhara", clear)])["level"], "ok")

    def test_fog_matters_more_to_flights_than_buses(self):
        fog = {"weatherCode": 0, "precipitationMm": 0, "windGustKmh": 5, "visibilityM": 800}
        self.assertEqual(weather.assess("air", [("Lukla", fog)])["level"], "high")
        self.assertEqual(weather.assess("bus", [("Lukla", fog)])["level"], "caution")

    def test_dead_feed_is_unknown_not_ok(self):
        self.assertEqual(weather.assess("bus", [("A", None), ("B", None)])["level"], "unknown")


class FlightTests(TestCase):
    def test_rows_without_position_are_dropped(self):
        row = ["abc123", "BUD101 ", "Nepal", 0, 0, 85.3, 27.7, 3000, False, 70, 90, 0, None, 3100]
        out = flights.normalise({"states": [row, ["x", None, "Nepal", 0, 0, None, None]]})
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["callsign"], out[0]["speedKmh"], out[0]["altitudeM"]), ("BUD101", 252, 3100))


class AlertTests(TestCase):
    def test_delay_and_weather_alerts(self):
        risk = {"level": "high", "reasons": ["Thunderstorm near Pokhara"]}
        kinds = [a["type"] for a in build_alerts(35, risk, "en_route", 1)]
        self.assertEqual(kinds, ["delay", "weather"])
        self.assertIn("३५ मिनेट", build_alerts(35, risk, "en_route", 1)[0]["messageNe"])
        self.assertEqual(build_alerts(5, {"level": "ok", "reasons": []}, "en_route", 1), [])
        self.assertEqual(build_alerts(40, risk, "arrived", 1), [])  # nothing to warn about once it arrived


class StatusTests(TestCase):
    def setUp(self):
        o = Place.objects.create(id="p1", name="Kathmandu", city="Kathmandu", latitude=27.7, longitude=85.3)
        d = Place.objects.create(id="p2", name="Janakpur", city="Janakpur", latitude=26.7, longitude=85.9)
        prov = Provider.objects.create(id="pr", display_name="Air")
        svc = Service.objects.create(id="s", provider=prov, mode="air", title="KTM-JKR", origin_place=o, dest_place=d)
        now = timezone.now()
        self.occ = Occurrence.objects.create(id="occ1", service=svc, mode="air", departs_at=now - timedelta(minutes=30), arrives_at=now + timedelta(minutes=30), base_price_minor=100000, capacity=10)

    @mock.patch("live.weather.fetch_point", return_value=None)
    def test_estimate_is_never_reported_late(self, _):
        st = trip_status(self.occ)
        self.assertEqual(st["positionSource"], "simulated")
        self.assertIsNone(st["delayMinutes"])
        self.assertEqual(st["weather"]["level"], "unknown")

    @mock.patch("live.weather.fetch_point", return_value={"weatherCode": 95, "precipitationMm": 9, "windGustKmh": 20, "visibilityM": 5000})
    def test_storm_raises_a_weather_alert_in_both_languages(self, _):
        st = trip_status(self.occ)
        self.assertEqual(st["weather"]["level"], "high")
        alert = next(a for a in st["alerts"] if a["type"] == "weather")
        self.assertEqual(alert["severity"], "warning")
        self.assertIn("Thunderstorm", alert["message"])
        self.assertIn("ढिलाइ", alert["messageNe"])

    @mock.patch("live.weather.fetch_point", return_value=None)
    def test_slow_gps_fix_reports_delay(self, _):
        # a real fix near the origin at 60 km/h: ETA is far past the scheduled arrival
        VehiclePosition.objects.create(occurrence=self.occ, latitude=27.6, longitude=85.3, speed_kmh=60, updated_at=timezone.now())
        st = trip_status(self.occ)
        self.assertEqual(st["positionSource"], "gps")
        self.assertGreater(st["delayMinutes"], 10)
        self.assertEqual(st["alerts"][0]["type"], "delay")


class AlertsEndpointTests(TestCase):
    def test_alerts_need_sign_in(self):
        self.assertEqual(self.client.get("/v1/live/alerts").status_code, 401)

    def test_status_404_for_unknown_trip(self):
        self.assertEqual(self.client.get("/v1/occurrences/nope/status").status_code, 404)
