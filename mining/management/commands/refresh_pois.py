import time
from datetime import timedelta

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from mining import foursquare
from mining.models import ImportRun

from .import_commons_photos import Command as CommonsPhotos
from .import_foursquare import Command as Foursquare
from .import_happycow import Command as HappyCow
from .import_pois import Command as Osm
from .import_wikipedia import Command as Wikipedia
from .import_wikipedia_ne import Command as WikipediaNe
from .import_wikivoyage import Command as Wikivoyage

IMPORTERS = [Osm(), Wikivoyage(), Wikipedia(), HappyCow(), Foursquare(), WikipediaNe(), CommonsPhotos()]  # photos last: they fill the sights the others created


def scopes_of(importer):
    return [] if importer.source == "foursquare" and not foursquare.key() else importer.scopes()  # no key, nothing to do


def stale_scopes(source, interval, now=None):
    """The scopes of `source` with no clean run in the last `interval` seconds (all of them on a first run)."""
    importer = next(i for i in IMPORTERS if i.source == source)
    cutoff = (now or timezone.now()) - timedelta(seconds=interval)
    fresh = set(ImportRun.objects.filter(source=source, finished_at__gte=cutoff).values_list("scope", flat=True))
    return [s for s in scopes_of(importer) if s not in fresh]


class Command(BaseCommand):
    help = "Run the place importers for scopes that are stale. With --interval N, check hourly and repeat for anything older than N seconds."

    def add_arguments(self, p):
        p.add_argument("--interval", type=int, default=0, help="seconds a run stays fresh (weekly = 604800); 0 = run everything once")

    def handle(self, *a, interval, **kw):
        call_command("migrate", verbosity=0)  # the table that tracks runs must exist; the backend container may still be starting
        while True:
            for importer in IMPORTERS:
                todo = stale_scopes(importer.source, interval) if interval else scopes_of(importer)
                if todo:  # a scope that failed left no ImportRun, so only it is retried on the next pass
                    call_command(importer, **{importer.scope_arg: ",".join(todo)})
            if not interval:
                return
            time.sleep(3600)
