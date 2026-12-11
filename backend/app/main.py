"""FastAPI server: the JSON API, the dashboard files and the Twilio / Plivo webhooks.
Run:  uvicorn backend.app.main:app --reload   (from the project folder)"""
import csv
import hmac
import io
import json
import logging
from collections import Counter
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, compliance, config, db, demo, knowledge, llm, scheduling, telephony

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_app):
    _ensure_demo_data()
    yield


app = FastAPI(title="VandLabs Sales Intelligence", lifespan=lifespan)


_seeded = False


def get_conn():
    global _seeded
    if not _seeded:  # serverless hosts may skip startup hooks, so seed on first use
        _ensure_demo_data()
        _seeded = True
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def _ensure_demo_data() -> None:
    if db.is_demo():
        conn = db.connect(demo=True)
        if not db.rows(conn, "SELECT id FROM leads LIMIT 1"):
            demo.seed(conn)
        conn.close()


# ---------------- status & demo mode ----------------
@app.get("/api/status")
def status(conn=Depends(get_conn)):
    ready, reason = telephony.phone_ready()
    online_calls = telephony.online_calls_ready()
    s = db.all_settings(conn)
    return {
        "demo": db.is_demo(), "integrations": config.integrations(),
        "phone_ready": ready and (online_calls or not db.is_demo()), "online_calls": online_calls,
        "phone_reason": "" if online_calls else reason if config.ON_VERCEL and config.phone_provider() == "elevenlabs"
        else "Demo mode uses a pretend phone line" if db.is_demo() else reason,
        "ai_brain": "groq" if llm.allowed(db.is_demo()) else "offline",
        "company_name": s["company_name"], "agent_name": s["agent_name"], "hosted": config.ON_VERCEL,
    }


class DemoIn(BaseModel):
    on: bool


@app.post("/api/demo")
def set_demo(body: DemoIn):
    if config.ON_VERCEL and not body.on:
        raise HTTPException(400, "The online version is demo only. Run the app on your computer to use real data.")
    db.set_demo(body.on)
    _ensure_demo_data()
    return {"demo": db.is_demo()}


@app.post("/api/demo/reset")
def reset_demo():
    conn = db.connect(demo=True)
    demo.seed(conn)
    conn.close()
    agent.SESSIONS.clear()
    return {"ok": True}


@app.get("/api/demo/script")
def demo_script(language: str = "english"):
    return {"lines": demo.PROSPECT_SCRIPT.get(language, demo.PROSPECT_SCRIPT["english"])}


# ---------------- settings ----------------
@app.get("/api/settings")
def get_settings(conn=Depends(get_conn)):
    return db.all_settings(conn)


@app.put("/api/settings")
def put_settings(body: dict, conn=Depends(get_conn)):
    for k, v in body.items():
        if k in db.DEFAULT_SETTINGS:
            db.set_setting(conn, k, v)
    return db.all_settings(conn)


# ---------------- knowledge ----------------
@app.get("/api/documents")
def list_documents(conn=Depends(get_conn)):
    return db.rows(conn, "SELECT d.*, (SELECT COUNT(*) FROM chunks c WHERE c.doc_id = d.id) AS chunks FROM documents d ORDER BY id DESC")


@app.post("/api/documents")
async def upload_documents(files: list[UploadFile] = File(...), conn=Depends(get_conn)):
    added, errors = [], []
    for f in files:
        try:
            added.append(knowledge.add_document(conn, f.filename or "document.pdf", await f.read()))
        except Exception as exc:
            errors.append({"filename": f.filename, "error": str(exc)})
    brain = await knowledge.build_brain(conn, allow_llm=llm.allowed(db.is_demo())) if added else knowledge.get_brain(conn)
    return {"added": added, "errors": errors, "brain": brain}


@app.delete("/api/documents/{doc_id}")
async def delete_document(doc_id: int, conn=Depends(get_conn)):
    knowledge.delete_document(conn, doc_id)
    return {"brain": await knowledge.build_brain(conn, allow_llm=llm.allowed(db.is_demo()))}


@app.get("/api/brain")
def get_brain(conn=Depends(get_conn)):
    return knowledge.get_brain(conn)


@app.put("/api/brain")
def put_brain(body: dict, conn=Depends(get_conn)):
    return knowledge.save_brain(conn, body)


