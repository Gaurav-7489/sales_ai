import os
import tempfile
from datetime import datetime

import pytest

os.environ["SALES_AI_DATA_DIR"] = tempfile.mkdtemp()
os.environ["GROQ_API_KEY"] = ""  # tests must never touch the network

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import compliance, db, demo, knowledge  # noqa: E402
from backend.app.main import app  # noqa: E402


@pytest.fixture()
def client():
    with TestClient(app) as c:
        c.post("/api/demo", json={"on": True})
        c.post("/api/demo/reset")
        yield c


def test_pdf_becomes_sales_brain():
    conn = db.connect(demo=True)
    demo.seed(conn)
    brain = knowledge.get_brain(conn)
    names = [s["name"] for s in brain["services"]]
    assert "Automotive Intelligence" in names and "Website development" in names
    auto = next(s for s in brain["services"] if s["name"] == "Automotive Intelligence")
    assert "WhatsApp built in" in auto["description"]  # wrapped PDF line was joined
    assert auto["starting_price"] == "Rs 60,000"
    assert any("Excel" in o["objection"] for o in brain["objection_answers"])
    assert any("support" in f["q"].lower() for f in brain["faqs"])
    assert any("AI assistant" in g for g in brain["guardrails"])


def test_search_answers_from_documents(client):
    r = client.get("/api/knowledge/ask", params={"q": "Do you provide support after launch?"}).json()
    assert "3 months of free support" in r["answer"]
    assert r["sources"][0]["filename"].endswith(".pdf")


@pytest.mark.parametrize("language", ["english", "hinglish", "hindi"])
def test_demo_call_books_a_meeting(client, language):
    lead = client.get("/api/leads").json()[-1]  # Rajesh Mehta, Mehta Motors
    call = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "demo", "language": language}).json()
    assert "AI" in call["transcript"][0]["text"]  # AI disclosure in the very first line
    for line in client.get("/api/demo/script", params={"language": language}).json()["lines"]:
        call = client.post(f"/api/calls/{call['call_id']}/say", json={"text": line}).json()
    assert call["ended"] and call["outcome"] == "meeting_booked", call["transcript"]
    assert call["meeting"] and call["score"] >= 80
    assert "Price" in call["objections"]
    assert call["needs"]
    meetings = client.get("/api/meetings").json()
    assert any(m["call_id"] == call["call_id"] for m in meetings)
    assert any(f["call_id"] == call["call_id"] for f in client.get("/api/followups").json())
    leads = {l["id"]: l for l in client.get("/api/leads").json()}
    assert leads[lead["id"]]["status"] == "meeting"


def test_price_answer_uses_pdf_price(client):
    lead = client.post("/api/leads", json={"name": "Test Person", "company": "Test Motors", "phone": "9811111111",
                                           "service": "Automotive Intelligence", "consent": True}).json()
    call = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "browser"}).json()
    client.post(f"/api/calls/{call['call_id']}/say", json={"text": "yes"})
    r = client.post(f"/api/calls/{call['call_id']}/say", json={"text": "What is the price?"}).json()
    assert "Rs 60,000" in r["transcript"][-1]["text"]


def test_price_follows_the_service_the_customer_asks_about(client):
    lead = client.post("/api/leads", json={"name": "Test Person", "company": "Test Motors", "phone": "9811111112",
                                           "service": "Automotive Intelligence", "consent": True}).json()
    cid = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "browser"}).json()["call_id"]
    r = client.post(f"/api/calls/{cid}/say", json={"text": "Hi, what does a website cost?"}).json()
    assert "Website development" in r["transcript"][-1]["text"] and "Rs 25,000" in r["transcript"][-1]["text"]
    r = client.post(f"/api/calls/{cid}/say", json={"text": "my business is small, how much?"}).json()
    assert "Rs 25,000" in r["transcript"][-1]["text"]  # still talking about the website
    r = client.post(f"/api/calls/{cid}/say", json={"text": "ok the first one"}).json()
    assert r["meeting"]["topic"] == "Demo: Website development"


def test_opt_out_ends_call_and_blocks_number(client):
    lead = client.post("/api/leads", json={"name": "No Thanks", "phone": "9822222222", "consent": True}).json()
    call = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "browser"}).json()
    r = client.post(f"/api/calls/{call['call_id']}/say", json={"text": "I'm not interested, don't call again"}).json()
    assert r["ended"] and r["outcome"] == "not_interested"
    again = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "browser"})
    assert again.status_code == 400 and "do-not-call" in again.json()["detail"]


