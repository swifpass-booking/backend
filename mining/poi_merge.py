import re

from django.utils import timezone

from .models import ImportRun, Poi

CURATED_FIELDS = ("price_min", "price_max", "price_text", "price_source", "rating", "review_count", "rating_source")


def _key(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def done(source, scope):
    """Record a clean finish, so the refresher leaves this scope alone until it is a week old again."""
    ImportRun.objects.update_or_create(source=source, scope=scope, defaults={"finished_at": timezone.now()})


def store(rows, merge=True):
    """Save scraped rows. A row naming a place already stored by another source is merged into it (fill blanks, keep its
    coordinates), unless merge=False (the base layer). Hand-entered prices and ratings are never overwritten. Returns how many merged."""
    merged = 0
    for r in rows:
        twin = merge and next((p for p in Poi.objects.filter(city=r["city"], kind=r["kind"]).exclude(source=r["source"]) if _key(p.name) == _key(r["name"])), None)
        if not twin:
            row = dict(r)
            old = Poi.objects.filter(source=row["source"], source_id=row["source_id"]).first()
            if old and old.price_source == "curated":
                for f in CURATED_FIELDS:
                    row.pop(f, None)
            Poi.objects.update_or_create(source=row.pop("source"), source_id=row.pop("source_id"), defaults=row)
            continue
        for f in ("description", "opening_hours", "website", "image_url"):
            if r.get(f) and not getattr(twin, f):
                setattr(twin, f, r[f])
        twin.tags = list(dict.fromkeys([*twin.tags, *r.get("tags", [])]))
        twin.notable = twin.notable or r.get("notable", False)
        if twin.price_source != "curated":
            has_price = twin.price_min is not None or bool(twin.price_text)
            if (r.get("price_min") is not None or r.get("price_text")) and (not has_price or (r.get("price_min") is not None and twin.price_min is None)):  # a rupee amount beats a "$$" band, never the reverse
                twin.price_min, twin.price_max, twin.price_text, twin.price_source = r.get("price_min"), r.get("price_max"), r.get("price_text", ""), r["price_source"]
            if r.get("rating") is not None and twin.rating is None:
                twin.rating, twin.review_count, twin.rating_source = r["rating"], r.get("review_count"), r["rating_source"]
        twin.save()
        merged += 1
    return merged
