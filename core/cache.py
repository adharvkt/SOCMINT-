"""SQLite store: HTTP/API cache, Telegram channel registry, YouTube quota meter."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import DATA_DIR

_DB = DATA_DIR / "store.db"
_lock = threading.Lock()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_DB, timeout=30, check_same_thread=False)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init() -> None:
    with _lock, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, v TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS channels (
                username TEXT PRIMARY KEY, title TEXT, source TEXT,
                first_seen REAL, last_checked REAL, hits INTEGER DEFAULT 0,
                checks INTEGER DEFAULT 0, has_preview INTEGER DEFAULT 1,
                subscribers TEXT DEFAULT '[]', topics TEXT DEFAULT '[]');
            CREATE TABLE IF NOT EXISTS quota (day TEXT PRIMARY KEY, units INTEGER);
            CREATE TABLE IF NOT EXISTS hashes (url TEXT PRIMARY KEY, phash TEXT, path TEXT);
            """
        )


init()


# ------------------------------------------------------------------ cache
def cache_get(key: str, max_age: float | None = None):
    with _lock, _conn() as c:
        row = c.execute("SELECT v, ts FROM cache WHERE k=?", (key,)).fetchone()
    if not row:
        return None
    if max_age is not None and time.time() - row[1] > max_age:
        return None
    return json.loads(row[0])


def cache_set(key: str, value) -> None:
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (key, json.dumps(value, default=str), time.time()))


# ------------------------------------------------------------------ quota (YouTube resets at midnight Pacific)
def _pt_day() -> str:
    return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")


def quota_used() -> int:
    with _lock, _conn() as c:
        row = c.execute("SELECT units FROM quota WHERE day=?", (_pt_day(),)).fetchone()
    return row[0] if row else 0


def quota_add(units: int) -> int:
    day = _pt_day()
    with _lock, _conn() as c:
        c.execute("INSERT INTO quota VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET units = units + ?",
                  (day, units, units))
        return c.execute("SELECT units FROM quota WHERE day=?", (day,)).fetchone()[0]


# ------------------------------------------------------------------ Telegram channel registry
def channel_upsert(username: str, source: str = "", title: str = "", hit: bool | None = None,
                   has_preview: bool | None = None, subscribers: int | None = None, topic: str = "") -> None:
    u = username.lower()
    now = time.time()
    with _lock, _conn() as c:
        row = c.execute("SELECT subscribers, topics FROM channels WHERE username=?", (u,)).fetchone()
        if not row:
            c.execute("INSERT INTO channels(username, title, source, first_seen, last_checked) VALUES (?,?,?,?,?)",
                      (u, title, source, now, 0))
            subs_hist, topics = [], []
        else:
            subs_hist, topics = json.loads(row[0] or "[]"), json.loads(row[1] or "[]")
        if title:
            c.execute("UPDATE channels SET title=? WHERE username=?", (title, u))
        if hit is not None:
            c.execute("UPDATE channels SET checks = checks + 1, hits = hits + ?, last_checked=? WHERE username=?",
                      (1 if hit else 0, now, u))
        if has_preview is not None:
            c.execute("UPDATE channels SET has_preview=? WHERE username=?", (1 if has_preview else 0, u))
        if subscribers is not None:
            subs_hist = (subs_hist + [[now, subscribers]])[-50:]
            c.execute("UPDATE channels SET subscribers=? WHERE username=?", (json.dumps(subs_hist), u))
        if topic and topic.lower() not in topics:
            topics.append(topic.lower())
            c.execute("UPDATE channels SET topics=? WHERE username=?", (json.dumps(topics[-30:]), u))


def channels_for_topic(topic: str, limit: int = 40) -> list[str]:
    """Known channels: first those that matched this topic before, then the most relevant overall."""
    t = topic.lower()
    with _lock, _conn() as c:
        rows = c.execute("SELECT username, topics, hits, checks, has_preview FROM channels").fetchall()
    scored = []
    for u, topics, hits, checks, prev in rows:
        if not prev:
            continue
        score = (10 if t in json.loads(topics or "[]") else 0) + (hits / max(1, checks))
        if score > 0:
            scored.append((score, u))
    return [u for _, u in sorted(scored, reverse=True)[:limit]]


def channel_subscriber_history(username: str) -> list:
    with _lock, _conn() as c:
        row = c.execute("SELECT subscribers FROM channels WHERE username=?", (username.lower(),)).fetchone()
    return json.loads(row[0]) if row and row[0] else []


# ------------------------------------------------------------------ image hashes
def hash_get(url: str):
    with _lock, _conn() as c:
        return c.execute("SELECT phash, path FROM hashes WHERE url=?", (url,)).fetchone()


def hash_set(url: str, phash: str, path: str) -> None:
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO hashes VALUES (?,?,?)", (url, phash, path))


def db_path() -> Path:
    return _DB


def clear() -> int:
    """Delete saved lookups (search results, AI answers). Keeps the Telegram channel list, quota and saved runs."""
    with _lock, _conn() as c:
        n = c.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
        c.execute("DELETE FROM cache")
        c.execute("DELETE FROM hashes")
    return n
