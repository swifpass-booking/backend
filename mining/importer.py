from django.core.management.base import BaseCommand

from . import poi_merge


class ScopedImport(BaseCommand):
    """One place importer: for each scope (a city or wiki page) fetch rows, store them, and record the clean finish.
    A scope that fails is reported and skipped, so one bad city never stops the rest; it leaves no ImportRun, so the refresher retries it."""

    source = ""  # the Poi.source this importer writes
    scope_arg = "cities"  # option name: --cities or --pages
    merge = True  # False for the base layer (OSM), which other sources merge into, never the reverse

    def scopes(self):
        raise NotImplementedError

    def fetch(self, scope):
        raise NotImplementedError

    def add_arguments(self, parser):
        parser.add_argument(f"--{self.scope_arg}", default=",".join(self.scopes()))

    def save(self, rows):
        return poi_merge.store(rows, merge=self.merge)

    def handle(self, *args, **options):
        for scope in (s.strip() for s in options[self.scope_arg].split(",")):
            if scope not in self.scopes():
                self.stderr.write(f"{scope}: unknown, use one of {', '.join(self.scopes())}")
                continue
            try:
                rows = self.fetch(scope)
            except Exception as e:
                self.stderr.write(f"{scope}: {e}")
                continue
            merged = self.save(rows)
            self.stdout.write(f"{scope}: {len(rows)} places" + (f", {merged} merged into existing rows" if merged else ""))
            poi_merge.done(self.source, scope)
