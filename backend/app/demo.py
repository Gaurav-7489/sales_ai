"""Demo mode: fills demo.db with a sample brochure, leads, calls and meetings,
and provides the scripted prospect lines for the "Play demo call" button.
Everything here runs offline."""
import json
from datetime import datetime, timedelta

from . import compliance, config, db, knowledge, scheduling
from .agent import first_name
from .compliance import IST

SAMPLE_PDF = config.SAMPLE_DIR / "VandLabs_Services_Sample.pdf"

PROSPECT_SCRIPT = {
    "english": [
        "Yes, go ahead. What is this about?",
        "Mostly Excel and WhatsApp. Honestly, we miss a lot of follow-ups.",
        "Sounds useful. But how much will it cost?",
        "Okay, the first slot works for me.",
    ],
    "hinglish": [
        "Haan, bolo. Kis baare mein hai?",
        "Abhi sab Excel aur WhatsApp pe chalta hai. Kai baar follow-up miss ho jaate hain.",
        "Achha hai, lekin price kitna hoga?",
        "Theek hai, pehla wala slot chalega.",
    ],
    "hindi": [
        "हाँ, बोलिए। किस बारे में है?",
        "अभी सब Excel और WhatsApp पर चलता है। कई बार follow-up miss हो जाते हैं।",
        "अच्छा है, लेकिन कीमत कितनी होगी?",
        "ठीक है, पहला वाला slot चलेगा।",
    ],
}

LEADS = [
    ("Rajesh Mehta", "Mehta Motors", "+919800000001", "Car dealership in Pune, 2 showrooms, tracks leads in Excel", "Automotive Intelligence", "hinglish", "new", 0),
    ("Dr. Anita Rao", "Shree Clinic", "+919800000002", "Clinic with 3 doctors, appointments on phone and paper", "Business automation", "english", "new", 0),
    ("Vikram Shah", "GreenLeaf Pharma", "+919800000003", "Pharma distributor, manual stock reports", "Business intelligence", "english", "interested", 64),
    ("Pooja Iyer", "Urban Bites Cafe", "+919800000004", "Cafe chain, wants online orders", "Website development", "english", "contacted", 30),
    ("Sanjay Patil", "Sai Realty", "+919800000005", "Real estate broker, enquiries on WhatsApp", "AI integrations", "hinglish", "interested", 58),
    ("Meera Joshi", "Nova Fitness", "+919800000006", "Gym with 400 members", "Website development", "english", "won", 92),
    ("Arjun Kulkarni", "Om Hardware", "+919800000007", "Hardware shop", "Business automation", "hindi", "lost", 5),
]

PAST_CALLS = [
    # lead index, days ago, seconds, outcome, score, needs, objections, summary
    (5, 6, 214, "meeting_booked", 88, ["Members tracked on paper"], ["Price"], "Meera wants a website with online sign-ups. Meeting booked and later won."),
    (2, 2, 220, "interested", 64, ["Manual stock reports", "Wants clearer reports"], ["Already has a solution"], "Vikram uses Tally plus Excel; wants a live stock dashboard. Asked for a demo next week."),
    (4, 1, 112, "follow_up", 58, ["Handles enquiries on WhatsApp"], ["Price"], "Sanjay gets 50+ WhatsApp enquiries a day. Budget concern; send brochure."),
    (3, 1, 65, "callback", 30, [], [], "Pooja was busy; asked to call after 6 PM."),
    (6, 0, 24, "not_interested", 5, [], [], "Arjun is not interested. Added to do-not-call list."),
]


def seed(conn) -> None:
    db.wipe(conn)
    for k, v in db.DEFAULT_SETTINGS.items():
        db.set_setting(conn, k, v)
    if SAMPLE_PDF.exists():
        knowledge.add_document(conn, SAMPLE_PDF.name, SAMPLE_PDF.read_bytes())
    brain = knowledge.heuristic_brain(knowledge.all_text(conn))
    knowledge.save_brain(conn, brain)

    now = datetime.now(IST)
    ids = []
    for name, company, phone, info, service, lang, status, score in LEADS:
        ids.append(db.insert(conn, "leads", {
            "name": name, "company": company, "phone": phone, "business_info": info, "service": service,
            "language": lang, "status": status, "score": score, "consent": 1,
            "created_at": (now - timedelta(days=7)).isoformat(),
        }))
    rate = float(db.get_setting(conn, "rate_per_min"))
    for idx, days, secs, outcome, score, needs, objs, summary in PAST_CALLS:
        start = now - timedelta(days=days, hours=2)
        transcript = [
            {"role": "agent", "text": f"Hi {first_name(LEADS[idx][0])}, this is Aria, an AI assistant calling on behalf of VandLabs. This call may be recorded. Do you have two minutes?"},
            {"role": "prospect", "text": "Yes, tell me."},
        ]
        call_id = db.insert(conn, "calls", {
            "lead_id": ids[idx], "mode": "phone", "status": "done", "started_at": start.isoformat(),
            "ended_at": (start + timedelta(seconds=secs)).isoformat(), "duration_sec": secs, "outcome": outcome,
            "summary": summary, "score": score, "needs": json.dumps(needs), "objections": json.dumps(objs),
            "transcript": json.dumps(transcript), "cost": round(-(-secs // 30) * 0.5 * rate, 2),
        })
        if outcome in ("interested", "follow_up"):
            db.insert(conn, "followups", {
                "lead_id": ids[idx], "call_id": call_id, "channel": "whatsapp", "status": "draft", "created_at": db.now_iso(),
                "body": f"Hi {first_name(LEADS[idx][0])}, thanks for your time today! Sharing our brochure as promised. "
                        "Would you like a 20 minute demo this week?",
            })
    compliance.add_dnc(conn, LEADS[6][2], "Said not interested on a call")
    slot = scheduling.next_slots(conn, 1)
    if slot:
        scheduling.book(conn, ids[2], None, slot[0]["start_at"], "Demo: Business intelligence")
        db.update(conn, "leads", ids[2], {"status": "meeting"})
