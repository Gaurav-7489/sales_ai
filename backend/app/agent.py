"""The sales agent: runs a conversation turn by turn, tracks lead score,
needs and objections, books meetings and writes the call summary.

Two brains:
  * Groq LLM (when GROQ_API_KEY is set and Demo mode is off)
  * An offline rule-based agent that uses the same knowledge base. It needs
    no internet, so Demo mode always works.
"""
import json
import math
import re
import time

from . import compliance, db, knowledge, llm, prompts, scheduling

SESSIONS: dict[int, dict] = {}
MAX_TURNS = 16

# ---------------- phrases for the offline agent ----------------
T = {
    "english": {
        "opening": "Hi {name}, this is {agent}, an AI assistant calling on behalf of {company}. This call may be recorded. Do you have two minutes?",
        "discovery": "Thank you! We help businesses like {biz} save time with simple software. How do you manage your customer enquiries and follow-ups today?",
        "pitch": "That's very common. {pitch} Would a short demo with our team be useful? I can do {s1} or {s2}.",
        "price": "{price} The exact cost depends on what you need, so our team gives a proper quote in the meeting. Would {s1} or {s2} work?",
        "details": "Sure, I'll send the details on WhatsApp. A quick call with our team will help even more. Would {s1} or {s2} work?",
        "already": "Good that you have something in place. We usually connect those tools and remove the manual work. Is a short demo worth it? {s1} or {s2}?",
        "busy": "No problem at all. I'll ask our team to call you at a better time. Thank you and have a great day!",
        "booked": "Done! I've booked {slot} with our team. You'll get a confirmation on WhatsApp. Thank you, {name}!",
        "optout": "Understood, sorry for the disturbance. We won't call you again. Have a good day!",
        "ask_slot": "Which works better for you, {s1} or {s2}?",
        "dontknow": "Good question. Our team will confirm that exactly in the meeting.",
        "goodbye": "Thank you for your time, {name}. I'll send our details on WhatsApp. Have a great day!",
        "human": "Of course, I'll ask a member of our sales team to call you right away. Thank you!",
        "more": "Could you tell me a bit more about how that works today?",
        "service": "Our {svc} can help: {desc}",
    },
    "hinglish": {
        "opening": "Namaste {name} ji, main {agent} hoon, {company} ki taraf se ek AI assistant. Yeh call record ho sakti hai. Kya aapke paas do minute hain?",
        "discovery": "Thank you! Hum {biz} jaise businesses ka time bachane ke liye simple software banate hain. Abhi aap customer enquiries aur follow-ups kaise manage karte hain?",
        "pitch": "Yeh bahut common hai. {pitch} Kya hamari team ke saath ek chhota demo useful rahega? {s1} ya {s2}?",
        "price": "{price} Exact cost aapki zaroorat pe depend karti hai, isliye team meeting mein sahi quote degi. {s1} ya {s2} chalega?",
        "details": "Bilkul, main WhatsApp pe details bhej dungi. Lekin team ke saath ek chhoti call zyada helpful rahegi. {s1} ya {s2}?",
        "already": "Achha hai ki aapke paas kuch system hai. Hum aksar un tools ko connect karke manual kaam hata dete hain. Ek chhota demo dekh lein? {s1} ya {s2}?",
        "busy": "Koi baat nahi. Main team ko bolungi ki aapko sahi time pe call karein. Dhanyavaad!",
        "booked": "Ho gaya! {slot} ko hamari team ke saath meeting book kar di hai. WhatsApp pe confirmation aa jayega. Thank you {name} ji!",
        "optout": "Samajh gayi, disturb karne ke liye sorry. Hum aapko dobara call nahi karenge. Dhanyavaad!",
        "ask_slot": "Aapke liye kaunsa better hai, {s1} ya {s2}?",
        "dontknow": "Achha sawaal hai. Yeh hamari team meeting mein exactly confirm kar degi.",
        "goodbye": "Aapke time ke liye thank you {name} ji. Main WhatsApp pe details bhej deti hoon. Have a great day!",
        "human": "Zaroor, main abhi hamari sales team se aapko call karwati hoon. Thank you!",
        "more": "Thoda aur bataiye, abhi yeh kaam kaise hota hai?",
        "service": "Hamara {svc} isme help karega: {desc}",
    },
    "hindi": {
        "opening": "नमस्ते {name} जी, मैं {agent} हूँ, {company} की ओर से एक AI असिस्टेंट। यह कॉल रिकॉर्ड हो सकती है। क्या आपके पास दो मिनट हैं?",
        "discovery": "धन्यवाद! हम {biz} जैसे बिज़नेस का समय बचाने के लिए आसान software बनाते हैं। अभी आप ग्राहकों की पूछताछ और follow-up कैसे संभालते हैं?",
        "pitch": "यह बहुत आम बात है। {pitch} क्या हमारी टीम के साथ एक छोटा demo उपयोगी रहेगा? {s1} या {s2}?",
        "price": "{price} सही कीमत आपकी ज़रूरत पर निर्भर है, इसलिए टीम मीटिंग में quote देगी। {s1} या {s2} ठीक रहेगा?",
        "details": "ज़रूर, मैं WhatsApp पर जानकारी भेज दूँगी। टीम के साथ एक छोटी कॉल और भी मददगार होगी। {s1} या {s2}?",
        "already": "अच्छा है कि आपके पास पहले से कुछ है। हम उन tools को जोड़कर manual काम कम करते हैं। एक छोटा demo देखें? {s1} या {s2}?",
        "busy": "कोई बात नहीं। मैं टीम से कहूँगी कि आपको सही समय पर कॉल करें। धन्यवाद!",
        "booked": "हो गया! {slot} को हमारी टीम के साथ मीटिंग बुक कर दी है। WhatsApp पर confirmation आ जाएगा। धन्यवाद {name} जी!",
        "optout": "समझ गई, परेशान करने के लिए माफ़ी। हम आपको दोबारा कॉल नहीं करेंगे। धन्यवाद!",
        "ask_slot": "आपके लिए कौन सा बेहतर है, {s1} या {s2}?",
        "dontknow": "अच्छा सवाल है। यह हमारी टीम मीटिंग में पक्का बता देगी।",
        "goodbye": "आपके समय के लिए धन्यवाद {name} जी। मैं WhatsApp पर जानकारी भेज देती हूँ।",
        "human": "ज़रूर, मैं अभी हमारी sales टीम से आपको कॉल करवाती हूँ। धन्यवाद!",
        "more": "थोड़ा और बताइए, अभी यह काम कैसे होता है?",
        "service": "हमारा {svc} इसमें मदद करेगा: {desc}",
    },
}

