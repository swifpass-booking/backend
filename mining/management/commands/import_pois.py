from mining import osm
from mining.importer import ScopedImport


class Command(ScopedImport):
    help = "Import restaurants and sights from OpenStreetMap into Poi (upsert; safe to re-run)."
    source, merge = "osm", False

    def scopes(self):
        return list(osm.CITIES)

    def fetch(self, scope):
        return osm.fetch(scope)