@app.post("/api/brain/rebuild")
async def rebuild_brain(conn=Depends(get_conn)):
    return await knowledge.build_brain(conn, allow_llm=llm.allowed(db.is_demo()))


@app.get("/api/knowledge/ask")
def ask_knowledge(q: str, conn=Depends(get_conn)):
    return {"answer": agent._answer_from_docs(conn, q), "sources": knowledge.search(conn, q, k=3)}


# ---------------- leads ----------------
class LeadIn(BaseModel):
    name: str
    company: str = ""
    phone: str = ""
    business_info: str = ""
    service: str = ""
    language: str = "english"
    consent: bool = False
    status: str | None = None
    notes: str = ""


@app.get("/api/leads")
def list_leads(conn=Depends(get_conn)):
    leads = db.rows(conn, "SELECT * FROM leads ORDER BY id DESC")
    dnc = {r["phone"] for r in db.rows(conn, "SELECT phone FROM dnc")}
    for lead in leads:
        lead["dnc"] = compliance.normalize_phone(lead["phone"]) in dnc
    return leads


@app.post("/api/leads")
def create_lead(body: LeadIn, conn=Depends(get_conn)):
    data = body.model_dump()
    data["consent"] = int(body.consent)
    data["status"] = body.status or "new"
    data["phone"] = compliance.normalize_phone(body.phone)
    data["created_at"] = db.now_iso()
    return db.row(conn, "SELECT * FROM leads WHERE id = ?", (db.insert(conn, "leads", data),))


@app.put("/api/leads/{lead_id}")
def update_lead(lead_id: int, body: dict, conn=Depends(get_conn)):
    allowed = {k: v for k, v in body.items() if k in LeadIn.model_fields}
    if "consent" in allowed:
        allowed["consent"] = int(bool(allowed["consent"]))
    if "phone" in allowed:
        allowed["phone"] = compliance.normalize_phone(allowed["phone"])
    db.update(conn, "leads", lead_id, allowed)
    return db.row(conn, "SELECT * FROM leads WHERE id = ?", (lead_id,))


@app.delete("/api/leads/{lead_id}")
def delete_lead(lead_id: int, conn=Depends(get_conn)):
    conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
    conn.commit()
    return {"ok": True}


@app.post("/api/leads/import")
async def import_leads(file: UploadFile = File(...), conn=Depends(get_conn)):
    """CSV with columns: name, company, phone, business_info, service, language, consent"""
    text = (await file.read()).decode("utf-8-sig", errors="ignore")
    count = 0
    for r in csv.DictReader(io.StringIO(text)):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        if not r.get("name"):
            continue
        db.insert(conn, "leads", {
            "name": r["name"], "company": r.get("company", ""), "phone": compliance.normalize_phone(r.get("phone", "")),
            "business_info": r.get("business_info", ""), "service": r.get("service", ""),
            "language": r.get("language") or "english", "status": "new",
            "consent": int(r.get("consent", "").lower() in ("1", "yes", "true", "y")), "created_at": db.now_iso(),
        })
        count += 1
    return {"imported": count}


@app.get("/api/leads/{lead_id}/checks")
def lead_checks(lead_id: int, conn=Depends(get_conn)):
    lead = db.row(conn, "SELECT * FROM leads WHERE id = ?", (lead_id,))
    if not lead:
        raise HTTPException(404, "Lead not found")
    return compliance.checks(conn, lead)


# ---------------- calls ----------------
class CallIn(BaseModel):
    lead_id: int
    mode: str = "browser"  # browser | demo | phone
    language: str | None = None
    password: str | None = None  # needed for real calls from the online version


SAMPLE_PHONES = {compliance.normalize_phone(lead[2]) for lead in demo.LEADS}


