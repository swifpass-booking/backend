from django.test import SimpleTestCase

from .google_flights import parse_row

ROW = ['8:15 AM', '8:15 AM\xa0on\xa0Tue, Dec 15', '–', '8:35 AM', '8:35 AM\xa0on\xa0Tue, Dec 15', 'Shree Airlines',
       '20 min', 'KTM', 'Tribhuvan International Airport', '–', 'PKR', 'Pokhara Airport', 'Nonstop', '56 kg CO2e',
       '+133% emissions', 'Price unavailable']


class ParseRowTests(SimpleTestCase):
    def test_unpriced_row(self):
        r = parse_row(ROW)
        self.assertEqual((r["depart_time"], r["arrive_time"], r["airline"], r["duration"], r["stops"], r["price"]),
                         ("8:15 AM", "8:35 AM", "Shree Airlines", "20 min", "Nonstop", None))

    def test_priced_row(self):
        self.assertEqual(parse_row(ROW[:-1] + ["NPR 4,500"])["price"], 4500)

    def test_junk_row(self):
        self.assertIsNone(parse_row(["Sponsored"]))

    def test_overnight_marker_is_not_price(self):
        self.assertIsNone(parse_row(ROW[:-1] + ["+1"])["price"])


from .airlines import parse_shree, parse_yeti  # noqa: E402

YETI = ('<table><tr class="flight-result-row"><td><div class="flight_duration"> 45 mins</div>'
        "<input data-value='{\"airline_rcd\":\"YT\",\"flight_number\":\"927\",\"planned_departure_time\":\"08:30:00\","
        "\"planned_arrival_time\":\"09:15:00\",\"destination_rcd\":\"BDP\",\"class_open_flag\":\"1\",\"total_adult_fare\":\"8500\"}'>"
        "<input data-value='{\"airline_rcd\":\"YT\",\"flight_number\":\"927\",\"planned_departure_time\":\"08:30:00\","
        "\"planned_arrival_time\":\"09:15:00\",\"class_open_flag\":\"1\",\"total_adult_fare\":\"12865\"}'>"
        "<input data-value='{\"class_open_flag\":\"0\",\"total_adult_fare\":\"100\"}'></td></tr></table>")

SHREE = ('<div class="flight-block"><div class="flight-area"><h5>657</h5><h5>NPR 5,300/-</h5><b>09:00 AM</b>'
         '<i>KATHMANDU</i><i>00 : 20m</i><b>09:20 AM</b><i>POKHARA</i></div></div>')


class AirlineParseTests(SimpleTestCase):
    def test_yeti_picks_cheapest_open_fare(self):
        (r,) = parse_yeti(YETI)
        self.assertEqual((r["flight_number"], r["depart_time"], r["arrive_time"], r["price"], r["duration"]),
                         ("YT-927", "8:30 AM", "9:15 AM", 8500, "45 mins"))

    def test_shree_row(self):
        (r,) = parse_shree(SHREE)
        self.assertEqual((r["flight_number"], r["depart_time"], r["arrive_time"], r["price"], r["duration"]),
                         ("N9-657", "9:00 AM", "9:20 AM", 5300, "20 min"))

    def test_empty_pages(self):
        self.assertEqual(parse_yeti("<html></html>") + parse_shree("<html></html>"), [])

    def test_yeti_wrong_destination_dropped(self):
        self.assertEqual(parse_yeti(YETI, "PKR"), [])


from .airlines import parse_sasto  # noqa: E402
from .travel import parse_buses, parse_events, parse_hotels  # noqa: E402

SASTO = ('<div class="list-group-item" data-filter-price="5240" data-filter-carrier="Buddha Air" data-filter-stops="0">'
         '<p class="time">08:15</p><p class="time">08:35</p><p class="flight-time"> 00 Hr 20 Min </p></div>')
HOTEL = ('<div data-testid="property-card"><div data-testid="title">Hotel Kausi</div>'
         '<span data-testid="price-and-discounted-price">NPR\xa08,778</span>'
         '<div data-testid="review-score">Scored 8.2 </div></div>')