def test_busy_prospect_gets_callback(client):
    lead = client.post("/api/leads", json={"name": "Busy Bee", "phone": "9833333333"}).json()
    call = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "browser"}).json()
    r = client.post(f"/api/calls/{call['call_id']}/say", json={"text": "I'm busy right now, call me later"}).json()
    assert r["ended"] and r["outcome"] == "callback"


def test_phone_mode_in_demo_is_simulated(client):
    lead = client.get("/api/leads").json()[-1]
    r = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone"})
    assert r.status_code == 200


def test_real_mode_phone_needs_keys(client):
    client.post("/api/demo", json={"on": False})
    try:
        lead = client.post("/api/leads", json={"name": "Real Lead", "phone": "9844444444", "consent": True}).json()
        r = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone"})
        assert r.status_code == 400 and "PLIVO" in r.json()["detail"]
        assert client.get("/api/status").json()["demo"] is False
    finally:
        client.post("/api/demo", json={"on": True})


def test_calling_hours():
    conn = db.connect(demo=True)
    assert compliance.within_hours(conn, datetime(2026, 1, 5, 10, 0, tzinfo=compliance.IST))
    assert not compliance.within_hours(conn, datetime(2026, 1, 5, 22, 0, tzinfo=compliance.IST))


def test_upload_pdf_and_stats(client):
    with open(demo.SAMPLE_PDF, "rb") as f:
        r = client.post("/api/documents", files=[("files", ("brochure.pdf", f, "application/pdf"))]).json()
    assert r["added"][0]["pages"] == 2 and r["brain"]["services"]
    bad = client.post("/api/documents", files=[("files", ("x.docx", b"hello", "application/octet-stream"))]).json()
    assert bad["errors"]
    s = client.get("/api/stats").json()
    assert s["calls"] >= 5 and s["meetings"] >= 1
    assert client.get("/api/meetings/1.ics").text.startswith("BEGIN:VCALENDAR")


def test_csv_import(client):
    csv_text = "name,company,phone,consent\nAsha,Asha Stores,9855555555,yes\n"
    r = client.post("/api/leads/import", files=[("file", ("leads.csv", csv_text, "text/csv"))]).json()
    assert r["imported"] == 1


def test_titles_in_names():
    from backend.app.agent import first_name
    assert first_name("Dr. Anita Rao") == "Dr. Anita"
    assert first_name("Rajesh Mehta") == "Rajesh"


def test_hosted_is_demo_only(client, monkeypatch):
    from backend.app import config
    monkeypatch.setattr(config, "ON_VERCEL", True)
    assert client.get("/api/status").json()["hosted"] is True
    assert client.post("/api/demo", json={"on": False}).status_code == 400
    assert db.is_demo()


def test_online_version_uses_groq_for_live_calls(client, monkeypatch):
    from backend.app import config, llm
    calls = []

    async def fake_groq(messages, **kw):
        calls.append(messages)
        return {"reply": "Hello from Groq", "stage": "discovery", "lead_score": 30, "needs": [], "objections": []}

    monkeypatch.setattr(config, "GROQ_API_KEY", "test-key")
    monkeypatch.setattr(llm, "chat_json", fake_groq)
    lead_id = next(l["id"] for l in client.get("/api/leads").json() if not l["dnc"])

    # On a computer, Demo mode stays offline even with a key
    assert client.get("/api/status").json()["ai_brain"] == "offline"
    cid = client.post("/api/calls", json={"lead_id": lead_id, "mode": "browser"}).json()["call_id"]
    assert client.post(f"/api/calls/{cid}/say", json={"text": "yes tell me"}).json()["brain"] == "offline"

    # Online: typed / spoken calls use Groq, the scripted demo call does not
    monkeypatch.setattr(config, "ON_VERCEL", True)
    assert client.get("/api/status").json()["ai_brain"] == "groq"
    cid = client.post("/api/calls", json={"lead_id": lead_id, "mode": "browser"}).json()["call_id"]
    r = client.post(f"/api/calls/{cid}/say", json={"text": "yes tell me"}).json()
    assert r["brain"] == "groq" and r["transcript"][-1]["text"] == "Hello from Groq"
    cid = client.post("/api/calls", json={"lead_id": lead_id, "mode": "demo"}).json()["call_id"]
    assert client.post(f"/api/calls/{cid}/say", json={"text": "yes tell me"}).json()["brain"] == "offline"
    assert len(calls) == 1

    # If Groq fails, the call carries on with the offline brain
    async def broken(messages, **kw):
        return None
    monkeypatch.setattr(llm, "chat_json", broken)
    cid = client.post("/api/calls", json={"lead_id": lead_id, "mode": "browser"}).json()["call_id"]
    assert client.post(f"/api/calls/{cid}/say", json={"text": "yes tell me"}).json()["brain"] == "offline"


