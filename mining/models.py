from django.db import models


class ScrapedFlight(models.Model):
    """One flight row seen on a scrape pass. Each pass inserts new rows so fare history is kept."""
    origin = models.CharField(max_length=10)
    destination = models.CharField(max_length=10)
    travel_date = models.DateField()
    airline = models.CharField(max_length=120)
    flight_number = models.CharField(max_length=20, blank=True)
    depart_time = models.CharField(max_length=10)
    arrive_time = models.CharField(max_length=10)
    duration = models.CharField(max_length=30, blank=True)
    stops = models.CharField(max_length=30, blank=True)
    price = models.IntegerField(null=True, blank=True)  # whole currency units; null = source showed no price
    currency = models.CharField(max_length=3, default="NPR")
    source = models.CharField(max_length=30, default="google_flights")
    scraped_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["origin", "destination", "travel_date", "-scraped_at"])]
        ordering = ["-scraped_at"]


class ScrapedStay(models.Model):
    """One hotel price seen for a check-in night. Rows are kept per pass for price history."""
    city = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    checkin = models.DateField()
    nights = models.PositiveSmallIntegerField(default=1)
    price = models.IntegerField(null=True, blank=True)  # total for the stay, whole currency units
    currency = models.CharField(max_length=3, default="NPR")
    rating = models.FloatField(null=True, blank=True)
    source = models.CharField(max_length=30, default="booking_com")
    scraped_at = models.DateTimeField(auto_now_add=True, db_index=True)


class ScrapedBus(models.Model):
    origin = models.CharField(max_length=100)
    destination = models.CharField(max_length=100)
    travel_date = models.DateField()
    operator = models.CharField(max_length=255)
    bus_type = models.CharField(max_length=120, blank=True)
    depart_time = models.CharField(max_length=10)
    arrive_time = models.CharField(max_length=10, blank=True)
    duration = models.CharField(max_length=30, blank=True)
    price = models.IntegerField(null=True, blank=True)  # lowest seat price, NPR
    price_max = models.IntegerField(null=True, blank=True)
    seats_available = models.IntegerField(null=True, blank=True)
    source = models.CharField(max_length=30, default="bussewa")
    scraped_at = models.DateTimeField(auto_now_add=True, db_index=True)


class ScrapedEvent(models.Model):
    """Upcoming event. One row per URL, refreshed on each pass."""
    name = models.CharField(max_length=255)
    starts_at = models.CharField(max_length=40)  # source ISO text, kept as given
    city = models.CharField(max_length=100, blank=True)
    venue = models.CharField(max_length=255, blank=True)
    url = models.URLField(max_length=500, unique=True)
    image = models.URLField(max_length=500, blank=True)
    source = models.CharField(max_length=30, default="bandsintown")
    scraped_at = models.DateTimeField(auto_now=True, db_index=True)


class Poi(models.Model):
    """A restaurant or sight near a destination. Upserted by (source, source_id); the agent may only quote these rows."""
    city = models.CharField(max_length=100, db_index=True)
    kind = models.CharField(max_length=20, db_index=True)  # restaurant | sight
    name = models.CharField(max_length=255)
    name_ne = models.CharField(max_length=255, blank=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    tags = models.JSONField(default=list)  # e.g. ["nepali", "vegetarian", "museum"]
    opening_hours = models.CharField(max_length=255, blank=True)  # raw OSM syntax, shown as-is
    website = models.URLField(max_length=500, blank=True)
    price_min = models.IntegerField(null=True, blank=True)  # NPR; null = unknown, OSM carries no prices
    price_max = models.IntegerField(null=True, blank=True)
    description = models.TextField(blank=True)  # from Wikivoyage; shown as-is
    image_url = models.URLField(max_length=500, blank=True)  # Wikipedia thumbnail
    image_credit = models.CharField(max_length=200, blank=True)  # "Author · licence" for a Wikimedia Commons photo
    description_ne = models.TextField(blank=True)  # the Nepali Wikipedia summary of the same article, where one exists
    price_text = models.CharField(max_length=200, blank=True)  # the source's own words, e.g. "Rs 300-600, free for locals"
    rating = models.FloatField(null=True, blank=True)  # 0-5, entered by hand; null = unknown
    review_count = models.IntegerField(null=True, blank=True)  # how many reviews the rating rests on
    rating_source = models.CharField(max_length=30, blank=True)  # "happycow" or "curated"
    price_source = models.CharField(max_length=30, blank=True)  # who set price/rating, e.g. "curated"
    notable = models.BooleanField(default=False)  # OSM links it to Wikipedia/Wikidata: a landmark signal, used only for ordering
    source = models.CharField(max_length=30, default="osm")
    source_id = models.CharField(max_length=100)
    fetched_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source", "source_id"], name="poi_source_unique")]


class ImportRun(models.Model):
    """When a source last finished a scope (a city or wiki page) cleanly. Failed scopes leave no row, so the refresher retries only them."""
    source = models.CharField(max_length=30)
    scope = models.CharField(max_length=100)
    finished_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source", "scope"], name="importrun_unique")]
