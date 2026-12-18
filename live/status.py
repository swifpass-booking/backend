"""One answer to "is my trip okay?": live position, ETA, delay against the timetable, weather risk, and alerts."""
from django.utils import timezone

from catalog.tracking import build_tracking

from . import weather

DELAY_NOTICE_MIN = 10
DELAY_WARNING_MIN = 30
HORIZON_HOURS = 12  # weather alerts only for trips about to leave or already moving


def _digits(n):
    return str(n).translate(str.maketrans("0123456789", "०१२३४५६७८९"))


def delay_minutes(occ, tracking, now):
    """Minutes late vs the timetable, from a real GPS fix only; an estimate from the timetable cannot be late.
    None when it cannot be known (no fix, no ETA, no scheduled arrival)."""
    if tracking["position"]["source"] != "gps" or tracking["etaMinutes"] is None or not occ.arrives_at:
        return None
    scheduled_left = (occ.arrives_at - now).total_seconds() / 60
    return round(tracking["etaMinutes"] - scheduled_left)


def build_alerts(delay, risk, status, departs_in_hours):
    alerts = []
    if delay is not None and delay >= DELAY_NOTICE_MIN and status != "arrived":
        alerts.append({
            "type": "delay",
            "severity": "warning" if delay >= DELAY_WARNING_MIN else "info",
            "message": f"Running about {delay} minutes behind the timetable.",
            "messageNe": f"समय तालिकाभन्दा करिब {_digits(delay)} मिनेट ढिलो चलिरहेको छ।",
        })
    if risk["level"] in ("caution", "high") and status != "arrived" and departs_in_hours <= HORIZON_HOURS:
        alerts.append({
            "type": "weather",
            "severity": "warning" if risk["level"] == "high" else "info",
            "message": "; ".join(risk["reasons"][:2]) + ". This can cause delays.",
            # shortcut: the Nepali line is generic (no place names, which the weather reasons carry in English), until reasons are localised
            "messageNe": ("मौसम धेरै खराब छ" if risk["level"] == "high" else "मौसम अलि खराब छ") + ", त्यसैले यात्रामा ढिलाइ हुन सक्छ।",
        })
    return alerts


def trip_status(occ, now=None):
    """Status dict for one occurrence, or None when the trip has no route (events)."""
    now = now or timezone.now()
    tr = build_tracking(occ, now)
    if tr is None:
        return None
    route = tr["route"]
    mid = route[len(route) // 2] if len(route) > 2 else None
    risk = weather.route_weather(occ.mode, tr["origin"], tr["destination"], mid)
    delay = delay_minutes(occ, tr, now)
    hours = (occ.departs_at - now).total_seconds() / 3600
    return {
        "occurrenceId": occ.id,
        "title": tr["title"],
        "mode": tr["mode"],
        "status": tr["status"],
        "etaMinutes": tr["etaMinutes"],
        "delayMinutes": delay,
        "positionSource": tr["position"]["source"],
        "from": tr["origin"]["city"],
        "to": tr["destination"]["city"],
        "departsAt": tr["departsAt"],
        "weather": risk,
        "alerts": build_alerts(delay, risk, tr["status"], hours),
    }