BUS = ('<div class="row"><span class="trip-starttime"></span></div>'  # empty template card is skipped
       '<div class="row"><b class="trip-operator">Holiday Adventure</b><span class="trip-bustype">Tourist Bus</span>'
       '<span class="trip-starttime">06:50 AM</span><span class="trip-duration">Approx:8 Hours</span>'
       '<span class="trip-endtime">02:50 PM</span><span class="trip-fare">Rs.1400 - Rs.1600</span><b>28</b> Seats Available</div>')
EVENT = ('<script type="application/ld+json">[{"@type":"MusicEvent","name":"Bipul @ Kathmandu","startDate":"2026-12-24T17:00:00",'
         '"url":"https://www.bandsintown.com/e/1-x?came_from=2","location":{"name":"Kathmandu"}}]</script>'
         '<script type="application/ld+json">{"@type":"City","name":"K"}</script>')


class ServiceParseTests(SimpleTestCase):
    def test_sasto(self):
        (r,) = parse_sasto(SASTO)
        self.assertEqual((r["airline"], r["depart_time"], r["arrive_time"], r["duration"], r["stops"], r["price"]),
                         ("Buddha Air", "8:15 AM", "8:35 AM", "20 min", "Nonstop", 5240))

    def test_hotel(self):
        self.assertEqual(parse_hotels(HOTEL), [{"name": "Hotel Kausi", "price": 8778, "rating": 8.2}])

    def test_bus(self):
        (r,) = parse_buses(BUS)
        self.assertEqual((r["operator"], r["bus_type"], r["depart_time"], r["arrive_time"], r["price"], r["price_max"], r["seats_available"]),
                         ("Holiday Adventure", "Tourist Bus", "06:50 AM", "02:50 PM", 1400, 1600, 28))

    def test_event_skips_non_events(self):
        (r,) = parse_events(EVENT, "Kathmandu")
        self.assertEqual((r["name"], r["url"], r["venue"]), ("Bipul @ Kathmandu", "https://www.bandsintown.com/e/1-x", "Kathmandu"))

    def test_sasto_keeps_cheapest_duplicate(self):
        dup = SASTO.replace("5240", "6000")
        self.assertEqual([r["price"] for r in parse_sasto(dup + SASTO)], [5240])


from datetime import date, timedelta  # noqa: E402

from django.test import TestCase  # noqa: E402
from django.utils import timezone  # noqa: E402

from .models import ScrapedFlight  # noqa: E402


class MarketApiTests(TestCase):
    def _f(self, price, age_hours=0, dest="PKR"):
        row = ScrapedFlight.objects.create(origin="KTM", destination=dest, travel_date=date(2026, 12, 15), airline="Yeti Airlines",
                                           depart_time="8:30 AM", arrive_time="9:15 AM", price=price)
        ScrapedFlight.objects.filter(pk=row.pk).update(scraped_at=timezone.now() - timedelta(hours=age_hours))

    def test_returns_newest_pass_cheapest_first_and_filters(self):
        self._f(9000, age_hours=5)  # an old pass: history, not shown
        self._f(8500)
        self._f(6000)
        self._f(1, dest="DEL")
        r = self.client.get("/v1/market/flights?origin=ktm&destination=PKR&date=2026-12-15").json()
        self.assertEqual([i["priceRupees"] for i in r["items"]], [6000, 8500])
        self.assertFalse(r["bookable"])

    def test_city_names_work_like_airport_codes(self):
        from catalog.models import Place
        Place.objects.create(id="p_ktm", kind="airport", code="KTM", name="TIA", city="Kathmandu", country="NP", timezone="Asia/Kathmandu")
        Place.objects.create(id="p_pkr", kind="airport", code="PKR", name="Pokhara", city="Pokhara", country="NP", timezone="Asia/Kathmandu")
        self._f(6000)
        r = self.client.get("/v1/market/flights?origin=Kathmandu&destination=pokhara").json()
        self.assertEqual(r["count"], 1)
        self.assertEqual(self.client.get("/v1/market/flights?origin=Nowhere").json()["count"], 0)

    def test_bad_input(self):
        self.assertEqual(self.client.get("/v1/market/boats").status_code, 404)
        self.assertEqual(self.client.get("/v1/market/flights?date=tomorrow").status_code, 400)

    def test_empty_is_ok(self):
        r = self.client.get("/v1/market/events").json()
        self.assertEqual((r["count"], r["asOf"]), (0, None))


