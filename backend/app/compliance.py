"""Calling rules: do-not-call list, calling hours, consent and opt-out detection."""
import re
from datetime import datetime, timedelta, timezone

from . import db

IST = timezone(timedelta(hours=5, minutes=30))

OPT_OUT = [
    "not interested", "no interest", "don't call", "dont call", "do not call", "stop calling",
    "remove my number", "unsubscribe", "never call", "no thanks", "no thank you",
    "interest nahi", "interested nahi", "call mat", "phone mat", "band karo", "mat karo call",
    "nahi chahiye", "रुचि नहीं", "कॉल मत",
]


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "91" + digits
    return "+" + digits if digits else ""


def is_opt_out(text: str) -> bool:
    t = (text or "").lower()
    return any(p in t for p in OPT_OUT)


def add_dnc(conn, phone: str, reason: str = "Asked not to be called") -> None:
    p = normalize_phone(phone)
    if not p:
        return
    conn.execute(
        "INSERT OR REPLACE INTO dnc (phone, reason, added_at) VALUES (?, ?, ?)", (p, reason, db.now_iso())
    )
    conn.commit()


def is_dnc(conn, phone: str) -> bool:
    p = normalize_phone(phone)
    return bool(p) and db.row(conn, "SELECT phone FROM dnc WHERE phone = ?", (p,)) is not None


def within_hours(conn, now: datetime | None = None) -> bool:
    now = (now or datetime.now(IST)).astimezone(IST)
    start = int(db.get_setting(conn, "call_start_hour"))
    end = int(db.get_setting(conn, "call_end_hour"))
    return start <= now.hour < end


def checks(conn, lead: dict, now: datetime | None = None) -> list[dict]:
    """Pre-call checklist shown on the dashboard. `ok` False blocks a phone call."""
    return [
        {"id": "dnc", "label": "Number not on do-not-call list", "ok": not is_dnc(conn, lead.get("phone", ""))},
        {"id": "hours", "label": "Within allowed calling hours", "ok": within_hours(conn, now)},
        {"id": "consent", "label": "Prospect agreed to be contacted", "ok": bool(lead.get("consent"))},
    ]
