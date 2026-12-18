from mining import osm, wikipedia_ne
from mining.importer import ScopedImport
from mining.models import Poi


class Command(ScopedImport):
    help = "Add the Nepali Wikipedia summary to sights that came from an English Wikipedia article."
    source = "wikipedia_ne"

    def scopes(self):
        return list(osm.CITIES)

    def fetch(self, scope):
        return list(wikipedia_ne.summaries(Poi.objects.filter(city=scope, kind="sight", description_ne="").exclude(website="").exclude(source="wikivoyage")).items())

    def save(self, rows):
        for pk, text in rows:
            Poi.objects.filter(pk=pk, description_ne="").update(description_ne=text)
        return 0