from .travel import parse_12go  # noqa: E402

GO = ('<div class="trip-card"><span>07:00</span><span>13:30</span><span>| Rainbow Adventure Travel</span><span>|</span><span>Bus</span>'
      '<span>|</span><span>2*1 VIP Luxury Sofa</span><span>4.4</span><span>NPR\xa01,500</span></div>'
      '<div class="trip-card"><span>Bus</span><span>06:14</span><span>14:14</span><span>Sleeper | Koili Vip Sofa With Sleeper</span><span>NPR\xa01,815</span></div>'
      '<div class="trip-card"><span>Flight</span><span>09:00</span><span>10:00</span><span>NPR\xa014,154</span></div>')


class TwelveGoTests(SimpleTestCase):
    def test_both_layouts_and_non_bus_skipped(self):
        a, b = parse_12go(GO)
        self.assertEqual((a["operator"], a["bus_type"], a["price"], a["depart_time"]), ("Rainbow Adventure Travel", "2*1 VIP Luxury Sofa", 1500, "07:00"))
        self.assertEqual((b["operator"], b["bus_type"], b["price"]), ("Koili Vip Sofa With Sleeper", "Sleeper", 1815))


from .management.commands.import_scraped_intl import hhmm, minutes  # noqa: E402


class ImportHelpersTests(SimpleTestCase):
    def test_minutes_and_clock(self):
        self.assertEqual((minutes("9 hr 45 min"), minutes("21 hr"), minutes("20 min"), minutes("")), (585, 1260, 20, 0))
        self.assertEqual((hhmm("9:45 PM"), hhmm("12:05 AM"), hhmm("12:30 PM")), ("21:45", "00:05", "12:30"))


from .osm import parse_element  # noqa: E402


class PoiParseTests(SimpleTestCase):
    def test_restaurant(self):
        el = {"type": "node", "id": 1, "lat": 28.2, "lon": 83.9,
              "tags": {"name": "Momo Hut", "amenity": "restaurant", "cuisine": "nepali;momo", "diet:vegetarian": "yes"}}
        p = parse_element(el, "Pokhara")
        self.assertEqual((p["kind"], p["source_id"], p["tags"]), ("restaurant", "node/1", ["restaurant", "nepali", "momo", "vegetarian"]))

    def test_sight_uses_way_centre(self):
        p = parse_element({"type": "way", "id": 2, "center": {"lat": 1, "lon": 2}, "tags": {"name": "Stupa", "historic": "monument"}}, "Kathmandu")
        self.assertEqual((p["kind"], p["latitude"]), ("sight", 1))

    def test_nameless_skipped(self):
        self.assertIsNone(parse_element({"type": "node", "id": 3, "lat": 1, "lon": 2, "tags": {"amenity": "cafe"}}, "Pokhara"))


class NotableTests(SimpleTestCase):
    def test_wikidata_marks_notable(self):
        el = {"type": "node", "id": 9, "lat": 1, "lon": 2, "tags": {"name": "Stupa", "tourism": "attraction", "wikidata": "Q1"}}
        self.assertTrue(parse_element(el, "Kathmandu")["notable"])
        el["tags"].pop("wikidata")
        self.assertFalse(parse_element(el, "Kathmandu")["notable"])


from .wikivoyage import clean, listings, parse_price, to_poi  # noqa: E402

WV = """{{eat
| name=Moon Cafe | alt= | url=http://x.np | email=
| lat=28.2 | long=83.9 | hours=7am-9pm | price=Rs 300-600 per [[meal|dish]]
| content=Good '''dal bhat''' on the lake. {{ref}}
}}
{{sleep | name=A Hotel | lat=1 | long=2}}
{{do | name=No Coords | content=x}}"""


