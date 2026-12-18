"""Tiny cached JSON fetcher for the free public data feeds (no API keys, standard library only)."""
import json
import threading
import time
import urllib.request

_cache = {}  # url -> (expires_monotonic, data)
_lock = threading.Lock()
USER_AGENT = "swiftpass-live/1.0"


def fetch_json(url, ttl, timeout=6):
    """JSON from `url`, reused for `ttl` seconds. On a network error returns the last good answer (even if stale),
    else None, so a dead feed degrades the feature instead of breaking the request. Returns (data, stale)."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(url)
    if hit and hit[0] > now:
        return hit[1], False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 - fixed https URLs built in this package
            data = json.loads(res.read().decode("utf-8"))
    except Exception:
        return (hit[1], True) if hit else (None, True)
    with _lock:
        if len(_cache) > 500:  # shortcut: coarse size cap, not LRU
            _cache.clear()
        _cache[url] = (now + ttl, data)
    return data, False