@app.post("/api/calls")
async def start_call(body: CallIn, conn=Depends(get_conn)):
    lead = db.row(conn, "SELECT * FROM leads WHERE id = ?", (body.lead_id,))
    if not lead:
        raise HTTPException(404, "Lead not found")
    if compliance.is_dnc(conn, lead["phone"]):
        raise HTTPException(400, f"{lead['name']} asked not to be called (do-not-call list).")
    mode = body.mode
    if mode == "phone":
        online = telephony.online_calls_ready()
        if db.is_demo() and not online:
            mode = "demo"
        else:
            ready, reason = telephony.phone_ready()
            if not ready:
                raise HTTPException(400, reason)
            if online:
                if not hmac.compare_digest((body.password or "").encode(), config.CALL_PASSWORD.encode()):
                    raise HTTPException(401, "Wrong call password.")
                if compliance.normalize_phone(lead["phone"]) in SAMPLE_PHONES:
                    raise HTTPException(400, "This sample customer has a made-up number. Add your own customer to place a real call.")
            failed = [c["label"] for c in compliance.checks(conn, lead) if not c["ok"]]
            if failed:
                raise HTTPException(400, "Can't call yet: " + "; ".join(failed))
    sess = agent.start(conn, body.lead_id, mode, body.language)
    if mode == "phone":
        try:
            await telephony.dial(conn, sess["call_id"], lead["phone"])
        except Exception as exc:
            agent.SESSIONS[sess["call_id"]]["outcome"] = "no_answer"
            agent.finish(conn, sess["call_id"])
            name = telephony.PROVIDER_NAMES[config.phone_provider()]
            raise HTTPException(502, f"{name} could not place the call: {exc}")
    return sess


class SayIn(BaseModel):
    text: str


@app.post("/api/calls/{call_id}/say")
async def say(call_id: int, body: SayIn, conn=Depends(get_conn)):
    try:
        return await agent.respond(conn, call_id, body.text)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@app.post("/api/calls/{call_id}/end")
async def end_call(call_id: int, conn=Depends(get_conn)):
    if call_id not in agent.SESSIONS:
        raise HTTPException(404, "Call is not active")
    sess = agent.SESSIONS[call_id]
    if sess.get("provider") == "elevenlabs" and not sess.get("finished"):
        await telephony.end_elevenlabs(conn, call_id)
        return agent.public(sess)
    return agent.finish(conn, call_id)


@app.get("/api/calls/{call_id}")
async def get_call(call_id: int, conn=Depends(get_conn)):
    if call_id in agent.SESSIONS:
        if agent.SESSIONS[call_id].get("provider") == "elevenlabs":
            await telephony.sync_elevenlabs(conn, call_id)
        return agent.public(agent.SESSIONS[call_id])
    c = db.row(conn, "SELECT * FROM calls WHERE id = ?", (call_id,))
    if not c:
        raise HTTPException(404, "Call not found")
    return _call_out(c)


def _call_out(c: dict) -> dict:
    for k in ("needs", "objections", "transcript"):
        c[k] = json.loads(c.get(k) or "[]")
    return c


@app.get("/api/calls")
def list_calls(conn=Depends(get_conn)):
    calls = db.rows(conn, """SELECT c.*, l.name AS lead_name, l.company AS lead_company FROM calls c
                             LEFT JOIN leads l ON l.id = c.lead_id ORDER BY c.id DESC LIMIT 200""")
    return [_call_out(c) for c in calls]


# ---------------- meetings & follow-ups ----------------
@app.get("/api/meetings")
def list_meetings(conn=Depends(get_conn)):
    ms = db.rows(conn, """SELECT m.*, l.name AS lead_name, l.company AS lead_company, l.phone AS lead_phone
                          FROM meetings m LEFT JOIN leads l ON l.id = m.lead_id ORDER BY m.start_at""")
    for m in ms:
        m["label"] = scheduling.label(m["start_at"])
    return ms


@app.put("/api/meetings/{meeting_id}")
def update_meeting(meeting_id: int, body: dict, conn=Depends(get_conn)):
    if body.get("status") in ("scheduled", "done", "cancelled"):
        db.update(conn, "meetings", meeting_id, {"status": body["status"]})
        m = db.row(conn, "SELECT * FROM meetings WHERE id = ?", (meeting_id,))
        if body["status"] == "done" and body.get("won") and m:
            db.update(conn, "leads", m["lead_id"], {"status": "won"})
    return {"ok": True}