class WikivoyageTests(SimpleTestCase):
    def test_listing_to_poi(self):
        items = listings(WV)
        self.assertEqual([i["type"] for i in items], ["eat", "do"])  # sleep is not imported
        p = to_poi(items[0], "Pokhara", "Pokhara")
        self.assertEqual((p["kind"], p["price_min"], p["price_max"], p["description"]), ("restaurant", 300, 600, "Good dal bhat on the lake."))
        self.assertIsNone(to_poi(items[1], "Pokhara", "Pokhara"))  # no coordinates

    def test_price_and_markup(self):
        self.assertEqual(parse_price("NPR 1,500"), (1500, None))
        self.assertEqual(parse_price("US$5"), (None, None))
        self.assertEqual(clean("[[a|b]] and [https://x.org site]"), "b and site")


from .wikipedia import to_poi as wp_to_poi  # noqa: E402


class WikipediaTests(SimpleTestCase):
    def test_keeps_visitable_places_only(self):
        page = {"pageid": 5, "title": "Phewa Lake", "extract": "Phewa Lake is a freshwater lake.", "thumbnail": {"source": "http://i/x.jpg"}}
        p = wp_to_poi(page, "Pokhara", {"lat": 1, "lon": 2})
        self.assertEqual((p["kind"], p["image_url"], p["notable"]), ("sight", "http://i/x.jpg", True))
        self.assertIsNone(wp_to_poi({"pageid": 8, "title": "X massacre", "extract": "The X massacre was a shooting at the Kali temple."}, "Nagarkot", {"lat": 1, "lon": 2}))
        self.assertIsNone(wp_to_poi({"pageid": 7, "title": "Batulechaur", "extract": "Batulechaur is Ward 16 of Pokhara. Home to Mahendra Cave."}, "Pokhara", {"lat": 1, "lon": 2}))
        self.assertIsNone(wp_to_poi({"pageid": 6, "title": "Kahun", "extract": "Kahun is a village."}, "Pokhara", {"lat": 1, "lon": 2}))


from django.test import TestCase  # noqa: E402

from .management.commands.refresh_pois import stale_scopes  # noqa: E402
from .models import ImportRun, Poi  # noqa: E402
from . import poi_merge  # noqa: E402
from .http import get_json  # noqa: E402
from .happycow import parse_cards  # noqa: E402


class RefreshScheduleTests(TestCase):
    def test_only_scopes_without_a_recent_clean_run_are_stale(self):
        self.assertIn("Pokhara", stale_scopes("osm", 604800))
        poi_merge.done("osm", "Pokhara")
        self.assertNotIn("Pokhara", stale_scopes("osm", 604800))
        self.assertIn("Kathmandu", stale_scopes("osm", 604800))  # a city that never finished is retried alone
        ImportRun.objects.filter(scope="Pokhara").update(finished_at=timezone.now() - timedelta(days=8))
        self.assertIn("Pokhara", stale_scopes("osm", 604800))


class MergeTests(TestCase):
    def test_rating_fills_blank_but_curated_wins_and_rupees_beat_dollar_band(self):
        Poi.objects.create(city="Pokhara", kind="restaurant", name="Angan", latitude=1, longitude=2, source="osm", source_id="n1", tags=["cafe"])
        hc = {"city": "Pokhara", "kind": "restaurant", "name": "Angan", "tags": ["vegetarian"], "rating": 4.5, "review_count": 9, "rating_source": "happycow",
              "price_text": "$$", "price_source": "happycow", "source": "happycow", "source_id": "5"}
        self.assertEqual(poi_merge.store([hc]), 1)
        p = Poi.objects.get(source="osm")
        self.assertEqual((p.rating, p.review_count, p.price_text, p.tags), (4.5, 9, "$$", ["cafe", "vegetarian"]))
        poi_merge.store([{**hc, "name": "Angan", "source": "wikivoyage", "source_id": "w", "rating": None, "price_min": 300, "price_text": "Rs 300", "price_source": "wikivoyage"}])
        p.refresh_from_db()
        self.assertEqual((p.price_min, p.price_source), (300, "wikivoyage"))
        Poi.objects.filter(pk=p.pk).update(price_source="curated", rating=2.0)
        poi_merge.store([{**hc, "rating": 5.0}])
        p.refresh_from_db()
        self.assertEqual(p.rating, 2.0)


