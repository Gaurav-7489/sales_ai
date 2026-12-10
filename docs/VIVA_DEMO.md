# Viva / presentation script (about 6 minutes)

Before you start: run `start.bat` (or `./start.sh`), open http://localhost:8000 in Chrome, and check that the **Demo mode** switch is yellow (on). Go to **Settings → Reset demo data** so everything starts fresh. Turn your laptop volume up: Aria speaks out loud.

Demo mode needs no internet, no API keys and no phone line, so nothing can fail on stage.

## 1. The problem (30 s)
"Small businesses lose leads because nobody calls back fast enough. Hiring callers is expensive. We built an AI salesperson that calls, qualifies the lead and books a meeting for the human team."

## 2. Teach it with a PDF (1 min): Brain tab
- Show `VandLabs_Services_Sample.pdf` in the list.
- Point at **What Aria knows**: services and prices, objection answers, rules. All of it was read from the PDF. Nobody typed it in.
- Under **Ask Aria a question**, type: *Do you provide support after launch?* She answers and shows the page she found it on.
- Optional: drop in any other PDF to show it learning live.

## 3. The sales call (2 min): Call tab
- The customer is **Rajesh Mehta · Mehta Motors**. Language: **Hinglish**.
- Point at the safety checks: AI disclosure, do-not-call list, calling hours, consent.
- Press **Play demo call**. Talk over it:
  - She says she's an AI and that the call is recorded (legal requirement).
  - She asks how they work today. She doesn't pitch straight away.
  - "Problems they have" fills in live: Excel, WhatsApp, missed follow-ups.
  - Price objection: she quotes the price from the PDF and moves to a meeting.
  - She books a slot. Confetti, and the lead score goes to 85.

## 4. Talk to it yourself (1 min)
- Press **Talk to Aria** and play the customer. Try: *"I'm busy, call me later"* → she offers a callback and ends politely.
- Start again and say *"Not interested"* → she apologises and the number goes onto the do-not-call list (show it in **Leads**).
- No mic? Type in the box instead.

## 5. After the call (1 min)
- **Meetings**: the booked meeting, the **Add to calendar** button, and a WhatsApp message Aria wrote that waits for approval.
- **Results**: pipeline, top objections, call history with summaries and full transcripts, and the cost calculator (₹0.38/min).

## 6. How it works (30 s)
Browser or phone → speech to text (Whisper) → AI brain (Groq LLM with the PDF knowledge, or the offline brain) → text to speech (Sarvam/Kokoro) → back to the caller. Real calls go through Plivo, with Pipecat handling interruptions and turn-taking.

## Likely questions
- **Is it legal?** It only calls people who agreed to be contacted, it says it's an AI, keeps a do-not-call list, respects calling hours and stops the moment someone opts out. Promotional calling at scale needs TRAI registration.
- **What if it doesn't know something?** It answers only from the uploaded documents, otherwise it says the team will confirm it. It never invents prices.
- **Cost?** About ₹0.38 per minute of phone time plus ₹200/month for the number. The AI can run on free tiers.
- **Why book a meeting instead of selling on the phone?** Software deals need trust. The AI's job is to qualify and book, and humans close.
