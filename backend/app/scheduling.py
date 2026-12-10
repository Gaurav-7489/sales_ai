"""Meeting slots from your availability settings, booking and .ics export."""
from datetime import datetime, timedelta

from . import db
from .compliance import IST


def _fmt(dt: datetime) -> str:
    return dt.strftime("%A %d %b, %I:%M %p").replace(" 0", " ")


def next_slots(conn, count: int = 2, now: datetime | None = None) -> list[dict]:
    avail = db.get_setting(conn, "availability") or {}
    days = set(avail.get("days", [0, 1, 2, 3, 4]))
    times = avail.get("times") or ["11:00", "16:00"]
    now = (now or datetime.now(IST)).astimezone(IST)
    taken = {r["start_at"] for r in db.rows(conn, "SELECT start_at FROM meetings WHERE status = 'scheduled'")}
    slots = []
    day = now.date() + timedelta(days=1)  # never book same-day
    for _ in range(30):
        if day.weekday() in days:
            for t in times:
                h, m = (int(x) for x in t.split(":"))
                dt = datetime(day.year, day.month, day.day, h, m, tzinfo=IST)
                iso = dt.isoformat()
                if iso not in taken:
                    slots.append({"start_at": iso, "label": _fmt(dt)})
                    if len(slots) == count:
                        return slots
        day += timedelta(days=1)
    return slots


def label(iso: str) -> str:
    return _fmt(datetime.fromisoformat(iso).astimezone(IST))


def book(conn, lead_id: int, call_id: int | None, start_at: str, topic: str) -> dict:
    avail = db.get_setting(conn, "availability") or {}
    mid = db.insert(
        conn,
        "meetings",
        {"lead_id": lead_id, "call_id": call_id, "start_at": start_at,
         "duration_min": int(avail.get("duration_min", 30)), "topic": topic, "status": "scheduled"},
    )
    db.update(conn, "leads", lead_id, {"status": "meeting"})
    return {"id": mid, "start_at": start_at, "label": label(start_at), "topic": topic}


def ics(meeting: dict, lead: dict, company: str) -> str:
    start = datetime.fromisoformat(meeting["start_at"])
    end = start + timedelta(minutes=meeting.get("duration_min") or 30)
    f = "%Y%m%dT%H%M%SZ"
    from datetime import timezone as tz

    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SalesAI//EN", "BEGIN:VEVENT",
        f"UID:meeting-{meeting['id']}@sales-ai",
        f"DTSTAMP:{datetime.now(tz.utc).strftime(f)}",
        f"DTSTART:{start.astimezone(tz.utc).strftime(f)}",
        f"DTEND:{end.astimezone(tz.utc).strftime(f)}",
        f"SUMMARY:{company} x {lead.get('company') or lead.get('name')}: {meeting.get('topic') or 'Discovery call'}",
        f"DESCRIPTION:Booked by the AI sales agent. Contact: {lead.get('name')} {lead.get('phone')}",
        "END:VEVENT", "END:VCALENDAR", "",
    ])