NEEDS = {
    r"excel|spreadsheet|sheet": "Manages data in Excel",
    r"whatsapp": "Handles enquiries on WhatsApp",
    r"miss|forget|bhool|lost lead|chhoot": "Leads and follow-ups get missed",
    r"manual|paper|register|diary|haath se|notebook": "Lots of manual paperwork",
    r"website|online presence|google": "Needs a better online presence",
    r"inventory|stock|godown": "Inventory is hard to track",
    r"report|analytics|dashboard|numbers|data": "Wants clearer reports",
    r"bill|invoice|payment": "Billing and invoices take time",
    r"staff|time|busy team|employees": "Team spends too much time on routine work",
}
OBJECTIONS = [
    (r"price|cost|how much|kitna|kitne|charges|budget|expensive|mehenga|mehnga|afford|fees|kimat|कीमत", "price", "Price"),
    (r"send (me )?(the )?details|whatsapp pe bhej|email|brochure|send info|details bhej", "details", "Wants details first"),
    (r"already (have|use|using)|pehle se|we use|humare paas|existing (system|software)|पहले से", "already", "Already has a solution"),
]
BUSY = r"\bbusy\b|call (me )?later|baad mein|abhi nahi|not now|meeting mein|driving|call back|callback"
HUMAN = r"\bhuman\b|real person|talk to (someone|a person)|insaan|manager se baat"
def _words(alts: str) -> str:
    """Whole-word match that also works for Hindi (\\b fails on Devanagari vowel signs)."""
    return rf"(?<![\w\u0900-\u097F])({alts})(?![\w\u0900-\u097F])"


