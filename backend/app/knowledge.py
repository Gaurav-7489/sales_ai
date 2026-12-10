"""Reads uploaded PDFs, splits them into searchable chunks and builds the
agent's "sales brain" (services, pricing rules, objection answers…)."""
import io
import json
import math
import re
from collections import Counter

from pypdf import PdfReader

from . import db, llm

CHUNK_CHARS = 700
_WORD = re.compile(r"[a-zA-Z0-9ऀ-ॿ₹]+")
_STOP = set(
    "a an the and or of to in on for with is are be by we our you your it this that as at from can do does "
    "will what how which who about have has i me my us they them their kya hai ka ki ke ko se".split()
)

EMPTY_BRAIN = {
    "company": "",
    "summary": "",
    "services": [],
    "ideal_customers": [],
    "pricing_rules": [],
    "objection_answers": [],
    "guardrails": [
        "Always say you are an AI assistant at the start of the call.",
        "Never invent prices, discounts or delivery dates that are not in the documents.",
        "If the person is not interested, thank them and end the call immediately.",
    ],
    "faqs": [],
}


# ---------- reading files ----------
def extract_pages(filename: str, data: bytes) -> list[str]:
    name = filename.lower()
    if name.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(data))
        return [(p.extract_text() or "") for p in reader.pages]
    if name.endswith((".txt", ".md")):
        return [data.decode("utf-8", errors="ignore")]
    raise ValueError("Only PDF, TXT or MD files are supported")


def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[A-Z•\-\d])", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 1 > size and cur:
            chunks.append(cur.strip())
            cur = ""
        cur += p + "\n"
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


def add_document(conn, filename: str, data: bytes) -> dict:
    pages = extract_pages(filename, data)
    total = sum(len(p) for p in pages)
    if total < 20:
        raise ValueError("No readable text found. Scanned PDFs need OCR first.")
    doc_id = db.insert(conn, "documents", {"filename": filename, "pages": len(pages), "chars": total, "created_at": db.now_iso()})
    count = 0
    for i, page in enumerate(pages, start=1):
        for c in chunk_text(page):
            db.insert(conn, "chunks", {"doc_id": doc_id, "page": i, "text": c})
            count += 1
    return {"id": doc_id, "filename": filename, "pages": len(pages), "chunks": count}


def delete_document(conn, doc_id: int) -> None:
    conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
    conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    conn.commit()


def all_text(conn, limit: int = 14000) -> str:
    out = []
    for r in db.rows(conn, "SELECT text FROM chunks ORDER BY doc_id, id"):
        out.append(r["text"])
    return "\n\n".join(out)[:limit]


# ---------- search (BM25) ----------
def _tokens(text: str) -> list[str]:
    return [w for w in (t.lower() for t in _WORD.findall(text)) if w not in _STOP and len(w) > 1]


def search(conn, query: str, k: int = 3) -> list[dict]:
    docs = db.rows(
        conn,
        "SELECT c.id, c.text, c.page, d.filename FROM chunks c JOIN documents d ON d.id = c.doc_id",
    )
    q = _tokens(query)
    if not docs or not q:
        return []
    toks = [_tokens(d["text"]) for d in docs]
    avg = sum(len(t) for t in toks) / len(toks) or 1
    df = Counter(w for t in toks for w in set(t))
    n = len(docs)
    scored = []
    for d, t in zip(docs, toks):
        tf = Counter(t)
        s = 0.0
        for w in q:
            if w not in tf:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(t) / avg))
        if s > 0:
            scored.append((s, d))
    scored.sort(key=lambda x: -x[0])
    return [{**d, "score": round(s, 2)} for s, d in scored[:k]]


# ---------- sales brain ----------
def get_brain(conn) -> dict:
    brain = db.get_setting(conn, "brain")
    return brain if isinstance(brain, dict) else dict(EMPTY_BRAIN)


def save_brain(conn, brain: dict) -> dict:
    merged = {**EMPTY_BRAIN, **{k: v for k, v in brain.items() if k in EMPTY_BRAIN}}
    db.set_setting(conn, "brain", merged)
    return merged


BRAIN_PROMPT = """You read a company's sales documents and turn them into a sales playbook for a phone agent.
Return ONLY JSON with exactly these keys:
{"company": str, "summary": str (2 sentences),
 "services": [{"name": str, "description": str (1 sentence), "ideal_for": str, "starting_price": str or ""}],
 "ideal_customers": [str], "pricing_rules": [str],
 "objection_answers": [{"objection": str, "answer": str}],
 "guardrails": [str], "faqs": [{"q": str, "a": str}]}
Use only facts that appear in the documents. Leave a field empty rather than guessing. Keep prices exactly as written."""


