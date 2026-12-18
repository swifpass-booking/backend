"""One GET/POST helper for the open-data importers: retries 429/5xx and non-JSON replies with backoff, honouring Retry-After."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

RETRY = (429, 500, 502, 503, 504)


def get_json(url, data=None, tries=4, timeout=90, sleep=time.sleep, headers=None, with_headers=False):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data, {"User-Agent": "swiftpass-fyp/1.0", **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.load(r)
                return (body, r.headers) if with_headers else body
        except urllib.error.HTTPError as e:
            if e.code not in RETRY or i == tries - 1:
                raise
            retry_after = e.headers.get("Retry-After", "")
            sleep(int(retry_after) if retry_after.isdigit() else 5 * 2 ** i)
        except (urllib.error.URLError, TimeoutError, ValueError):  # ValueError: an HTML error page where JSON should be
            if i == tries - 1:
                raise
            sleep(5 * 2 ** i)


def mediawiki(api, pause, **params):
    """A MediaWiki API query (Wikipedia, Wikivoyage). `pause` seconds first: the API answers 429 to bursts."""
    time.sleep(pause)
    return get_json(api + "?" + urllib.parse.urlencode({"format": "json", "formatversion": 2, **params}))
