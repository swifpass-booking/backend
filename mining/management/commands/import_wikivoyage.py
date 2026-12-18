from mining import wikivoyage
from mining.importer import ScopedImport


class Command(ScopedImport):
    help = "Import Wikivoyage listings (descriptions, hours, prices). A listing that matches an existing place by name is merged into it."
    source, scope_arg = "wikivoyage", "pages"

    def scopes(self):
        return list(wikivoyage.ROOTS)

    def fetch(self, scope):
        return wikivoyage.fetch(scope)
