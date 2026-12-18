import asyncio
import json
import time
from datetime import timedelta

from asgiref.sync import sync_to_async
from django.http import JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from bookings.models import Booking
from catalog.models import Occurrence
from accounts.views import require_auth
from swiftpass.http import error

from . import flights
from .status import trip_status

STREAM_SECONDS = 55  # EventSource reconnects on its own, so a stream never needs to live long
STREAM_TICK = 5


_status_cache = {}  # occurrence id -> (expires, status). shortcut: per worker process; N viewers of one trip cost one computation per tick
STATUS_TTL = 4
MAX_STREAMS = 150  # per worker: each open stream is cheap but not free
_open_streams = 0


async def _shared_status(occurrence_id):
    hit = _status_cache.get(occurrence_id)
    if hit and hit[0] > time.monotonic():
        return hit[1]

    def snapshot():
        occ = _occurrence(occurrence_id)
        return occ and trip_status(occ)

    data = await sync_to_async(snapshot)()
    if len(_status_cache) > 500:
        _status_cache.clear()
    _status_cache[occurrence_id] = (time.monotonic() + STATUS_TTL, data)
    return data


def _occurrence(occurrence_id):
    return Occurrence.objects.select_related("service", "service__origin_place", "service__dest_place").filter(id=occurrence_id).first()


@require_GET
def live_flights(request):
    """GET /v1/live/flights — real aircraft over Nepal (ADS-B). Not tied to the seeded timetable."""
    return JsonResponse(flights.live_flights())


@require_GET
def occurrence_status(request, occurrence_id):
    """GET /v1/occurrences/<id>/status — position source, ETA, delay, weather risk and alerts in one answer."""
    occ = _occurrence(occurrence_id)
    if not occ:
        return error(404, "not_found", "No such trip.")
    data = trip_status(occ)
    if data is None:
        return error(422, "not_trackable", "Events are not tracked.")
    return JsonResponse(data)


async def occurrence_stream(request, occurrence_id):
    """GET /v1/occurrences/<id>/stream — server-sent events: a status frame every few seconds, only when it changed.

    Async, so a waiting viewer costs an idle coroutine, not a worker thread (needs an ASGI server, see start.sh)."""
    if request.method != "GET":
        return error(405, "method_not_allowed", "GET only.")
    if not await Occurrence.objects.filter(id=occurrence_id).aexists():
        return error(404, "not_found", "No such trip.")

    if _open_streams >= MAX_STREAMS:
        return error(429, "busy", "Too many live viewers right now. Try again in a moment.")

    async def frames():
        global _open_streams
        _open_streams += 1
        try:
            end, last = time.monotonic() + STREAM_SECONDS, None
            while time.monotonic() < end:
                data = await _shared_status(occurrence_id)
                if data is None:
                    yield "event: end\ndata: {}\n\n"
                    return
                payload = json.dumps(data, separators=(",", ":"))
                yield f"event: status\ndata: {payload}\n\n" if payload != last else ": keep-alive\n\n"
                last = payload
                await asyncio.sleep(STREAM_TICK)
        finally:  # runs on client disconnect too (the generator is closed)
            _open_streams -= 1

    res = StreamingHttpResponse(frames(), content_type="text/event-stream")
    res["Cache-Control"] = "no-cache, no-transform"  # no-transform: proxies (Next dev, nginx) must not gzip-buffer the stream
    res["X-Accel-Buffering"] = "no"
    return res


@require_GET
@require_auth
def my_alerts(request):
    """GET /v1/live/alerts — delay and weather alerts for the signed-in traveller's confirmed trips leaving within a day or already moving."""
    now = timezone.now()
    rows = Booking.objects.filter(user_id=request.user_id, status="confirmed", departs_at__gte=now - timedelta(hours=12), departs_at__lte=now + timedelta(hours=24)).select_related("occurrence", "occurrence__service", "occurrence__service__origin_place", "occurrence__service__dest_place")[:10]
    out = []
    for b in rows:
        st = trip_status(b.occurrence, now)
        if st and st["alerts"]:
            out.append({"bookingId": b.id, "reference": b.reference, **st})
    return JsonResponse({"alerts": out})