YES = _words("yes|yeah|yup|sure|ok|okay|haan|han|ha|ji|theek|thik|fine|chalega|done|go ahead|bolo|tell me|perfect|works|great|bilkul|हाँ|हां|ठीक|बोलिए|चलेगा")
NO_SLOT = r"neither|none|not (those|these)|dono nahi|koi aur|another (day|time)|different time"
QUESTION = r"\?|^(what|how|do|does|can|is|are|which|who|where|why|kya|kaise|kaun|kitna)\b"
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


TITLES = {"dr", "dr.", "mr", "mr.", "mrs", "mrs.", "ms", "ms.", "shri", "smt", "smt.", "prof", "prof."}


def first_name(name: str) -> str:
    """'Dr. Anita Rao' -> 'Dr. Anita' (keeps the title, which sounds polite on a call)."""
    parts = (name or "").split()
    if len(parts) >= 2 and parts[0].lower() in TITLES:
        return f"{parts[0]} {parts[1]}"
    return parts[0] if parts else "there"


def _t(lang: str, key: str, **kw) -> str:
    return T.get(lang, T["english"])[key].format(**kw)


# ---------------- session helpers ----------------
def _settings(conn) -> dict:
    return db.all_settings(conn)


def start(conn, lead_id: int, mode: str, language: str | None = None) -> dict:
    lead = db.row(conn, "SELECT * FROM leads WHERE id = ?", (lead_id,))
    if not lead:
        raise ValueError("Lead not found")
    s = _settings(conn)
    lang = language or lead.get("language") or s["default_language"]
    call_id = db.insert(conn, "calls", {"lead_id": lead_id, "mode": mode, "status": "live", "started_at": db.now_iso()})
    opening = _t(lang, "opening", name=first_name(lead["name"]), agent=s["agent_name"], company=s["company_name"])
    sess = {
        "call_id": call_id, "lead": lead, "mode": mode, "language": lang, "demo": db.is_demo(),
        "stage": "discovery", "score": 10, "needs": [], "objections": [], "slots": [], "meeting": None,
        "ended": False, "turns": 0, "close_tries": 0, "t0": time.time(),
        "history": [{"role": "agent", "text": opening}],
    }
    SESSIONS[call_id] = sess
    _persist(conn, sess)
    db.update(conn, "leads", lead_id, {"status": "contacted"} if lead["status"] == "new" else {})
    return public(sess)


def public(sess: dict) -> dict:
    return {
        "call_id": sess["call_id"], "stage": sess["stage"], "score": sess["score"], "needs": sess["needs"],
        "objections": sess["objections"], "meeting": sess["meeting"], "ended": sess["ended"],
        "transcript": sess["history"], "language": sess["language"], "outcome": sess.get("outcome"),
        "brain": sess.get("brain_used", "offline"),
    }


def _persist(conn, sess: dict) -> None:
    db.update(conn, "calls", sess["call_id"], {
        "transcript": json.dumps(sess["history"], ensure_ascii=False), "score": sess["score"],
        "needs": json.dumps(sess["needs"], ensure_ascii=False),
        "objections": json.dumps(sess["objections"], ensure_ascii=False),
    })


def _add_unique(lst: list, items) -> None:
    for i in items:
        if i and i not in lst:
            lst.append(i)


# ---------------- main turn ----------------
async def respond(conn, call_id: int, text: str) -> dict:
    sess = SESSIONS.get(call_id)
    if not sess:
        raise ValueError("Call is not active")
    if sess["ended"]:
        return public(sess)
    text = (text or "").strip()
    if not text:
        return public(sess)
    sess["history"].append({"role": "prospect", "text": text})
    sess["turns"] += 1

    if compliance.is_opt_out(text):
        compliance.add_dnc(conn, sess["lead"]["phone"])
        sess["outcome"] = "not_interested"
        _say(sess, _t(sess["language"], "optout"))
        return finish(conn, call_id)

    result = None
    if sess["mode"] != "demo" and llm.allowed(sess["demo"]):  # the scripted demo call stays on the offline brain
        result = await _llm_turn(conn, sess)
    if result is None:
        result = _offline_turn(conn, sess, text)
        sess["brain_used"] = "offline"
    else:
        sess["brain_used"] = "groq"

    _say(sess, result["reply"])
    if sess["turns"] >= MAX_TURNS and not sess["ended"] and not result.get("end"):
        _say(sess, _t(sess["language"], "goodbye", name=first_name(sess["lead"]["name"])))
        result["end"] = True
    if result.get("end"):
        return finish(conn, call_id)
    _persist(conn, sess)
    return public(sess)


