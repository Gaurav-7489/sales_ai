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
