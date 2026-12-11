"""Real phone calls, in one of two ways:

* On a computer: Twilio or Plivo dials the prospect and streams the audio to a
  Pipecat pipeline (Groq Whisper → Groq LLM → Sarvam/Groq voice) over a websocket.
  Needs requirements-phone.txt, GROQ_API_KEY, TWILIO_* or PLIVO_* keys and PUBLIC_URL.
* Online (or PHONE_PROVIDER=elevenlabs): an ElevenLabs agent places the call from
  your Twilio number and runs the whole conversation on ElevenLabs' servers. The app
  sends it the sales script for this customer, follows the transcript while the
  dashboard is open, then saves the outcome. Needs ELEVENLABS_* and TWILIO_* keys.
"""
import asyncio
import logging
import time
from xml.sax.saxutils import escape

import httpx

from . import agent, compliance, config, db, knowledge, prompts, scheduling

log = logging.getLogger("sales_ai.phone")
_WRAP_UPS: set = set()  # keeps end-of-call tasks alive until they finish


PROVIDER_NAMES = {"twilio": "Twilio", "plivo": "Plivo", "elevenlabs": "ElevenLabs"}
PROVIDER_KEYS = {
    "twilio": "TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_NUMBER",
    "plivo": "PLIVO_AUTH_ID / PLIVO_AUTH_TOKEN / PLIVO_FROM_NUMBER",
}


def phone_ready() -> tuple[bool, str]:
    i = config.integrations()
    provider = config.phone_provider()
    if provider == "elevenlabs":
        return _elevenlabs_ready(i)
    missing = [n for n, ok in ((PROVIDER_KEYS[provider], i[provider]),
                               ("PUBLIC_URL", i["public_url"]), ("GROQ_API_KEY", i["groq"])) if not ok]
    if missing:
        return False, "Add to .env: " + ", ".join(missing)
    try:
        import pipecat  # noqa: F401
    except ImportError:
        return False, "Install phone packages: pip install -r requirements-phone.txt"
    return True, ""


def online_calls_ready() -> bool:
    """The online version places real calls only through ElevenLabs, behind CALL_PASSWORD."""
    return config.ON_VERCEL and config.phone_provider() == "elevenlabs" and phone_ready()[0]


async def dial(conn, call_id: int, to_number: str) -> str:
    """Ask the phone company to place the call. It then fetches /<provider>/answer."""
    if config.phone_provider() == "elevenlabs":
        return await _dial_elevenlabs(conn, call_id, to_number)
    if config.phone_provider() == "twilio":
        return await _dial_twilio(conn, call_id, to_number)
    url = f"https://api.plivo.com/v1/Account/{config.PLIVO_AUTH_ID}/Call/"
    payload = {
        "from": config.PLIVO_FROM_NUMBER.lstrip("+"),
        "to": to_number.lstrip("+"),
        "answer_url": f"{config.PUBLIC_URL}/plivo/answer?call_id={call_id}",
        "answer_method": "POST",
        "hangup_url": f"{config.PUBLIC_URL}/plivo/hangup?call_id={call_id}",
        "hangup_method": "POST",
        "time_limit": 600,
        "ring_timeout": 30,
    }
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(url, json=payload, auth=(config.PLIVO_AUTH_ID, config.PLIVO_AUTH_TOKEN))
        r.raise_for_status()
        uuid = r.json().get("request_uuid", "")
    db.update(conn, "calls", call_id, {"provider_call_id": str(uuid)})
    return str(uuid)


async def _dial_twilio(conn, call_id: int, to_number: str) -> str:
    sid = config.TWILIO_ACCOUNT_SID
    payload = {
        "To": "+" + to_number.lstrip("+"),
        "From": "+" + config.TWILIO_FROM_NUMBER.lstrip("+"),
        "Url": f"{config.PUBLIC_URL}/twilio/answer?call_id={call_id}",
        "Method": "POST",
        "StatusCallback": f"{config.PUBLIC_URL}/twilio/status?call_id={call_id}",
        "StatusCallbackMethod": "POST",
        "StatusCallbackEvent": "completed",
        "Timeout": "30",
        "TimeLimit": "600",
    }
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json",
                              data=payload, auth=(sid, config.TWILIO_AUTH_TOKEN))
        if r.status_code >= 400:  # Twilio explains the problem, e.g. an unverified number on a trial account
            raise RuntimeError(r.json().get("message") or r.text)
        call_sid = r.json().get("sid", "")
    db.update(conn, "calls", call_id, {"provider_call_id": str(call_sid)})
    return str(call_sid)