CARD = ('<div class="venue-list-item" data-id="417555" data-type="vegan"><a class="venue-item-link" href="/reviews/lumuma-pokhara-417555">'
        '<img class="card-listing-image" src="https://images.happycow.net/a.jpeg" alt="Image of Lumuma"></a>'
        '<span>Lumuma 4.0 (36) Vegan Restaurant</span><div class="card-listing-price"><svg class="price-range-item text-yellow-500"></svg>'
        '<svg class="price-range-item text-yellow-500"></svg><svg class="price-range-item text-gray-500"></svg></div>'
        '<a href="https://www.google.com/maps?q=28.21968,83.957817">map</a></div><div class="venue-list-item"><span>no name</span></div>')


class HappyCowParseTests(SimpleTestCase):
    def test_card(self):
        rows = parse_cards(CARD, "Pokhara")
        self.assertEqual(len(rows), 1)  # the nameless card is skipped
        r = rows[0]
        self.assertEqual((r["name"], r["rating"], r["review_count"], r["price_text"], r["latitude"], r["tags"]), ("Lumuma", 4.0, 36, "$$", 28.21968, ["vegan"]))


class HttpRetryTests(SimpleTestCase):
    def test_retries_then_gives_up(self):
        import io, urllib.error
        from unittest import mock
        err = urllib.error.HTTPError("u", 502, "bad", {}, io.BytesIO())
        waits = []
        with mock.patch("urllib.request.urlopen", side_effect=err) as m, self.assertRaises(urllib.error.HTTPError):
            get_json("http://x", tries=3, sleep=waits.append)
        self.assertEqual((m.call_count, waits), (3, [5, 10]))
        nf = urllib.error.HTTPError("u", 404, "no", {}, io.BytesIO())
        with mock.patch("urllib.request.urlopen", side_effect=nf) as m, self.assertRaises(urllib.error.HTTPError):
            get_json("http://x", sleep=waits.append)
        self.assertEqual(m.call_count, 1)  # 404 is not retried


from .foursquare import _next, to_poi as fsq_to_poi  # noqa: E402


class FoursquareTests(SimpleTestCase):
    def test_result_to_poi(self):
        item = {"fsq_place_id": "abc", "name": "Phewa Bakery", "latitude": 28.2, "longitude": 83.9, "rating": 8.6, "price": 2,
                "categories": [{"name": "Bakery"}], "hours": {"display": "Mon-Sun 7:00-20:00"}, "website": "https://x.np",
                "photos": [{"prefix": "https://fsq/img/", "suffix": "/a.jpg"}], "stats": {"total_ratings": 41}}
        p = fsq_to_poi(item, "Pokhara", "restaurant")
        self.assertEqual((p["rating"], p["review_count"], p["price_text"], p["tags"], p["image_url"]),
                         (4.3, 41, "$$", ["bakery"], "https://fsq/img/400x300/a.jpg"))
        bare = fsq_to_poi({"fsq_place_id": "z", "name": "Plain", "latitude": 1, "longitude": 2}, "Pokhara", "restaurant")
        self.assertEqual((bare["rating"], bare["price_text"], bare["rating_source"]), (None, "", ""))
        self.assertIsNone(fsq_to_poi({"fsq_place_id": "n", "latitude": 1, "longitude": 2}, "Pokhara", "sight"))
        office = {"fsq_place_id": "o", "name": "Flats", "latitude": 1, "longitude": 2, "categories": [{"name": "Apartment or Condo"}]}
        self.assertIsNone(fsq_to_poi(office, "Pokhara", "sight"))  # landmark categories hold apartments too
        self.assertIsNotNone(fsq_to_poi({**office, "categories": [{"name": "Buddhist Temple"}]}, "Pokhara", "sight"))
        self.assertIsNone(fsq_to_poi({**office, "categories": [{"name": "Parking"}]}, "Pokhara", "sight"))

    def test_next_page_link(self):
        self.assertEqual(_next('<https://x/next?c=1>; rel="next"'), "https://x/next?c=1")
        self.assertIsNone(_next(None))


