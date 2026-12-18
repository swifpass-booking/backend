from mining import osm, wikipedia
from mining.importer import ScopedImport


class Command(ScopedImport):
    help = "Import sights (summary, photo) from Wikipedia near each city. Merged into OSM/Wikivoyage rows with the same name."
    source = "wikipedia"

    def scopes(self):
        return list(osm.CITIES)

    def fetch(self, scope):
        return wikipedia.fetch(scope)
