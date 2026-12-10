"""Real phone calls: Twilio or Plivo dials the prospect and streams the audio to
a Pipecat pipeline (Groq Whisper → Groq LLM → Sarvam/Groq voice) over a websocket.

Needs: requirements-phone.txt, GROQ_API_KEY, TWILIO_* or PLIVO_* keys and
PUBLIC_URL (a public https address for this server, e.g. from cloudflared).
"""
import asyncio
import logging
from xml.sax.saxutils import escape

import httpx

from . import agent, config, db, knowledge, prompts, scheduling

log = logging.getLogger("sales_ai.phone")
_WRAP_UPS: set = set()  # keeps end-of-call tasks alive until they finish


PROVIDER_NAMES = {"twilio": "Twilio", "plivo": "Plivo"}
PROVIDER_KEYS = {
    "twilio": "TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_NUMBER",
    "plivo": "PLIVO_AUTH_ID / PLIVO_AUTH_TOKEN / PLIVO_FROM_NUMBER",
}


def phone_ready() -> tuple[bool, str]:
    i = config.integrations()
    provider = config.phone_provider()
    missing = [n for n, ok in ((PROVIDER_KEYS[provider], i[provider]),
                               ("PUBLIC_URL", i["public_url"]), ("GROQ_API_KEY", i["groq"])) if not ok]
    if missing:
        return False, "Add to .env: " + ", ".join(missing)
    try:
        import pipecat  # noqa: F401
    except ImportError:
        return False, "Install phone packages: pip install -r requirements-phone.txt"
    return True, ""


async def dial(conn, call_id: int, to_number: str) -> str:
    """Ask the phone company to place the call. It then fetches /<provider>/answer."""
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