def _say(sess: dict, text: str) -> None:
    sess["history"].append({"role": "agent", "text": text})


# ---------------- offline agent ----------------
def _slots(conn, sess, fresh=False) -> list[dict]:
    if fresh or not sess["slots"]:
        exclude = {s["start_at"] for s in sess["slots"]} if fresh else set()
        pool = scheduling.next_slots(conn, count=2 + len(exclude))
        sess["slots"] = [s for s in pool if s["start_at"] not in exclude][:2] or pool[:2]
    return sess["slots"]


def _slot_kw(conn, sess, fresh=False) -> dict:
    sl = _slots(conn, sess, fresh)
    if len(sl) < 2:
        sl = sl + sl or [{"label": "a time that suits you", "start_at": ""}] * 2
    return {"s1": sl[0]["label"], "s2": sl[1]["label"]}


def _match_slot(sess, text: str) -> dict | None:
    t = text.lower()
    sl = sess["slots"]
    if not sl:
        return None
    for i, s in enumerate(sl):
        lbl = s["label"].lower()
        day = lbl.split()[0]
        hour = lbl.split(",")[-1].strip().split(":")[0]
        hour24 = str(int(hour) + 12) if "pm" in lbl and hour != "12" else hour
        if day in t or re.search(rf"\b({hour}|{hour24})\b", t):
            return s
        if (i == 0 and re.search(_words("first|pehla|pehli|pehle wala|1st|पहला|पहले"), t)) or (
            i == 1 and re.search(_words("second|dusra|doosra|dusri|2nd|दूसरा|दूसरे"), t)
        ):
            return s
    if any(d in t for d in WEEKDAYS):
        return None  # they named a day we didn't offer
    if re.search(YES, t):
        return sl[0]
    return None


def _pick_service(conn, sess) -> dict | None:
    brain = knowledge.get_brain(conn)
    services = brain.get("services") or []
    if not services:
        return None
    ctx = " ".join([sess["lead"].get("service", ""), sess["lead"].get("business_info", ""), " ".join(sess["needs"]),
                    " ".join(h["text"] for h in sess["history"] if h["role"] == "prospect")]).lower()
    want = (sess["lead"].get("service") or "").lower()
    latest = next((h["text"].lower() for h in reversed(sess["history"]) if h["role"] == "prospect"), "")

    name_words = {s["name"]: set(re.findall(r"[a-z]{4,}", s["name"].lower())) for s in services}
    shared = {w for w in set().union(*name_words.values()) if sum(w in ws for ws in name_words.values()) > 1}

    def named(s, text):  # distinctive words of the service's name the customer used ("website" -> Website development)
        return sum(1 for w in name_words[s["name"]] - shared if w[:6] in text)

    # If the customer just asked about a specific service, talk about that one (and remember it).
    asked = max(services, key=lambda s: named(s, latest))
    if named(asked, latest):
        sess["focus_service"] = asked["name"]
    focus = sess.get("focus_service")

    def score(s):
        if focus and s["name"] == focus:
            return 1000
        bonus = 5 if want and want in s["name"].lower() else 0
        words = set(re.findall(r"[a-z]{4,}", (s["name"] + " " + s.get("description", "") + " " + s.get("ideal_for", "")).lower()))
        return bonus + sum(1 for w in words if w in ctx)

    return max(services, key=score)


