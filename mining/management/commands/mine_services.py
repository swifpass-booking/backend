import time
from datetime import date, timedelta

from django.core.management.base import BaseCommand

from mining.models import ScrapedBus, ScrapedEvent, ScrapedStay
from mining.travel import scrape_12go_buses, scrape_buses, scrape_events, scrape_hotels


class Command(BaseCommand):
    help = "Scrape hotels, buses and events. Use --interval N to repeat every N seconds."

    def add_arguments(self, p):
        p.add_argument("--kinds", default="hotels,buses,events", help="comma list: hotels, buses, events")
        p.add_argument("--hotel-cities", default="Kathmandu,Pokhara,Chitwan,Lumbini,Nagarkot,Bhaktapur,Lalitpur,Biratnagar,Nepalgunj,Dhulikhel")
        p.add_argument("--bus-routes", default=("Kathmandu-Pokhara,Pokhara-Kathmandu,Kathmandu-Chitwan,Kathmandu-Butwal,Kathmandu-Biratnagar,Kathmandu-Birgunj,"
                                         "Kathmandu-Janakpur,Kathmandu-Nepalgunj,Kathmandu-Dhangadhi,Kathmandu-Itahari,Pokhara-Butwal,Pokhara-Chitwan"))
        p.add_argument("--event-cities", default="kathmandu-nepal,pokhara-nepal,lalitpur-nepal,bhaktapur-nepal,biratnagar-nepal,chitwan-nepal")
        p.add_argument("--bus-sources", default="bussewa", help="comma list: bussewa, 12go (12go shows a bot check to some networks, e.g. inside Docker, and then returns nothing)")
        p.add_argument("--days", type=int, default=7, help="days ahead, starting tomorrow")
        p.add_argument("--interval", type=int, default=0, help="seconds between passes; 0 = run once")
        p.add_argument("--pause", type=int, default=5, help="seconds between requests (be polite)")

    def _try(self, label, fn):
        try:
            return fn()
        except Exception as e:  # one bad page must not stop the loop
            self.stderr.write(f"{label}: {e}")
            return []

    def handle(self, *a, kinds, hotel_cities, bus_routes, event_cities, bus_sources, days, interval, pause, **kw):
        kinds = [k.strip() for k in kinds.split(",")]
        while True:
            for n in range(1, days + 1):
                day = date.today() + timedelta(days=n)
                if "hotels" in kinds:
                    for city in hotel_cities.split(","):
                        rows = self._try(f"hotels {city} {day}", lambda: scrape_hotels(city, day))
                        ScrapedStay.objects.bulk_create([ScrapedStay(city=city, checkin=day, **r) for r in rows])
                        self.stdout.write(f"hotels {city} {day}: {len(rows)}")
                        time.sleep(pause)
                if "buses" in kinds:
                    for route in bus_routes.split(","):
                        o, d = route.split("-")
                        for name, fn in (("bussewa", scrape_buses), ("12go", scrape_12go_buses)):
                            if name not in bus_sources.split(","):
                                continue
                            rows = self._try(f"{name} {route} {day}", lambda: fn(o, d, day))
                            ScrapedBus.objects.bulk_create([ScrapedBus(origin=o, destination=d, travel_date=day, **{"source": name, **r}) for r in rows])
                            self.stdout.write(f"{name} {route} {day}: {len(rows)}")
                            time.sleep(pause)
            if "events" in kinds:
                for slug in event_cities.split(","):
                    rows = self._try(f"events {slug}", lambda: scrape_events(slug))
                    for r in rows:
                        url = r.pop("url")
                        ScrapedEvent.objects.update_or_create(url=url, defaults=r)
                    self.stdout.write(f"events {slug}: {len(rows)}")
                    time.sleep(pause)
            if not interval:
                return
            time.sleep(interval)
