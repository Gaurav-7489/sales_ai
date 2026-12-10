# How Aria's prompt is built

The real prompt lives in `backend/app/prompts.py`. Edit it there to change how Aria sells.

On every turn the agent builds a system prompt from:

1. **Persona and goal**: "You are Aria, an AI sales assistant calling on behalf of {company}. Goal: understand the business, find one real problem, book a meeting. Do not close the full deal on the phone."
2. **How to talk**: 1–2 short sentences, one question at a time, the chosen language (English / Hinglish / Hindi), warm and never pushy.
3. **Call flow**: discovery → pitch one matching service → handle objections → offer exactly two slots.
4. **Hard rules**: use only facts from the knowledge base, never invent prices, discounts or dates, end at once on opt-out, offer a callback if busy, transfer if they ask for a human. The PDF's own rules are added here too.
5. **Prospect**: name, company, notes about their business, the service to offer.
6. **Company knowledge**: the "sales brain" JSON built from your PDFs (services, prices, ideal customers, objection answers, FAQs).
7. **Relevant extracts**: the 3 document passages that best match what the customer just said (BM25 search), with file name and page.
8. **Available slots**: the next free meeting times from your availability settings.
9. **Output format**:
   - Browser calls: JSON with `reply`, `stage`, `lead_score`, `needs`, `objections` and an `action` (`book_meeting`, `end_call` or `transfer`). The server checks the action before doing anything, so a meeting can only be booked into a slot that is really free.
   - Phone calls: plain spoken text, because it goes straight to the voice engine. After the call, a separate **analysis prompt** reads the transcript and returns the summary, outcome, score, needs, objections, the slot they accepted and a follow-up WhatsApp message.

## Offline brain (Demo mode, or no API key)

`agent.py` also has a rule-based agent that follows the same call flow with the same knowledge base:
- Detects problems ("Excel", "WhatsApp", "missed follow-ups"…) and worries (price, "send details", "already have a system") in English, Hinglish and Hindi.
- Picks the service whose description best matches what the customer said.
- Answers questions with the best-matching sentence from the PDFs, including FAQ answers.
- Understands slot choices such as "first one", "pehla wala", "Friday" or "4 baje".
- Opt-out phrases ("not interested", "call mat karo", "band karo"…) end the call and add the number to the do-not-call list, in both brains.
