import csv as csvlib

from django.core.management.base import BaseCommand

from mining.models import Poi


class Command(BaseCommand):
    help = "Set hand-entered prices/ratings from a CSV with columns: city,name,price_min,price_max,rating (blank = leave empty)."

    def add_arguments(self, p):
        p.add_argument("csv")

    def handle(self, *a, csv, **kw):  # noqa: the arg is the file path
        n = 0
        with open(csv, newline="", encoding="utf-8") as f:
            for row in csvlib.DictReader(f):
                hit = Poi.objects.filter(city__iexact=row["city"].strip(), name__iexact=row["name"].strip())
                if not hit:
                    self.stderr.write(f"no match: {row['city']} / {row['name']}")
                    continue
                n += hit.update(price_min=int(row["price_min"]) if row.get("price_min") else None,
                                price_max=int(row["price_max"]) if row.get("price_max") else None,
                                rating=float(row["rating"]) if row.get("rating") else None, price_source="curated")
        self.stdout.write(f"updated {n}")
