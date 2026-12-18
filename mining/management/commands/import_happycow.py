from mining import happycow
from mining.importer import ScopedImport


class Command(ScopedImport):
    help = "Scrape HappyCow vegan/vegetarian restaurants (rating, review count, price band, photo) with Scrapling. Needs the scraper image's browser."
    source = "happycow"

    def scopes(self):
        return list(happycow.CITY_PATHS)

    def fetch(self, scope):
        return happycow.fetch(scope)
