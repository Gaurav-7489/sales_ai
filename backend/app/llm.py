"""Tiny Groq client (OpenAI-compatible API). Returns None on any failure so
callers can fall back to the offline agent."""
import json
import logging

import httpx

from . import config

log = logging.getLogger("sales_ai.llm")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def available() -> bool:
    return bool(config.GROQ_API_KEY)


def allowed(demo: bool) -> bool:
    """Whether to use Groq. Demo mode on a computer stays offline so a presentation
    never depends on the internet; the online version (always in Demo mode) uses it."""
    return available() and (not demo or config.ON_VERCEL)


async def chat_json(messages: list[dict], temperature: float = 0.4, max_tokens: int = 600) -> dict | None:
    if not available():
        return None
    payload = {
        "model": config.GROQ_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            r = await client.post(
                GROQ_URL, json=payload, headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}
            )
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
            return json.loads(content)
    except Exception as exc:  # network, quota, bad JSON…
        log.warning("Groq call failed, using offline agent: %s", exc)
        return None
