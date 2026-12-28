"""HSE AI's own database (data/hse/hse.db): workers, their faces, group photos and the PPE result per person.

Separate from the attendance portal's database: nothing here is read or written by Rehnuma, and the HSE
module never writes to the portal's tables.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from app.config import DATA_DIR

ROOT = DATA_DIR / "hse"
PHOTOS = ROOT / "photos"
WORKER_PHOTOS = ROOT / "workers"
for _d in (ROOT, PHOTOS, WORKER_PHOTOS):
    _d.mkdir(parents=True, exist_ok=True)
DB_PATH = ROOT / "hse.db"
ITEMS = ("helmet", "safety_jacket", "blue_shirt", "safety_shoes")
ITEM_NAMES = {"helmet": "Helmet", "safety_jacket": "Safety jacket", "blue_shirt": "Blue shirt",
              "safety_shoes": "Safety shoes"}

_lock = threading.RLock()
_db = sqlite3.connect(str(DB_PATH), check_same_thread=False, isolation_level=None)
_db.row_factory = sqlite3.Row
_db.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS workers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, employee_id TEXT, phone TEXT,
    photo TEXT, created TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ux_workers_emp ON workers(employee_id) WHERE employee_id IS NOT NULL
    AND employee_id != '';
CREATE TABLE IF NOT EXISTS embeddings(id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL, vec BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS photos(id INTEGER PRIMARY KEY, source TEXT NOT NULL, file TEXT NOT NULL,
    msg_id TEXT UNIQUE, sender TEXT, caption TEXT, names TEXT, group_name TEXT, taken_at TEXT,
    received_at TEXT, status TEXT NOT NULL DEFAULT 'queued', error TEXT, width INTEGER, height INTEGER);
CREATE INDEX IF NOT EXISTS ix_photos_status ON photos(status);
CREATE INDEX IF NOT EXISTS ix_photos_taken ON photos(taken_at);
CREATE TABLE IF NOT EXISTS people(id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL, idx INTEGER NOT NULL,
    box TEXT NOT NULL, face TEXT, worker_id INTEGER, face_score REAL,
    helmet INTEGER, safety_jacket INTEGER, blue_shirt INTEGER, safety_shoes INTEGER,
    l_helmet INTEGER, l_safety_jacket INTEGER, l_blue_shirt INTEGER, l_safety_shoes INTEGER,
    l_worker_id INTEGER, reviewed_at TEXT, not_a_person INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_people_photo ON people(photo_id);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
""")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def q(sql: str, args=()) -> list[sqlite3.Row]:
    with _lock:
        return _db.execute(sql, args).fetchall()


def one(sql: str, args=()):
    with _lock:
        return _db.execute(sql, args).fetchone()


def run(sql: str, args=()) -> int:
    with _lock:
        cur = _db.execute(sql, args)
        return cur.lastrowid


def many(sql: str, rows) -> None:
    with _lock:
        _db.executemany(sql, rows)


def setting(key: str, default=None):
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(row["value"]) if row else default


def set_setting(key: str, value) -> None:
    run("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))


def photo_path(name: str) -> Path:
    return PHOTOS / name