def _ws_base() -> str:
    return config.PUBLIC_URL.replace("https://", "wss://").replace("http://", "ws://")


def twilio_answer_xml(call_id: int) -> str:
    stream = escape(f"{_ws_base()}/ws/twilio/{call_id}", {'"': "&quot;"})
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<Response>\n'
        f'  <Connect><Stream url="{stream}"/></Connect>\n</Response>'
    )


def answer_xml(call_id: int) -> str:
    stream = escape(f"{_ws_base()}/ws/plivo/{call_id}")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<Response>\n'
        '  <Stream keepCallAlive="true" bidirectional="true" contentType="audio/x-mulaw;rate=8000">'
        f"{stream}</Stream>\n</Response>"
    )


async def run_phone_bot(websocket, call_id: int, provider: str = "plivo") -> None:
    """One Pipecat pipeline per answered call."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.frames.frames import EndFrame, LLMRunFrame, LLMTextFrame, LLMFullResponseEndFrame, TranscriptionFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.runner import PipelineRunner
    from pipecat.pipeline.task import PipelineParams, PipelineTask
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
    from pipecat.runner.utils import parse_telephony_websocket
    from pipecat.services.groq.llm import GroqLLMService
    from pipecat.services.groq.stt import GroqSTTService
    from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport

    conn = db.connect()
    sess = agent.SESSIONS.get(call_id)
    if not sess:
        await websocket.close()
        return
    _, call_data = await parse_telephony_websocket(websocket)
    if provider == "twilio":
        from pipecat.serializers.twilio import TwilioFrameSerializer

        serializer = TwilioFrameSerializer(
            stream_sid=call_data["stream_id"], call_sid=call_data["call_id"],
            account_sid=config.TWILIO_ACCOUNT_SID, auth_token=config.TWILIO_AUTH_TOKEN,
        )
    else:
        from pipecat.serializers.plivo import PlivoFrameSerializer

        serializer = PlivoFrameSerializer(
            stream_id=call_data["stream_id"], call_id=call_data["call_id"],
            auth_id=config.PLIVO_AUTH_ID, auth_token=config.PLIVO_AUTH_TOKEN,
        )
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False, serializer=serializer
        ),
    )

    s = db.all_settings(conn)
    lead = sess["lead"]
    sess["slots"] = scheduling.next_slots(conn, 2)
    system = prompts.system_prompt(
        agent=s["agent_name"], company=s["company_name"], language=sess["language"], lead=lead,
        brain=knowledge.get_brain(conn), snippets=knowledge.search(conn, lead.get("service", "") + " " + lead.get("business_info", ""), k=3),
        slots=sess["slots"], phone=True,
    )
    stt = GroqSTTService(api_key=config.GROQ_API_KEY)
    llm_svc = GroqLLMService(api_key=config.GROQ_API_KEY, settings=GroqLLMService.Settings(model=config.GROQ_MODEL))
    tts = _make_tts(sess["language"])

    opening = sess["history"][0]["text"]
    context = LLMContext([
        {"role": "system", "content": system},
        {"role": "system", "content": f'Start the call by saying exactly: "{opening}"'},
    ])
    aggregators = LLMContextAggregatorPair(context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()))

    class Recorder(FrameProcessor):
        """Copies what both sides say into the live transcript on the dashboard."""

        def __init__(self):
            super().__init__()
            self._buf = ""

        async def process_frame(self, frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, TranscriptionFrame) and frame.text.strip():
                sess["history"].append({"role": "prospect", "text": frame.text.strip()})
                agent._offline_signals(sess, frame.text)
                agent._persist(conn, sess)
            elif isinstance(frame, LLMTextFrame):
                self._buf += frame.text
            elif isinstance(frame, LLMFullResponseEndFrame) and self._buf.strip():
                text = self._buf.strip()
                self._buf = ""
                if not (len(sess["history"]) == 1 and text == opening):
                    sess["history"].append({"role": "agent", "text": text})
                    agent._persist(conn, sess)
            await self.push_frame(frame, direction)

    recorder_in, recorder_out = Recorder(), Recorder()
    pipeline = Pipeline([
        transport.input(), stt, recorder_in, aggregators.user(), llm_svc, recorder_out, tts,
        transport.output(), aggregators.assistant(),
    ])
    task = PipelineTask(pipeline, params=PipelineParams(audio_in_sample_rate=8000, audio_out_sample_rate=8000))

    @transport.event_handler("on_client_connected")
    async def _connected(_transport, _ws):
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(_transport, _ws):
        await task.queue_frames([EndFrame()])

    try:
        await PipelineRunner(handle_sigint=False).run(task)
    finally:
        # Always save the outcome, even when a hang-up cancels the pipeline.
        wrap_up = asyncio.ensure_future(agent.analyze_transcript(conn, call_id))
        _WRAP_UPS.add(wrap_up)
        wrap_up.add_done_callback(_WRAP_UPS.discard)
        await asyncio.shield(wrap_up)


def _make_tts(language: str):
    if config.SARVAM_API_KEY:
        from pipecat.services.sarvam.tts import SarvamTTSService
        from pipecat.transcriptions.language import Language

        lang = Language.HI_IN if language in ("hindi", "hinglish") else Language.EN_IN
        return SarvamTTSService(api_key=config.SARVAM_API_KEY, settings=SarvamTTSService.Settings(language=lang))
    from pipecat.services.groq.tts import GroqTTSService

    return GroqTTSService(api_key=config.GROQ_API_KEY)


def on_hangup(conn, call_id: int) -> None:
    """Hangup callback (Twilio or Plivo): if nobody answered, close the call record."""
    sess = agent.SESSIONS.get(call_id)
    if sess and not sess.get("finished") and len(sess["history"]) <= 1:
        sess["outcome"] = "no_answer"
        sess["duration_override"] = 0
        agent.finish(conn, call_id)



# ---------------- ElevenLabs (the agent runs the call on ElevenLabs' servers) ----------------
EL_API = "https://api.elevenlabs.io/v1/convai"
_EL_NUMBER: dict = {}  # cached ElevenLabs id of the Twilio number


def _elevenlabs_ready(i: dict) -> tuple[bool, str]:
    missing = []
    if not i["elevenlabs"]:
        missing.append("ELEVENLABS_API_KEY / ELEVENLABS_AGENT_ID")
    if not (config.ELEVENLABS_PHONE_NUMBER_ID or i["twilio"]):
        missing.append("TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_NUMBER")
    if config.ON_VERCEL and not config.CALL_PASSWORD:
        missing.append("CALL_PASSWORD")
    if missing:
        where = "Vercel (Settings, Environment Variables), then redeploy" if config.ON_VERCEL else ".env"
        return False, f"Add to {where}: " + ", ".join(missing)
    return True, ""


def _el_headers() -> dict:
    return {"xi-api-key": config.ELEVENLABS_API_KEY}


def _el_check(r) -> None:
    """Raise with ElevenLabs' own explanation when a request fails."""
    if r.status_code < 400:
        return
    try:
        detail = r.json().get("detail", r.text)
    except ValueError:
        detail = r.text
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("status") or str(detail)
    elif isinstance(detail, list):
        detail = "; ".join(str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail)
    raise RuntimeError(f"{detail} (HTTP {r.status_code})")