async def build_brain(conn, allow_llm: bool = True) -> dict:
    text = all_text(conn)
    if not text:
        return save_brain(conn, dict(EMPTY_BRAIN))
    brain = None
    if allow_llm and llm.available():
        brain = await llm.chat_json(
            [{"role": "system", "content": BRAIN_PROMPT}, {"role": "user", "content": text}],
            temperature=0.1,
            max_tokens=1800,
        )
    if not brain:
        brain = heuristic_brain(text)
    if not brain.get("guardrails"):
        brain["guardrails"] = EMPTY_BRAIN["guardrails"]
    return save_brain(conn, brain)


def _section(lines: list[str], *keywords: str) -> list[str]:
    """Lines under a heading that contains one of the keywords, until the next heading."""
    out, inside = [], False
    for ln in lines:
        is_heading = len(ln) < 50 and not ln.endswith(".") and (ln.isupper() or ln.istitle() or ln.endswith(":"))
        if is_heading and not ln.startswith(("-", "•", "*")):
            low = ln.lower()
            inside = any(k in low for k in keywords)
            continue
        if inside:
            out.append(ln)
    return out


def _bullet(ln: str) -> str:
    return re.sub(r"^[\-•*\d.)\s]+", "", ln).strip()


def heuristic_brain(text: str) -> dict:
    """Offline extraction used when no AI key is set. Works best with
    documents that use headings like 'Services', 'Pricing', 'FAQ'."""
    lines = []
    for ln in (x.strip() for x in text.splitlines()):
        if not ln:
            continue
        # re-join a bullet that the PDF wrapped onto the next line
        if lines and lines[-1].startswith(("-", "•", "*")) and not lines[-1].endswith((".", "!", "?", ":")) \
                and ln[:1].islower():
            lines[-1] += " " + ln
        else:
            lines.append(ln)
    brain = json.loads(json.dumps(EMPTY_BRAIN))
    prose = [ln for ln in lines[:12] if ln.endswith((".", "!", "?")) and not ln.startswith(("-", "•", "*"))]
    first = re.split(r"(?<=[.!?])\s+", " ".join(prose))
    brain["summary"] = " ".join(first[:2])[:300]
    m = re.search(r"\b([A-Z][A-Za-z]+(?:\s?Labs|\s?Tech|\s?Solutions|\s?Technologies)?)\b", lines[0]) if lines else None
    brain["company"] = m.group(1) if m else ""

    # services: "Name: description" or "Name - description" lines in a services section
    for ln in _section(lines, "service", "solution", "product", "what we do"):
        item = _bullet(ln)
        parts = re.split(r"\s[–—-]\s|:\s", item, maxsplit=1)
        if len(parts) == 2 and len(parts[0]) < 45:
            name, desc = parts
            price = re.search(r"((?:Rs\.?|₹|INR)\s?[\d,]+(?:\s?(?:/|per)\s?\w+)?)", desc)
            brain["services"].append(
                {"name": name.strip(), "description": desc.strip(), "ideal_for": "", "starting_price": price.group(1) if price else ""}
            )
    for ln in _section(lines, "pricing", "price", "cost"):
        brain["pricing_rules"].append(_bullet(ln))
    # attach prices like "Website development: from Rs 25,000"
    for rule in brain["pricing_rules"]:
        for s in brain["services"]:
            if s["name"].lower() in rule.lower() and not s["starting_price"]:
                p = re.search(r"((?:Rs\.?|₹|INR)\s?[\d,]+)", rule)
                if p:
                    s["starting_price"] = p.group(1)
    for ln in _section(lines, "ideal", "who we help", "industries", "clients"):
        brain["ideal_customers"].append(_bullet(ln))
    # objection answers: 'If they say "X" - answer'
    for ln in _section(lines, "objection"):
        item = _bullet(ln)
        parts = re.split(r"\s[–—-]\s|:\s", item, maxsplit=1)
        if len(parts) == 2:
            brain["objection_answers"].append({"objection": parts[0].strip(' "“”'), "answer": parts[1].strip()})
    # FAQ: Q: / A: pairs
    q = None
    for ln in lines:
        if re.match(r"^(Q|Question)[:.]", ln, re.I):
            q = re.sub(r"^(Q|Question)[:.]\s*", "", ln, flags=re.I)
        elif q and re.match(r"^(A|Answer)[:.]", ln, re.I):
            brain["faqs"].append({"q": q, "a": re.sub(r"^(A|Answer)[:.]\s*", "", ln, flags=re.I)})
            q = None
    rules = [_bullet(ln) for ln in _section(lines, "rule", "guardrail", "never", "do not")]
    if rules:
        brain["guardrails"] = rules
    return brain