@app.get("/api/meetings/{meeting_id}.ics")
def meeting_ics(meeting_id: int, conn=Depends(get_conn)):
    m = db.row(conn, "SELECT * FROM meetings WHERE id = ?", (meeting_id,))
    if not m:
        raise HTTPException(404, "Meeting not found")
    lead = db.row(conn, "SELECT * FROM leads WHERE id = ?", (m["lead_id"],)) or {}
    body = scheduling.ics(m, lead, db.get_setting(conn, "company_name"))
    return Response(body, media_type="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="meeting-{meeting_id}.ics"'})


@app.get("/api/slots")
def slots(conn=Depends(get_conn)):
    return scheduling.next_slots(conn, 6)


@app.get("/api/followups")
def list_followups(conn=Depends(get_conn)):
    return db.rows(conn, """SELECT f.*, l.name AS lead_name, l.phone AS lead_phone FROM followups f
                            LEFT JOIN leads l ON l.id = f.lead_id ORDER BY f.id DESC""")


@app.put("/api/followups/{fid}")
def update_followup(fid: int, body: dict, conn=Depends(get_conn)):
    data = {k: v for k, v in body.items() if k in ("body", "status")}
    db.update(conn, "followups", fid, data)
    return db.row(conn, "SELECT * FROM followups WHERE id = ?", (fid,))


# ---------------- do-not-call ----------------
@app.get("/api/dnc")
def list_dnc(conn=Depends(get_conn)):
    return db.rows(conn, "SELECT * FROM dnc ORDER BY added_at DESC")


@app.post("/api/dnc")
def add_dnc(body: dict, conn=Depends(get_conn)):
    compliance.add_dnc(conn, body.get("phone", ""), body.get("reason") or "Added by hand")
    return list_dnc(conn)


@app.delete("/api/dnc/{phone}")
def remove_dnc(phone: str, conn=Depends(get_conn)):
    conn.execute("DELETE FROM dnc WHERE phone = ?", (compliance.normalize_phone(phone),))
    conn.commit()
    return {"ok": True}


# ---------------- stats ----------------
@app.get("/api/stats")
def stats(conn=Depends(get_conn)):
    calls = [_call_out(c) for c in db.rows(conn, "SELECT * FROM calls WHERE status = 'done'")]
    leads = db.rows(conn, "SELECT status FROM leads")
    outcomes = Counter(c["outcome"] for c in calls)
    connected = [c for c in calls if c["outcome"] != "no_answer"]
    minutes = sum(c["duration_sec"] for c in connected) / 60
    booked = outcomes.get("meeting_booked", 0)
    objections = Counter(o for c in calls for o in c["objections"])
    needs = Counter(n for c in calls for n in c["needs"])
    return {
        "calls": len(calls), "connected": len(connected), "minutes": round(minutes, 1),
        "interested": outcomes.get("interested", 0) + outcomes.get("follow_up", 0) + booked,
        "meetings": db.row(conn, "SELECT COUNT(*) AS n FROM meetings")["n"],
        "conversion": round(100 * booked / len(connected), 1) if connected else 0,
        "cost": round(sum(c["cost"] for c in calls), 2),
        "outcomes": dict(outcomes), "pipeline": dict(Counter(l["status"] for l in leads)),
        "top_objections": objections.most_common(5), "top_needs": needs.most_common(5),
    }


# ---------------- Twilio webhooks ----------------
@app.api_route("/twilio/answer", methods=["GET", "POST"])
def twilio_answer(call_id: int):
    return Response(telephony.twilio_answer_xml(call_id), media_type="application/xml")


@app.api_route("/twilio/status", methods=["GET", "POST"])
def twilio_status(call_id: int, conn=Depends(get_conn)):
    telephony.on_hangup(conn, call_id)
    return PlainTextResponse("ok")


@app.websocket("/ws/twilio/{call_id}")
async def twilio_ws(websocket: WebSocket, call_id: int):
    await websocket.accept()
    await telephony.run_phone_bot(websocket, call_id, provider="twilio")


# ---------------- Plivo webhooks ----------------
@app.api_route("/plivo/answer", methods=["GET", "POST"])
def plivo_answer(call_id: int):
    return Response(telephony.answer_xml(call_id), media_type="application/xml")


@app.api_route("/plivo/hangup", methods=["GET", "POST"])
def plivo_hangup(call_id: int, conn=Depends(get_conn)):
    telephony.on_hangup(conn, call_id)
    return PlainTextResponse("ok")


@app.websocket("/ws/plivo/{call_id}")
async def plivo_ws(websocket: WebSocket, call_id: int):
    await websocket.accept()
    await telephony.run_phone_bot(websocket, call_id)


# ---------------- dashboard ----------------
app.mount("/static", StaticFiles(directory=config.FRONTEND_DIR), name="static")


@app.get("/")
def index(request: Request):
    return FileResponse(config.FRONTEND_DIR / "index.html")