def _answer_from_docs(conn, question: str) -> str | None:
    """Best matching sentence from the documents. FAQ answers get the score of
    the question they belong to; questions themselves are never returned."""
    hits = knowledge.search(conn, question, k=2)
    if not hits:
        return None
    q = set(knowledge._tokens(question))
    best, best_score = None, 0
    for h in hits:
        prev_q_score = 0
        for sent in re.split(r"(?<=[.!?])\s+|\n", h["text"]):
            sent = sent.strip(" -•")
            overlap = len(q & set(knowledge._tokens(sent)))
            if sent.endswith("?") or re.match(r"^(Q|Question)[:.]", sent, re.I):
                prev_q_score = overlap
                continue
            sent = re.sub(r"^(A|Answer)[:.]\s*", "", sent, flags=re.I)
            sc = overlap + prev_q_score
            prev_q_score = 0
            if 25 < len(sent) < 260 and sc > best_score:
                best, best_score = sent, sc
    if best and not best.endswith((".", "!", "?")):
        best += "."
    return best if best_score >= 1 else None


def _offline_turn(conn, sess: dict, text: str) -> dict:
    t = text.lower()
    lang = sess["language"]
    first = first_name(sess["lead"]["name"])
    for pat, need in NEEDS.items():
        if re.search(pat, t):
            _add_unique(sess["needs"], [need])
    if re.search(YES, t):
        sess["score"] += 6

    if re.search(HUMAN, t):
        sess["outcome"] = "interested"
        sess["score"] = max(sess["score"], 60)
        return {"reply": _t(lang, "human"), "end": True}
    if re.search(BUSY, t) and sess["stage"] in ("discovery", "pitch"):
        sess["outcome"] = "callback"
        return {"reply": _t(lang, "busy"), "end": True}

    # closing: are they picking a slot?
    if sess["stage"] == "close":
        slot = None if re.search(NO_SLOT, t) else _match_slot(sess, t)
        if slot and slot.get("start_at"):
            svc = _pick_service(conn, sess)
            sess["meeting"] = scheduling.book(conn, sess["lead"]["id"], sess["call_id"], slot["start_at"],
                                              f"Demo: {svc['name']}" if svc else "Discovery call")
            sess["score"] = max(sess["score"], 85)
            sess["outcome"] = "meeting_booked"
            sess["stage"] = "ended"
            return {"reply": _t(lang, "booked", slot=slot["label"], name=first), "end": True}
        if re.search(NO_SLOT, t):
            sess["close_tries"] += 1
            return {"reply": _t(lang, "ask_slot", **_slot_kw(conn, sess, fresh=True))}

    for pat, key, label in OBJECTIONS:
        if re.search(pat, t):
            _add_unique(sess["objections"], [label])
            sess["score"] = max(10, sess["score"] - 2)
            sess["stage"] = "close"
            sess["close_tries"] += 1
            kw = _slot_kw(conn, sess)
            if key == "price":
                svc = _pick_service(conn, sess)
                price = ""
                if svc and svc.get("starting_price"):
                    price = (f"{svc['name']} starts from {svc['starting_price']}." if lang == "english"
                             else f"{svc['name']} {svc['starting_price']} se start hota hai.")
                return {"reply": _t(lang, "price", price=price, **kw).strip()}
            return {"reply": _t(lang, key, **kw)}

    if sess["stage"] == "discovery" and sess["turns"] == 1:  # reply to "do you have two minutes?"
        discovery = _t(lang, "discovery", biz=sess["lead"].get("company") or "yours")
        about = re.search(r"about|baare|kya hai|kaun|who|बारे", t)
        ans = None if about or not re.search(QUESTION, t) else _answer_from_docs(conn, text)
        return {"reply": f"{ans} {discovery}" if ans else discovery}

    if re.search(QUESTION, t):
        ans = _answer_from_docs(conn, text)
        follow = _t(lang, "ask_slot", **_slot_kw(conn, sess)) if sess["stage"] != "discovery" else _t(lang, "more")
        if sess["stage"] != "discovery":
            sess["stage"] = "close"
        return {"reply": f"{ans or _t(lang, 'dontknow')} {follow}"}

    if sess["stage"] == "discovery":
        if not sess["needs"] and sess["turns"] < 3:
            sess["score"] += 4
            return {"reply": _t(lang, "more")}
        svc = _pick_service(conn, sess)
        pitch = (_t(lang, "service", svc=svc["name"], desc=svc["description"]) if svc else
                 f"{sess['lead'].get('service') or 'Our software'} can take this work off your plate.")
        sess["stage"] = "close"
        sess["score"] += 10 + 4 * len(sess["needs"])
        sess["score"] = min(sess["score"], 75)
        return {"reply": _t(lang, "pitch", pitch=pitch, **_slot_kw(conn, sess))}

    # still closing without a clear answer
    sess["close_tries"] += 1
    if sess["close_tries"] >= 4:
        sess["outcome"] = "follow_up"
        return {"reply": _t(lang, "goodbye", name=first), "end": True}
    return {"reply": _t(lang, "ask_slot", **_slot_kw(conn, sess))}


