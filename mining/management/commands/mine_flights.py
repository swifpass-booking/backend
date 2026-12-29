import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from django.core.management.base import BaseCommand
from django.db import connection
from django.utils import timezone

from mining.airlines import AIRLINES
from mining.google_flights import scrape
from mining.models import ScrapedFlight

NEPAL = {"KTM", "PKR", "BWA", "BIR", "BDP", "JKR", "KEP", "SIF", "DHI", "SKH", "LCL", "BHR", "MTN"}


class Command(BaseCommand):
    help = "Scrape live flight rows into ScrapedFlight. Use --interval N to repeat every N seconds."

    def add_arguments(self, p):
        p.add_argument("--routes", default=("KTM-PKR,KTM-BWA,KTM-BIR,KTM-BDP,KTM-JKR,KTM-KEP,KTM-DHI,KTM-BHR,PKR-KTM,BWA-KTM,BIR-KTM,PKR-BWA,"
                                      "BDP-KTM,JKR-KTM,KEP-KTM,DHI-KTM,BHR-KTM,"
                                      "KTM-DEL,KTM-DXB,KTM-DOH,KTM-BKK,KTM-KUL,KTM-SIN"), help="comma list ORIGIN-DEST")
        p.add_argument("--days", type=int, default=7, help="scrape this many days ahead, starting tomorrow")
        p.add_argument("--start", type=int, default=1, help="first day to scrape, in days from today (fares for tomorrow are last-minute prices)")
        p.add_argument("--currency", default="NPR")
        p.add_argument("--interval", type=int, default=0, help="seconds between passes; 0 = run once")
        p.add_argument("--sources", default="google,sasto,yeti,shree", help="comma list: google, sasto, yeti, shree")
        p.add_argument("--skip-fresh", type=int, default=0, help="skip a route, day and source scraped within this many hours (to resume a run)")
        p.add_argument("--pause", type=int, default=5, help="seconds between requests (be polite)")

    def handle(self, *a, routes, days, start, currency, interval, pause, sources, skip_fresh=0, **kw):
        want = [x.strip() for x in sources.split(",")]
        pairs = [r.strip().upper().split("-") for r in routes.split(",") if r.strip()]
        def run(src):  # one thread per source: a slow site does not hold up the others
            try:
                for o, d in pairs:
                    if src in ("yeti", "shree") and not (o in NEPAL and d in NEPAL):
                        continue  # those two airlines sell domestic only
                    for n in range(start, start + days):
                        day = date.today() + timedelta(days=n)
                        if skip_fresh and ScrapedFlight.objects.filter(
                                origin=o, destination=d, travel_date=day, source="google_flights" if src == "google" else src,
                                scraped_at__gte=timezone.now() - timedelta(hours=skip_fresh)).exists():
                            continue
                        try:
                            rows = scrape(o, d, day, currency) if src == "google" else AIRLINES[src](o, d, day)
                        except Exception as e:  # one bad page must not stop the loop
                            self.stderr.write(f"{src} {o}-{d} {day}: {e}")
                            continue
                        rows = [{"source": "google_flights", **r} for r in rows] if src == "google" else rows
                        ScrapedFlight.objects.bulk_create(
                            [ScrapedFlight(origin=o, destination=d, travel_date=day,
                                           currency="NPR" if src != "google" else currency, **r) for r in rows])
                        self.stdout.write(f"{src} {o}-{d} {day}: {len(rows)} flights")
                        time.sleep(pause)
            finally:
                connection.close()  # each thread opens its own

        while True:
            with ThreadPoolExecutor(max_workers=len(want)) as pool:
                list(pool.map(run, want))  # list() re-raises a thread's error
            if not interval:
                return
            time.sleep(interval)
