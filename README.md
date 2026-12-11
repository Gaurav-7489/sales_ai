# VandLabs Sales Buddy

An AI voice salesperson. It reads your company PDFs, calls a prospect, finds their problem, handles objections, books a meeting and hands the lead to your sales team.

The assistant is called **Aria**. She speaks English, Hinglish or Hindi.

![Call screen](docs/screenshots/call.png)

## What it does

| Feature | How |
|---|---|
| Learns your business from PDFs | Upload a brochure, price list or portfolio. Aria pulls out services, prices, ideal customers, objection answers, FAQs and rules. |
| Answers only from your documents | Every answer comes from the uploaded text. If something isn't there, she says the team will confirm it in the meeting. |
| Sales conversation | Discovery, pitch, objections, close. Tracks a lead score, the customer's problems and their worries live. |
| Books meetings | Offers two free slots from your availability, books one and gives a calendar (.ics) file. |
| Follow-ups | Writes a WhatsApp message after each call. You check it and send it. |
| Pipeline and results | Lead statuses, call history with summaries and transcripts, conversion rate, cost per call, top objections and a monthly cost calculator. |
| Safety rules | Says it's an AI and that the call may be recorded. Checks the do-not-call list, calling hours and consent. Anyone who says "not interested" is added to the do-not-call list on the spot. |
| Three ways to call | **Play demo call** (scripted customer), **Talk to Aria** (you are the customer, using your mic or keyboard), **Call phone** (a real call through Twilio or Plivo). |
| **Demo mode** | One switch. It uses a separate demo database, a sample brochure and a pretend phone line, and needs no internet or API keys. Safe for presentations. |

## Run it (2 minutes)

You need Python 3.10 or newer.

**Windows:** double-click `start.bat`

**Mac / Linux:**
```bash
./start.sh
```

Then open **http://localhost:8000** in Chrome or Edge. It starts in Demo mode. Press **Play demo call**.

Manual setup:
```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
.venv/bin/python -m uvicorn backend.app.main:app --port 8000
```

## Going live (your real data)

1. Turn **Demo mode** off. You now use a separate, empty database (`data/sales.db`).
2. **Brain** tab: drop in your real brochure and price PDFs.
3. **Leads** tab: add customers, or upload a CSV (`name, company, phone, business_info, service, language, consent`).
4. Optional, for smarter replies: copy `.env.example` to `.env` and add a free `GROQ_API_KEY`. Restart. The pill at the top changes to "AI brain: Groq". Without a key, Aria uses the offline rule-based brain, which still answers from your PDFs.

### Real phone calls

On your computer, real calls go through **Twilio** or **Plivo**. (For calls from the online version, see the ElevenLabs section below.)

```bash
pip install -r requirements-phone.txt
```
Add to `.env`: `GROQ_API_KEY`, then either the Twilio keys (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`) or the Plivo keys (`PLIVO_AUTH_ID`, `PLIVO_AUTH_TOKEN`, `PLIVO_FROM_NUMBER`). Optionally add `SARVAM_API_KEY` for a natural Hindi voice. If both are set, Twilio is used; add `PHONE_PROVIDER=plivo` to choose Plivo.

The phone company must be able to reach your computer, so open a public tunnel:
```bash
cloudflared tunnel --url http://localhost:8000
```
Put the https address it prints into `PUBLIC_URL`, restart, and **Call phone** turns on.

**Twilio free trial:** it only calls numbers you have verified in the Twilio console (Phone Numbers → Verified Caller IDs), and every call starts with a short Twilio trial message. To call Indian numbers from a US Twilio number, turn on India in Voice → Settings → Geo permissions. If Twilio refuses a call, the dashboard shows Twilio's reason.

### Real phone calls from the online version (ElevenLabs)

The online version can place real calls through an [ElevenLabs agent](https://elevenlabs.io/agents). ElevenLabs runs the whole voice conversation on its own servers, using your Twilio number, so nothing heavy runs on Vercel.

1. In Vercel, Settings, Environment Variables, add: `ELEVENLABS_API_KEY`, `ELEVENLABS_AGENT_ID`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, and `CALL_PASSWORD` (any password you choose: anyone can open the site, so real calls ask for it). Then redeploy.
2. In ElevenLabs, open the agent's Security settings and allow overrides for the system prompt, first message and language. Each call sends the agent its script: your PDF knowledge, the customer's details and your free meeting slots.
3. On the site, add your own customer (sample customers have made-up numbers and can't be called), tick consent, and press **Call phone**.

The app connects your Twilio number to ElevenLabs on the first call (or set `ELEVENLABS_PHONE_NUMBER_ID` to use a number already there). Keep the dashboard open during the call: it shows the transcript live and saves the outcome, meeting and follow-up when the call ends. On a computer, add `PHONE_PROVIDER=elevenlabs` to `.env` to use ElevenLabs there too.

How a phone call works: Twilio or Plivo rings the prospect. When they answer, the phone company streams the audio to `/ws/twilio/{call_id}` or `/ws/plivo/{call_id}`. There, a [Pipecat](https://github.com/pipecat-ai/pipecat) pipeline runs Silero (detects when someone stops talking) → Groq Whisper (speech to text) → Groq LLM → Sarvam or Groq voice → back to the caller, and the caller can interrupt at any time. The transcript appears live on the dashboard. When the call ends, the AI reads the transcript, saves the outcome, books any meeting that was agreed and drafts the follow-up.

> **Legal (India):** promotional calls are regulated by TRAI. Call only people who agreed to be contacted (inbound enquiries, callback requests, existing customers) until you have registered promotional calling. The app enforces consent, the do-not-call list, calling hours, AI disclosure and instant opt-out, but registration is your responsibility.

## Costs

| Part | Cost |
|---|---|
| App, PDF brain, browser voice, Demo mode | ₹0 |
| Groq AI (free tier) | ₹0 to start |
| Plivo number | about ₹200/month |
| Plivo calls | from about ₹0.38/min |
| Twilio (alternative to Plivo) | free trial minutes, then pay per minute |
| Sarvam voice (optional) | pay per use |

The **Results** tab has a calculator for your own numbers.

## Project layout

```
backend/app/
  main.py         API, dashboard files, Twilio / Plivo webhooks
  agent.py        the sales agent (Groq brain + offline brain), scoring, booking, summaries
  prompts.py      the prompts that control how Aria sells   <- edit these to change her style
  knowledge.py    PDF reading, search (BM25), building the "sales brain"
  telephony.py    Twilio / Plivo dialling + Pipecat voice pipeline
  scheduling.py   free slots, booking, calendar files
  compliance.py   do-not-call list, calling hours, consent, opt-out detection
  demo.py         Demo mode sample data and scripted customer
  db.py           SQLite (sales.db for real data, demo.db for Demo mode)
frontend/         dashboard (plain HTML/CSS/JS, no build step)
sample/           sample brochure PDF used in Demo mode
tests/            pytest suite
docs/             agent prompt explained, viva demo script, screenshots
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests cover: reading the PDF into the sales brain, answering from documents, full demo calls in English, Hinglish and Hindi that end with a booked meeting, prices taken from the PDF, opt-out → do-not-call, busy → callback, Demo mode vs real mode for phone calls, calling hours, uploads, CSV import, stats and calendar export.

## Ideas for later

- A Next.js version of the dashboard and multi-user login, if this becomes a product for other businesses.
- Google Calendar sync instead of .ics files.
- WhatsApp Business API to send follow-ups automatically after approval.
- Local Faster-Whisper and Kokoro so phone calls run without any cloud speech services.