from io import StringIO  # noqa: E402

from django.core.management import call_command  # noqa: E402


class ScopedImportTests(TestCase):
    def test_failed_scope_is_skipped_and_leaves_no_run(self):
        from unittest import mock
        row = {"city": "Pokhara", "kind": "sight", "name": "Lake", "latitude": 1, "longitude": 2, "tags": [], "source": "wikipedia", "source_id": "1"}
        out, err = StringIO(), StringIO()
        with mock.patch("mining.wikipedia.fetch", side_effect=lambda c: [row] if c == "Pokhara" else (_ for _ in ()).throw(RuntimeError("429"))):
            call_command("import_wikipedia", cities="Pokhara,Kathmandu,Nowhere", stdout=out, stderr=err)
        self.assertEqual(Poi.objects.filter(source="wikipedia").count(), 1)
        self.assertEqual(list(ImportRun.objects.values_list("scope", flat=True)), ["Pokhara"])
        self.assertIn("Kathmandu: 429", err.getvalue())
        self.assertIn("Nowhere: unknown", err.getvalue())


class CommonsPhotoTests(TestCase):
    def test_pick_needs_a_name_match_and_a_jpeg(self):
        from mining import commons
        file = lambda title, mime="image/jpeg": {"title": title, "imageinfo": [{"mime": mime, "thumburl": "https://upload.wikimedia.org/x.jpg"}]}  # noqa: E731
        url, credit = commons.pick("Boudhanath Stupa", [file("File:Street in Kathmandu.jpg"), {**file("File:Boudhanath stupa 2019.jpg"), "imageinfo": [{"mime": "image/jpeg", "thumburl": "https://u/x.jpg", "extmetadata": {"Artist": {"value": "<a href='x'>A &amp; B</a>"}, "LicenseShortName": {"value": "CC BY-SA 4.0"}}}]}])
        self.assertEqual((url, credit), ("https://u/x.jpg", "A & B · CC BY-SA 4.0"))
        self.assertEqual(commons.pick("Boudhanath Stupa", [file("File:Street in Kathmandu.jpg")]), ("", ""))
        self.assertEqual(commons.pick("Boudhanath Stupa", [file("File:Boudhanath.svg", "image/svg+xml")]), ("", ""))


class SyncDomesticFlightsTests(TestCase):
    def test_times_and_fares_follow_the_scrape(self):
        from datetime import datetime

        from django.core.management import call_command

        from catalog.management.commands.seed_real_data import KTM_TZ
        from catalog.models import Occurrence, Place, Provider, Service

        day = timezone.now().astimezone(KTM_TZ).date() + timedelta(days=2)
        ktm, jkr = (Place.objects.create(id=f"plc_{c}", kind="airport", code=c.upper(), name=c, city=c, country="NP",
                                         timezone="Asia/Kathmandu") for c in ("ktm", "jkr"))
        buddha = Provider.objects.create(id="prv_buddha", legal_name="Buddha Air", display_name="Buddha Air", adapter_key="x")
        svc = Service.objects.create(id="s1", provider=buddha, mode="air", title="t", origin_place=ktm, dest_place=jkr)
        for oid, hour in (("kept", 12), ("gone", 8)):
            occ = Occurrence.objects.create(id=oid, service=svc, mode="air", base_price_minor=790000, capacity=68,
                                            departs_at=datetime(day.year, day.month, day.day, hour, tzinfo=KTM_TZ))
            occ.zones.create(id="z" + oid, code="ECON", label="Economy", price_minor=790000, capacity=68)
        for airline, depart, source, price in (("Buddha Air", "12:00 PM", "sasto", 6110), ("Yeti Airlines", "9:00 AM", "sasto", 6110),
                                               ("Yeti Airlines", "9:00 AM", "yeti", 6200)):
            ScrapedFlight.objects.create(origin="KTM", destination="JKR", travel_date=day, airline=airline, depart_time=depart,
                                         arrive_time="12:25 PM" if depart == "12:00 PM" else "9:25 AM", stops="Nonstop",
                                         price=price, source=source)
        for _ in range(2):  # a second run changes nothing
            call_command("sync_domestic_flights", verbosity=0, stdout=__import__("io").StringIO())
        listed = Occurrence.objects.filter(status="scheduled").order_by("departs_at")
        self.assertEqual([(o.departs_at.astimezone(KTM_TZ).hour, o.base_price_minor) for o in listed], [(9, 620000), (12, 611000)])
        self.assertEqual(Occurrence.objects.get(id="gone").status, "unlisted")
        self.assertEqual(Occurrence.objects.get(id="kept").zones.get().price_minor, 611000)