async def _el_phone_number_id(client) -> str:
    """The ElevenLabs id of the number to call from: ELEVENLABS_PHONE_NUMBER_ID, or the
    Twilio number already connected in ElevenLabs, or the Twilio number imported now."""
    if config.ELEVENLABS_PHONE_NUMBER_ID:
        return config.ELEVENLABS_PHONE_NUMBER_ID
    want = compliance.normalize_phone(config.TWILIO_FROM_NUMBER)
    if _EL_NUMBER.get(want):
        return _EL_NUMBER[want]
    r = await client.get(f"{EL_API}/phone-numbers", headers=_el_headers())
    _el_check(r)
    data = r.json()
    for n in data if isinstance(data, list) else data.get("phone_numbers", []):
        if compliance.normalize_phone(n.get("phone_number", "")) == want and n.get("phone_number_id"):
            _EL_NUMBER[want] = n["phone_number_id"]
            return _EL_NUMBER[want]
    r = await client.post(f"{EL_API}/phone-numbers", headers=_el_headers(), json={
        "provider": "twilio", "phone_number": want, "label": "Sales Buddy line",
        "sid": config.TWILIO_ACCOUNT_SID, "token": config.TWILIO_AUTH_TOKEN,
    })
    _el_check(r)
    _EL_NUMBER[want] = r.json()["phone_number_id"]
    return _EL_NUMBER[want]


