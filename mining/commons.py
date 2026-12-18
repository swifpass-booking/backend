"""Photos of sights from Wikimedia Commons (free licences): a geotagged file near the sight whose name shares a word with the sight's own name.
A photo is only taken on a name match, so a card never shows a street that merely stands nearby."""
import html
import re
import urllib.parse

from .http import mediawiki

API = "https://commons.wikimedia.org/w/api.php"
GENERIC = {"temple", "stupa", "square", "durbar", "nepal", "lake", "park", "museum", "national", "kathmandu", "pokhara", "chitwan", "lumbini", "nagarkot", "viewpoint", "monastery", "gompa", "view", "file", "the", "and", "jpg", "jpeg"}


def words(text):
    return {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in GENERIC}


def credit(info):
    meta = info.get("extmetadata") or {}
    artist = html.unescape(re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", ""))).strip()[:80]
    licence = (meta.get("LicenseShortName") or {}).get("value", "")
    return " · ".join(x for x in (artist, licence) if x)[:200]


def pick(name, files):
    """(thumbnail, credit) of the first JPEG whose file name shares a distinctive word with `name`, else ("", "")."""
    wanted = words(name)
    for f in files:
        info = (f.get("imageinfo") or [{}])[0]
        if info.get("mime") == "image/jpeg" and wanted & words(f.get("title", "")) and info.get("thumburl", "").startswith("https://"):
            return info["thumburl"][:500], credit(info)
    return "", ""


def photo_for(poi):
    res = mediawiki(API, 1.5, action="query", generator="geosearch", ggscoord=f"{poi.latitude}|{poi.longitude}", ggsradius=400, ggsnamespace=6, ggslimit=15,
                    prop="imageinfo", iiprop="url|mime|extmetadata", iiextmetadatafilter="Artist|LicenseShortName", iiurlwidth=640)
    return pick(poi.name, (res.get("query") or {}).get("pages", []))


def file_title(url):
    """The Commons file a thumbnail URL points at ("File:Name.jpg"), or None for any other host."""
    m = re.match(r"https://(?:upload|thumb)\.wikimedia\.org/wikipedia/commons/thumb/\w/\w\w/([^/]+)/", url)
    return "File:" + urllib.parse.unquote(m.group(1)) if m else None


def credits_for(titles):
    """{file title: credit} for up to 50 Commons files in one call."""
    res = mediawiki(API, 1.5, action="query", titles="|".join(titles), prop="imageinfo", iiprop="extmetadata", iiextmetadatafilter="Artist|LicenseShortName")
    return {p["title"]: credit((p.get("imageinfo") or [{}])[0]) for p in (res.get("query") or {}).get("pages", [])}
