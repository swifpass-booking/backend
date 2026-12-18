from django.core.management.base import CommandError

from mining import foursquare, osm
from mining.importer import ScopedImport


class Command(ScopedImport):
    help = "Import restaurants and sights from Foursquare (ratings, price, photos need API credits). Needs FOURSQUARE_API_KEY."
    source = "foursquare"

    def scopes(self):
        return list(osm.CITIES)

    def fetch(self, scope):
        return foursquare.fetch(scope)

    def handle(self, *args, **options):
        if not foursquare.key():
            raise CommandError("Set FOURSQUARE_API_KEY (a Service API Key from foursquare.com/developers).")
        super().handle(*args, **options)
