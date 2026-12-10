"""SQLite storage.

Two separate database files are used:
  * sales.db – your real leads, calls and documents
  * demo.db  – sample data used by Demo mode, so a presentation never
               touches (or depends on) real data.
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    company TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    business_info TEXT DEFAULT '',
    service TEXT DEFAULT '',
    language TEXT DEFAULT 'english',
    status TEXT DEFAULT 'new',
    score INTEGER DEFAULT 0,
    consent INTEGER DEFAULT 0,
    notes TEXT DEFAULT '',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER,
    mode TEXT,
    status TEXT DEFAULT 'live',
    started_at TEXT,
    ended_at TEXT,
    duration_sec INTEGER DEFAULT 0,
    outcome TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    score INTEGER DEFAULT 0,
    needs TEXT DEFAULT '[]',
    objections TEXT DEFAULT '[]',
    transcript TEXT DEFAULT '[]',
    cost REAL DEFAULT 0,
    provider_call_id TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER,
    call_id INTEGER,
    start_at TEXT,
    duration_min INTEGER DEFAULT 30,
    topic TEXT DEFAULT '',
    status TEXT DEFAULT 'scheduled'
);
CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER,
    call_id INTEGER,
    channel TEXT DEFAULT 'whatsapp',
    body TEXT,
    status TEXT DEFAULT 'draft',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT,
    pages INTEGER DEFAULT 0,
    chars INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER,
    page INTEGER,
    text TEXT
);
CREATE TABLE IF NOT EXISTS dnc (
    phone TEXT PRIMARY KEY,
    reason TEXT,
    added_at TEXT
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

DEFAULT_SETTINGS = {
    "company_name": "VandLabs",
    "agent_name": "Aria",
    "default_language": "english",
    "call_start_hour": 9,
    "call_end_hour": 21,
    "rate_per_min": 0.38,
    "availability": {"days": [0, 1, 2, 3, 4], "times": ["11:00", "16:00"], "duration_min": 30},
}

_MODE_FILE = "mode.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_demo() -> bool:
    if config.ON_VERCEL:
        return True  # hosted copy has no permanent storage, so it is a demo only
    f = Path(config.DATA_DIR) / _MODE_FILE
    if not f.exists():
        return True  # first run starts in demo mode so the app is never empty
    try:
        return bool(json.loads(f.read_text())["demo"])
    except Exception:
        return True


def set_demo(flag: bool) -> None:
    Path(config.DATA_DIR).mkdir(parents=True, exist_ok=True)
    (Path(config.DATA_DIR) / _MODE_FILE).write_text(json.dumps({"demo": flag}))


def db_path(demo: bool | None = None) -> Path:
    demo = is_demo() if demo is None else demo
    return Path(config.DATA_DIR) / ("demo.db" if demo else "sales.db")


def connect(demo: bool | None = None) -> sqlite3.Connection:
    path = db_path(demo)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def rows(conn, sql: str, args=()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def row(conn, sql: str, args=()) -> dict | None:
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def insert(conn, table: str, data: dict) -> int:
    cols = ", ".join(data)
    marks = ", ".join("?" for _ in data)
    cur = conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(data.values()))
    conn.commit()
    return cur.lastrowid


def update(conn, table: str, row_id: int, data: dict) -> None:
    if not data:
        return
    sets = ", ".join(f"{k} = ?" for k in data)
    conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*data.values(), row_id))
    conn.commit()


def get_setting(conn, key: str):
    r = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    if r is None:
        return DEFAULT_SETTINGS.get(key)
    return json.loads(r["value"])


def set_setting(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )
    conn.commit()


def all_settings(conn) -> dict:
    return {k: get_setting(conn, k) for k in DEFAULT_SETTINGS}


def wipe(conn) -> None:
    for t in ("leads", "calls", "meetings", "followups", "documents", "chunks", "dnc", "kv"):
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM sqlite_sequence")
    conn.commit()