# ---------------- LLM agent ----------------
async def _llm_turn(conn, sess: dict) -> dict | None:
    s = _settings(conn)
    brain = knowledge.get_brain(conn)
    last = sess["history"][-1]["text"]
    slots = _slots(conn, sess)
    system = prompts.system_prompt(
        agent=s["agent_name"], company=s["company_name"], language=sess["language"], lead=sess["lead"],
        brain=brain, snippets=knowledge.search(conn, last, k=3), slots=slots,
    )
    msgs = [{"role": "system", "content": system}] + [
        {"role": "assistant" if h["role"] == "agent" else "user", "content": h["text"]} for h in sess["history"]
    ]
    out = await llm.chat_json(msgs)
    if not out or not isinstance(out.get("reply"), str) or not out["reply"].strip():
        return None
    sess["stage"] = out.get("stage") or sess["stage"]
    try:
        sess["score"] = int(out.get("lead_score", sess["score"]))
    except (TypeError, ValueError):
        pass
    _add_unique(sess["needs"], [str(x) for x in out.get("needs") or []][:6])
    _add_unique(sess["objections"], [str(x) for x in out.get("objections") or []][:6])
    action = out.get("action") or {}
    end = False
    if isinstance(action, dict):
        if action.get("type") == "book_meeting":
            valid = {x["start_at"]: x for x in scheduling.next_slots(conn, count=6)}
            start_at = action.get("start_at")
            if start_at in valid:
                sess["meeting"] = scheduling.book(conn, sess["lead"]["id"], sess["call_id"], start_at,
                                                  sess["lead"].get("service") or "Discovery call")
                sess["outcome"] = "meeting_booked"
                sess["score"] = max(sess["score"], 85)
                end = True
        elif action.get("type") == "end_call":
            reason = action.get("reason")
            sess["outcome"] = {"not_interested": "not_interested", "busy": "callback"}.get(reason, sess.get("outcome") or "follow_up")
            if reason == "not_interested":
                compliance.add_dnc(conn, sess["lead"]["phone"])
            end = True
        elif action.get("type") == "transfer":
            sess["outcome"] = "interested"
            end = True
    return {"reply": out["reply"].strip(), "end": end}


# ---------------- end of call ----------------
OUTCOME_STATUS = {
    "meeting_booked": "meeting", "interested": "interested", "follow_up": "interested",
    "callback": "contacted", "not_interested": "lost", "no_answer": "contacted",
}


def _cost(conn, seconds: int, mode: str) -> float:
    if mode != "phone":
        return 0.0
    rate = float(db.get_setting(conn, "rate_per_min"))
    return round(math.ceil(max(seconds, 1) / 30) * 0.5 * rate, 2)  # 30-second billing blocks


def _summary(sess: dict) -> str:
    lead = sess["lead"]
    parts = [f"{lead['name']} ({lead.get('company') or 'no company'})."]
    if sess["needs"]:
        parts.append("Needs: " + ", ".join(sess["needs"]).lower() + ".")
    if sess["objections"]:
        parts.append("Objections: " + ", ".join(sess["objections"]).lower() + ".")
    if sess["meeting"]:
        parts.append(f"Meeting booked for {sess['meeting']['label']}.")
    return " ".join(parts)