@pytest.fixture()
def twilio_keys(monkeypatch):
    from backend.app import config
    monkeypatch.setattr(config, "TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "secret")
    monkeypatch.setattr(config, "TWILIO_FROM_NUMBER", "+17372508034")
    monkeypatch.setattr(config, "PUBLIC_URL", "https://abc.trycloudflare.com")
    monkeypatch.setattr(config, "GROQ_API_KEY", "test-key")
    return config


def _fake_twilio(monkeypatch, status=201, body=None):
    import httpx
    from backend.app import telephony
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(status, json=body or {"sid": "CA999"})

    real = httpx.AsyncClient
    monkeypatch.setattr(telephony.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(telephony, "phone_ready", lambda: (True, ""))  # pretend the phone packages are installed
    return sent


def test_twilio_is_chosen_and_explained(client, twilio_keys, monkeypatch):
    from backend.app import telephony
    assert twilio_keys.phone_provider() == "twilio"
    assert client.get("/api/status").json()["integrations"]["phone_provider"] == "twilio"
    monkeypatch.setattr(twilio_keys, "TWILIO_FROM_NUMBER", "")
    assert twilio_keys.phone_provider() == "plivo"  # Twilio needs all three keys
    monkeypatch.setattr(twilio_keys, "TWILIO_FROM_NUMBER", "+17372508034")
    monkeypatch.setenv("PHONE_PROVIDER", "plivo")
    assert twilio_keys.phone_provider() == "plivo"
    monkeypatch.delenv("PHONE_PROVIDER")
    ok, reason = telephony.phone_ready()
    assert ok or "requirements-phone" in reason  # keys are complete; only the packages may be missing


def test_twilio_call_is_placed(client, twilio_keys, monkeypatch):
    from urllib.parse import parse_qs
    sent = _fake_twilio(monkeypatch)
    client.post("/api/demo", json={"on": False})
    try:
        lead = client.post("/api/leads", json={"name": "Phone Lead", "phone": "8580434365", "consent": True}).json()
        from backend.app import compliance
        monkeypatch.setattr(compliance, "within_hours", lambda conn, now=None: True)
        r = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone"})
        assert r.status_code == 200, r.text
        call_id = r.json()["call_id"]
        req = sent[0]
        assert str(req.url) == "https://api.twilio.com/2010-04-01/Accounts/AC123/Calls.json"
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        assert form["To"] == "+918580434365" and form["From"] == "+17372508034"
        assert form["Url"] == f"https://abc.trycloudflare.com/twilio/answer?call_id={call_id}"
        assert form["StatusCallback"] == f"https://abc.trycloudflare.com/twilio/status?call_id={call_id}"

        xml = client.post(f"/twilio/answer?call_id={call_id}").text
        assert f'<Stream url="wss://abc.trycloudflare.com/ws/twilio/{call_id}"/>' in xml and "<Connect>" in xml

        # nobody picked up: Twilio's status callback closes the call as "no answer"
        assert client.post(f"/twilio/status?call_id={call_id}", data={"CallStatus": "no-answer"}).text == "ok"
        assert client.get(f"/api/calls/{call_id}").json()["outcome"] == "no_answer"
    finally:
        client.post("/api/demo", json={"on": True})


def test_twilio_refusal_is_shown(client, twilio_keys, monkeypatch):
    _fake_twilio(monkeypatch, status=400, body={"message": "The number +918580434365 is unverified."})
    client.post("/api/demo", json={"on": False})
    try:
        lead = client.post("/api/leads", json={"name": "Phone Lead", "phone": "8580434365", "consent": True}).json()
        from backend.app import compliance
        monkeypatch.setattr(compliance, "within_hours", lambda conn, now=None: True)
        r = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone"})
        assert r.status_code == 502
        assert r.json()["detail"] == "Twilio could not place the call: The number +918580434365 is unverified."
    finally:
        client.post("/api/demo", json={"on": True})


@pytest.fixture()
def online_calls(monkeypatch):
    """The online version with ElevenLabs set up, talking to a fake ElevenLabs."""
    import httpx
    from backend.app import compliance, config, telephony
    for k, v in {"ON_VERCEL": True, "ELEVENLABS_API_KEY": "el-key", "ELEVENLABS_AGENT_ID": "agent_1",
                 "ELEVENLABS_PHONE_NUMBER_ID": "", "TWILIO_ACCOUNT_SID": "AC123", "TWILIO_AUTH_TOKEN": "secret",
                 "TWILIO_FROM_NUMBER": "+17372508034", "CALL_PASSWORD": "open-sesame", "GROQ_API_KEY": ""}.items():
        monkeypatch.setattr(config, k, v)
    monkeypatch.setattr(compliance, "within_hours", lambda conn, now=None: True)
    telephony._EL_NUMBER.clear()
    fake = {"requests": [], "status": "in-progress", "transcript": []}

    def handler(request):
        fake["requests"].append(request)
        path = request.url.path
        if path.endswith("/phone-numbers") and request.method == "GET":
            return httpx.Response(200, json=[])
        if path.endswith("/phone-numbers"):
            return httpx.Response(200, json={"phone_number_id": "pn_1"})
        if path.endswith("/twilio/outbound-call"):
            return httpx.Response(200, json={"success": True, "message": "ok", "conversation_id": "conv_1", "callSid": "CA1"})
        if path.endswith("/conversations/conv_1"):
            return httpx.Response(200, json={"status": fake["status"], "transcript": fake["transcript"],
                                             "metadata": {"call_duration_secs": 42}})
        return httpx.Response(404, json={"detail": "unknown"})

    real = httpx.AsyncClient
    monkeypatch.setattr(telephony.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return fake


def _poll(client, call_id):
    from backend.app import agent
    agent.SESSIONS[call_id]["el_synced_at"] = 0  # skip the 2.5 s pause between ElevenLabs reads
    return client.get(f"/api/calls/{call_id}").json()


def test_online_call_needs_password_and_a_real_customer(client, online_calls, monkeypatch):
    from backend.app import config
    status = client.get("/api/status").json()
    assert status["online_calls"] is True and status["phone_ready"] is True
    sample = next(l for l in client.get("/api/leads").json() if not l["dnc"])
    lead = client.post("/api/leads", json={"name": "Me", "phone": "8580434365", "consent": True}).json()
    r = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone", "password": "wrong"})
    assert r.status_code == 401
    r = client.post("/api/calls", json={"lead_id": sample["id"], "mode": "phone", "password": "open-sesame"})
    assert r.status_code == 400 and "made-up number" in r.json()["detail"]
    assert online_calls["requests"] == []  # nothing was dialled
    # without a call password the online version stays a demo
    monkeypatch.setattr(config, "CALL_PASSWORD", "")
    assert client.get("/api/status").json()["online_calls"] is False
    from backend.app import agent
    cid = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone"}).json()["call_id"]
    assert agent.SESSIONS[cid]["mode"] == "demo" and online_calls["requests"] == []


def test_online_call_through_elevenlabs(client, online_calls):
    import json as _json
    lead = client.post("/api/leads", json={"name": "Gaurav Test", "company": "Test Cafe", "phone": "8580434365",
                                           "service": "Website development", "consent": True}).json()
    r = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone", "password": "open-sesame"})
    assert r.status_code == 200, r.text
    call_id = r.json()["call_id"]
    opening = r.json()["transcript"][0]["text"]

    imported = _json.loads(online_calls["requests"][1].content)
    assert imported == {"provider": "twilio", "phone_number": "+17372508034", "label": "Sales Buddy line",
                        "sid": "AC123", "token": "secret"}
    sent = online_calls["requests"][2]
    assert sent.headers["xi-api-key"] == "el-key"
    body = _json.loads(sent.content)
    assert body["agent_id"] == "agent_1" and body["agent_phone_number_id"] == "pn_1" and body["to_number"] == "+918580434365"
    agent_override = body["conversation_initiation_client_data"]["conversation_config_override"]["agent"]
    assert agent_override["first_message"] == opening and agent_override["language"] == "en"
    assert "Rs 25,000" in agent_override["prompt"]["prompt"] and "Gaurav Test" in agent_override["prompt"]["prompt"]

    # while the call runs, the dashboard sees the transcript
    online_calls["transcript"] = [{"role": "agent", "message": opening}, {"role": "user", "message": "Haan, website chahiye"},
                                  {"role": "agent", "message": None}]
    live = _poll(client, call_id)
    assert not live["ended"] and live["transcript"][-1] == {"role": "prospect", "text": "Haan, website chahiye"}

    # when ElevenLabs says the call is over, the outcome is saved
    online_calls["status"] = "done"
    done = _poll(client, call_id)
    assert done["ended"]
    row = next(c for c in client.get("/api/calls").json() if c["id"] == call_id)
    assert row["status"] == "done" and row["duration_sec"] == 42 and row["provider_call_id"] == "conv_1"
    assert len(row["transcript"]) == 2


def test_online_call_not_answered(client, online_calls):
    lead = client.post("/api/leads", json={"name": "Me", "phone": "8580434365", "consent": True}).json()
    call_id = client.post("/api/calls", json={"lead_id": lead["id"], "mode": "phone", "password": "open-sesame"}).json()["call_id"]
    online_calls["status"] = "failed"
    assert _poll(client, call_id)["outcome"] == "no_answer"