class SyncIntlAndBusTests(TestCase):
    def setUp(self):
        from catalog.management.commands.seed_real_data import KTM_TZ

        self.day = timezone.now().astimezone(KTM_TZ).date() + timedelta(days=2)

    def test_international_fare_and_arrival_from_duration(self):
        import io

        from django.core.management import call_command

        from catalog.models import Occurrence, Place

        for code, country, tz in (("KTM", "NP", "Asia/Kathmandu"), ("DXB", "AE", "Asia/Dubai")):
            Place.objects.create(id=code, kind="airport", code=code, name=code, city=code, country=country, timezone=tz)
        ScrapedFlight.objects.create(origin="KTM", destination="DXB", travel_date=self.day, airline="flydubai", depart_time="9:00 PM",
                                     arrive_time="11:45 PM", duration="4 hr 30 min", stops="Nonstop", price=36000, source="sasto")
        call_command("sync_domestic_flights", intl=True, stdout=io.StringIO())
        occ = Occurrence.objects.get()
        self.assertEqual((occ.base_price_minor, occ.capacity, occ.arrives_at - occ.departs_at), (3600000, 180, timedelta(hours=4, minutes=30)))

    def test_buses_follow_the_scrape(self):
        import io
        from datetime import datetime

        from django.core.management import call_command

        from catalog.management.commands.seed_real_data import KTM_TZ
        from catalog.models import Occurrence, Place, Provider, Service

        from .models import ScrapedBus

        a, b = (Place.objects.create(id=c, kind="bus_park", name=c, city=c, country="NP", timezone="Asia/Kathmandu")
                for c in ("Kathmandu", "Pokhara"))
        old = Provider.objects.create(id="prv_old", legal_name="Old", display_name="Old", adapter_key="x")
        svc = Service.objects.create(id="s1", provider=old, mode="bus", title="t", origin_place=a, dest_place=b)
        Occurrence.objects.create(id="seeded", service=svc, mode="bus", base_price_minor=1, capacity=30,
                                  departs_at=datetime(self.day.year, self.day.month, self.day.day, 7, tzinfo=KTM_TZ))
        ScrapedBus.objects.create(origin="Kathmandu", destination="Pokhara", travel_date=self.day, operator="Dhaulagiri EV",
                                  bus_type="Hiace", depart_time="06:15 AM", duration="7 hr", price=940, seats_available=15)
        for _ in range(2):  # a second run changes nothing
            call_command("sync_buses", stdout=io.StringIO())
        occ = Occurrence.objects.get(status="scheduled")
        self.assertEqual((occ.base_price_minor, occ.capacity, occ.zones.get().price_minor), (94000, 15, 94000))
        self.assertEqual(occ.arrives_at - occ.departs_at, timedelta(hours=7))
        self.assertEqual(Occurrence.objects.get(id="seeded").status, "unlisted")
