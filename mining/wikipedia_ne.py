"""Nepali summaries from Nepali Wikipedia for the sights we took from English Wikipedia: the same article through its language link, so it is a true Nepali text, not a translation."""
import re

from .http import mediawiki

EN = "https://en.wikipedia.org/w/api.php"
NE = "https://ne.wikipedia.org/w/api.php"


def page_id(poi):
    """The English Wikipedia page id a sight came from: its own source id, or the curid in the link a merge copied onto it."""
    if poi.source == "wikipedia":
        return poi.source_id
    m = re.search(r"wikipedia\.org/\?curid=(\d+)", poi.website or "")
    return m.group(1) if m else None


def summaries(pois):
    """{poi pk: Nepali summary} for the sights that have a Nepali article."""
    ids = {}
    for p in pois:
        if page_id(p):
            ids.setdefault(page_id(p), []).append(p.pk)
    out, keys = {}, list(ids)
    for i in range(0, len(keys), 50):
        batch = keys[i:i + 50]
        pages = mediawiki(EN, 1.5, action="query", pageids="|".join(batch), prop="langlinks", lllang="ne", lllimit="max")["query"]["pages"]
        titles = {l["title"]: str(pg["pageid"]) for pg in pages for l in pg.get("langlinks", []) if "pageid" in pg}
        names = list(titles)
        for j in range(0, len(names), 20):
            got = mediawiki(NE, 1.5, action="query", titles="|".join(names[j:j + 20]), prop="extracts", exintro=1, explaintext=1, exsentences=3, exlimit="max", redirects=1)["query"]["pages"]
            for pg in got:
                text = " ".join((pg.get("extract") or "").split())[:600]
                origin = titles.get(pg.get("title"))
                if text and origin:
                    out.update({pk: text for pk in ids[origin]})
    return out
