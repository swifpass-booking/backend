"""Where is this bus/train/flight right now? Shared by the tracking endpoint, the live stream and trip status."""
from datetime import timedelta

from django.utils import timezone

from . import geo, routing
from .models import VehiclePosition


def place_point(place):
    if not place or place.latitude is None or place.longitude is None:
        return None
    return {"name": place.name, "city": place.city, "lat": place.latitude, "lng": place.longitude}


def build_tracking(occ, now=None):
    """Position, progress and ETA for one occurrence, or None when the trip has no route to show (events).

    With a GPS fix newer than 10 minutes the position is `source: "gps"`. Otherwise it is estimated from the timetable
    along the road (buses) or the straight line and marked "simulated", so nobody mistakes an estimate for a real reading.
    """
    origin, dest = place_point(occ.service.origin_place), place_point(occ.service.dest_place)
    if not origin or not dest:
        return None

    now = now or timezone.now()
    o_pt, d_pt = (origin["lat"], origin["lng"]), (dest["lat"], dest["lng"])
    road = routing.road_route(o_pt, d_pt) if occ.mode == "bus" else None  # only buses follow roads
    route = road["points"] if road else [list(o_pt), list(d_pt)]
    total_km = road["distance_km"] if road else geo.haversine_km(*o_pt, *d_pt)

    fix = VehiclePosition.objects.filter(occurrence=occ).first()
    if fix and now - fix.updated_at < timedelta(minutes=10):
        progress = geo.snap_fraction(route, fix.latitude, fix.longitude) if road else max(
            0.0, min(1.0, 1 - geo.haversine_km(fix.latitude, fix.longitude, *d_pt) / total_km if total_km else 1.0)
        )
        pos = {
            "lat": fix.latitude,
            "lng": fix.longitude,
            "speedKmh": fix.speed_kmh,
            "heading": fix.heading,
            "updatedAt": fix.updated_at.isoformat(),
            "source": "gps",
        }
        remaining_km = total_km * (1 - progress)
        speed = fix.speed_kmh or 0
        eta = round(remaining_km / speed * 60) if speed > 5 else None
        status = "arrived" if remaining_km < 1 else "en_route"
    else:
        if occ.arrives_at and occ.departs_at and occ.arrives_at > occ.departs_at:
            span = (occ.arrives_at - occ.departs_at).total_seconds()
            progress = max(0.0, min(1.0, (now - occ.departs_at).total_seconds() / span))
        else:
            progress = 1.0 if now >= occ.departs_at else 0.0
        status = "not_started" if now < occ.departs_at else ("arrived" if progress >= 1 else "en_route")
        lat, lng = geo.point_at(route, progress)
        ahead = geo.point_at(route, min(1.0, progress + 0.01))
        behind = geo.point_at(route, max(0.0, progress - 0.01))
        pos = {
            "lat": lat,
            "lng": lng,
            "speedKmh": None,
            "heading": geo.bearing(*behind, *ahead) if behind != ahead else geo.bearing(*o_pt, *d_pt),
            "updatedAt": now.isoformat(),
            "source": "simulated",
        }
        eta = round((occ.arrives_at - now).total_seconds() / 60) if occ.arrives_at and now < occ.arrives_at else None

    return {
        "occurrenceId": occ.id,
        "mode": occ.mode,
        "title": occ.service.title,
        "departsAt": occ.departs_at.isoformat(),
        "arrivesAt": occ.arrives_at.isoformat() if occ.arrives_at else None,
        "origin": origin,
        "destination": dest,
        "position": pos,
        "progress": round(progress, 4),
        "status": status,
        "etaMinutes": eta,
        "totalKm": round(total_km, 1),
        "route": route,
        "routeSource": "road" if road else "straight",
    }
