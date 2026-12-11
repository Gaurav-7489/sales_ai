"""Settings read from environment variables (and an optional .env file)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# On Vercel only /tmp is writable, and it is wiped when the function restarts.
ON_VERCEL = bool(os.getenv("VERCEL"))
DATA_DIR = Path(os.getenv("SALES_AI_DATA_DIR") or ("/tmp/sales_ai" if ON_VERCEL else ROOT / "data"))
FRONTEND_DIR = ROOT / "frontend"
SAMPLE_DIR = ROOT / "sample"


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


GROQ_API_KEY = env("GROQ_API_KEY")
GROQ_MODEL = env("GROQ_MODEL", "llama-3.3-70b-versatile")
SARVAM_API_KEY = env("SARVAM_API_KEY")
PLIVO_AUTH_ID = env("PLIVO_AUTH_ID")
PLIVO_AUTH_TOKEN = env("PLIVO_AUTH_TOKEN")
PLIVO_FROM_NUMBER = env("PLIVO_FROM_NUMBER")
PUBLIC_URL = env("PUBLIC_URL").rstrip("/")  # e.g. https://abcd.ngrok-free.app
TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN")
TWILIO_FROM_NUMBER = env("TWILIO_FROM_NUMBER")
# ElevenLabs runs the whole voice conversation on its own servers (used online)
ELEVENLABS_API_KEY = env("ELEVENLABS_API_KEY")
ELEVENLABS_AGENT_ID = env("ELEVENLABS_AGENT_ID")
ELEVENLABS_PHONE_NUMBER_ID = env("ELEVENLABS_PHONE_NUMBER_ID")  # optional: found or imported from TWILIO_*
# Password for placing real calls from the online version (anyone can open the site)
CALL_PASSWORD = env("CALL_PASSWORD")


def phone_provider() -> str:
    """Who places real calls: PHONE_PROVIDER in .env; otherwise ElevenLabs online,
    and on a computer Twilio when its keys are set, otherwise Plivo."""
    chosen = env("PHONE_PROVIDER").lower()
    if chosen in ("twilio", "plivo", "elevenlabs"):
        return chosen
    if ON_VERCEL and ELEVENLABS_API_KEY and ELEVENLABS_AGENT_ID:
        return "elevenlabs"
    return "twilio" if TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER else "plivo"


def integrations() -> dict:
    """Which outside services are configured (never returns the secrets)."""
    return {
        "groq": bool(GROQ_API_KEY),
        "sarvam": bool(SARVAM_API_KEY),
        "plivo": bool(PLIVO_AUTH_ID and PLIVO_AUTH_TOKEN and PLIVO_FROM_NUMBER),
        "twilio": bool(TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER),
        "elevenlabs": bool(ELEVENLABS_API_KEY and ELEVENLABS_AGENT_ID),
        "call_password": bool(CALL_PASSWORD),
        "phone_provider": phone_provider(),
        "public_url": bool(PUBLIC_URL),
    }