async def _dial_elevenlabs(conn, call_id: int, to_number: str) -> str:
    sess = agent.SESSIONS[call_id]
    s = db.all_settings(conn)
    lead = sess["lead"]
    sess["slots"] = scheduling.next_slots(conn, 2)
    script = prompts.system_prompt(
        agent=s["agent_name"], company=s["company_name"], language=sess["language"], lead=lead,
        brain=knowledge.get_brain(conn),
        snippets=knowledge.search(conn, lead.get("service", "") + " " + lead.get("business_info", ""), k=3),
        slots=sess["slots"], phone=True,
    )
    async with httpx.AsyncClient(timeout=30) as client:
        body = {
            "agent_id": config.ELEVENLABS_AGENT_ID,
            "agent_phone_number_id": await _el_phone_number_id(client),
            "to_number": "+" + to_number.lstrip("+"),
            "conversation_initiation_client_data": {"conversation_config_override": {"agent": {
                "prompt": {"prompt": script},
                "first_message": sess["history"][0]["text"],
                "language": "en" if sess["language"] == "english" else "hi",
            }}},
        }
        r = await client.post(f"{EL_API}/twilio/outbound-call", headers=_el_headers(), json=body)
    _el_check(r)
    data = r.json()
    if data.get("success") is False or not data.get("conversation_id"):
        raise RuntimeError(data.get("message") or "ElevenLabs did not start the call")
    sess.update(provider="elevenlabs", el_conversation_id=data["conversation_id"], el_call_sid=data.get("callSid"))
    db.update(conn, "calls", call_id, {"provider_call_id": data["conversation_id"]})
    return data["conversation_id"]


async def sync_elevenlabs(conn, call_id: int, force: bool = False) -> None:
    """Copy the live transcript from ElevenLabs; once the call is over, save the outcome.
    Called while the dashboard follows the call, so it needs no background worker."""
    sess = agent.SESSIONS.get(call_id)
    if not sess or sess.get("finished") or not sess.get("el_conversation_id"):
        return
    if not force and time.time() - sess.get("el_synced_at", 0) < 2.5:
        return
    sess["el_synced_at"] = time.time()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{EL_API}/conversations/{sess['el_conversation_id']}", headers=_el_headers())
        if r.status_code == 404:  # not created yet: the phone is still ringing
            return
        _el_check(r)
        data = r.json()
    except Exception as exc:  # keep the call going; the next poll tries again
        log.warning("Could not read the ElevenLabs conversation: %s", exc)
        return
    turns = [
        {"role": "agent" if t.get("role") == "agent" else "prospect", "text": t["message"].strip()}
        for t in data.get("transcript") or [] if (t.get("message") or "").strip()
    ]
    if turns:
        sess["history"] = turns
        agent._persist(conn, sess)
    if data.get("status") in ("done", "failed"):
        await _el_wrap_up(conn, call_id, data)


async def _el_wrap_up(conn, call_id: int, data: dict) -> None:
    sess = agent.SESSIONS[call_id]
    if sess.get("finished"):
        return
    sess["duration_override"] = int((data.get("metadata") or {}).get("call_duration_secs") or 0)
    if not any(h["role"] == "prospect" for h in sess["history"]):
        sess["outcome"] = "no_answer"
        agent.finish(conn, call_id)
    else:
        await agent.analyze_transcript(conn, call_id)


async def end_elevenlabs(conn, call_id: int) -> None:
    """End button: hang up through Twilio, then save what was said."""
    sess = agent.SESSIONS[call_id]
    sid = sess.get("el_call_sid")
    if sid and config.TWILIO_ACCOUNT_SID and config.TWILIO_AUTH_TOKEN:
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                await client.post(
                    f"https://api.twilio.com/2010-04-01/Accounts/{config.TWILIO_ACCOUNT_SID}/Calls/{sid}.json",
                    data={"Status": "completed"}, auth=(config.TWILIO_ACCOUNT_SID, config.TWILIO_AUTH_TOKEN),
                )
        except Exception as exc:
            log.warning("Could not hang up the Twilio call: %s", exc)
    await sync_elevenlabs(conn, call_id, force=True)
    if not sess.get("finished"):
        await _el_wrap_up(conn, call_id, {})