def _followup_text(conn, sess: dict) -> str:
    s = _settings(conn)
    first = first_name(sess["lead"]["name"])
    if sess["meeting"]:
        return (f"Hi {first}, thanks for speaking with {s['agent_name']} from {s['company_name']} today! "
                f"Confirming your meeting on {sess['meeting']['label']}. Reply here if you need to change the time.")
    return (f"Hi {first}, thanks for your time today. As promised, here are the details about "
            f"{sess['lead'].get('service') or s['company_name']}. Happy to set up a short demo whenever it suits you.")


def finish(conn, call_id: int, extra: dict | None = None) -> dict:
    sess = SESSIONS.get(call_id)
    if not sess:
        raise ValueError("Call is not active")
    if sess.get("finished"):
        return public(sess)
    if extra:
        sess.update({k: v for k, v in extra.items() if v is not None})
    sess["ended"] = True
    sess["finished"] = True
    sess["stage"] = "ended"
    outcome = sess.get("outcome") or ("interested" if sess["score"] >= 45 else "follow_up")
    sess["outcome"] = outcome
    seconds = int(sess.get("duration_override") or (time.time() - sess["t0"]))
    db.update(conn, "calls", call_id, {
        "status": "done", "ended_at": db.now_iso(), "duration_sec": seconds, "outcome": outcome,
        "summary": sess.get("summary") or _summary(sess), "cost": _cost(conn, seconds, sess["mode"]),
    })
    _persist(conn, sess)
    lead_update = {"score": max(sess["score"], 0)}
    keep = sess["lead"]["status"] == "won" or (sess["meeting"] and outcome != "meeting_booked")
    if not keep:
        lead_update["status"] = OUTCOME_STATUS.get(outcome, "contacted")
    db.update(conn, "leads", sess["lead"]["id"], lead_update)
    if outcome in ("meeting_booked", "interested", "follow_up", "callback"):
        db.insert(conn, "followups", {
            "lead_id": sess["lead"]["id"], "call_id": call_id, "channel": "whatsapp",
            "body": sess.get("followup_message") or _followup_text(conn, sess), "status": "draft",
            "created_at": db.now_iso(),
        })
    return public(sess)


async def analyze_transcript(conn, call_id: int) -> None:
    """Used after phone calls: the LLM reads the transcript and fills in outcome,
    needs, objections and any meeting the prospect agreed to."""
    sess = SESSIONS.get(call_id)
    if not sess:
        return
    convo = "\n".join(f"{h['role'].upper()}: {h['text']}" for h in sess["history"])
    slots = sess["slots"] or scheduling.next_slots(conn, 2)
    system = prompts.ANALYZE.replace("{slots}", json.dumps(slots))
    out = await llm.chat_json([{"role": "system", "content": system}, {"role": "user", "content": convo}], temperature=0.1)
    extra = {}
    if out:
        _add_unique(sess["needs"], [str(x) for x in out.get("needs") or []])
        _add_unique(sess["objections"], [str(x) for x in out.get("objections") or []])
        try:
            sess["score"] = int(out.get("lead_score", sess["score"]))
        except (TypeError, ValueError):
            pass
        extra = {"outcome": out.get("outcome"), "summary": out.get("summary"), "followup_message": out.get("followup_message")}
        start_at = out.get("meeting_start_at")
        if start_at and start_at in {s["start_at"] for s in slots} and not sess["meeting"]:
            sess["meeting"] = scheduling.book(conn, sess["lead"]["id"], call_id, start_at, sess["lead"].get("service") or "Discovery call")
            extra["outcome"] = "meeting_booked"
        if extra.get("outcome") == "not_interested":
            compliance.add_dnc(conn, sess["lead"]["phone"])
    else:
        for h in sess["history"]:
            if h["role"] == "prospect":
                _offline_signals(sess, h["text"])
    finish(conn, call_id, extra)


def _offline_signals(sess, text):
    t = text.lower()
    for pat, need in NEEDS.items():
        if re.search(pat, t):
            _add_unique(sess["needs"], [need])
    for pat, _, label in OBJECTIONS:
        if re.search(pat, t):
            _add_unique(sess["objections"], [label])
