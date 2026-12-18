from django.core.management.base import BaseCommand

from catalog.models import Provider, Service
from catalog.nepali_names import PROVIDERS, TITLES


class Command(BaseCommand):
    help = "Fill in Devanagari names for known providers and event titles. Idempotent; names not listed stay English."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="Only list providers and events with no Devanagari name (exit 1 if any); changes nothing.")

    def handle(self, *args, **options):
        if options["check"]:
            missing = list(Provider.objects.filter(display_name_ne__isnull=True).values_list("display_name", flat=True))
            missing += list(Service.objects.filter(mode="event", title_ne__isnull=True).values_list("title", flat=True))
            for name in sorted(set(missing)):
                self.stdout.write(f"missing Nepali name: {name}")
            if missing:
                raise SystemExit(1)
            return self.stdout.write(self.style.SUCCESS("Every provider and event has a Nepali name."))
        n = sum(Provider.objects.filter(display_name=en).update(display_name_ne=ne) for en, ne in PROVIDERS.items())
        m = sum(Service.objects.filter(title=en).update(title_ne=ne) for en, ne in TITLES.items())
        self.stdout.write(self.style.SUCCESS(f"Nepali names set on {n} providers and {m} services."))
