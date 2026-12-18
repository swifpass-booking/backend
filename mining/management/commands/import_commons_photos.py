from mining import commons, osm
from mining.importer import ScopedImport
from mining.models import Poi

HOST_CREDIT = {"images.happycow.net": "HappyCow", "fastly.4sqi.net": "Foursquare", "upload.wikimedia.org": "Wikimedia Commons", "thumb.wikimedia.org": "Wikimedia Commons"}  # last resort when the file has no author metadata
PER_CITY = 60  # the sights worth a photo: the notable ones, then the best documented


class Command(ScopedImport):
    help = "Give sights without a photo one from Wikimedia Commons (matched by name). Never replaces a photo already there."
    source = "commons"

    def scopes(self):
        return list(osm.CITIES)

    def fetch(self, scope):
        todo = Poi.objects.filter(city=scope, kind="sight", image_url="").order_by("-notable", "-description")[:PER_CITY]
        found = []
        for poi in todo:
            try:
                url, credit = commons.photo_for(poi)
            except Exception as e:  # one failed lookup must not lose the rest
                self.stderr.write(f"{poi.name}: {e}")
                continue
            if url:
                found.append((poi.pk, url, credit))
        return found

    def save(self, rows):
        for pk, url, credit in rows:
            Poi.objects.filter(pk=pk, image_url="").update(image_url=url, image_credit=credit)
        self.credit_existing(rows[0][0] if rows else None)
        return 0

    def credit_existing(self, _):
        """Photos that arrived without a credit (Wikipedia thumbnails, earlier runs): look the credit up from the file they point at."""
        todo = [(p, commons.file_title(p.image_url)) for p in Poi.objects.filter(image_credit="").exclude(image_url="")]
        todo = [(p, t) for p, t in todo if t]
        for i in range(0, len(todo), 50):
            try:
                found = commons.credits_for([t for _, t in todo[i:i + 50]])
            except Exception as e:
                self.stderr.write(f"credits: {e}")
                continue
            for p, t in todo[i:i + 50]:
                if found.get(t):
                    Poi.objects.filter(pk=p.pk).update(image_credit=found[t])
        for host, name in HOST_CREDIT.items():  # photos from other sources are credited to the site that served them
            Poi.objects.filter(image_credit="", image_url__startswith=f"https://{host}/").update(image_credit=name)
