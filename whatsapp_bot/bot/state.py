"""Persistent state: message de-duplication, image replay protection, per-sender rate limit."""
from __future__ import annotations

import sqlite3
import threading
import time


class StateStore:
    def __init__(self, path):
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        self._db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY, phone TEXT, ts REAL, status TEXT);
            CREATE TABLE IF NOT EXISTS images(sha256 TEXT PRIMARY KEY, phone TEXT, ts REAL);
            CREATE INDEX IF NOT EXISTS ix_messages_phone_ts ON messages(phone, ts);
            CREATE TABLE IF NOT EXISTS challenges(phone TEXT PRIMARY KEY, turns INTEGER, ts REAL);
            CREATE TABLE IF NOT EXISTS locations(phone TEXT PRIMARY KEY, lat REAL, lon REAL, ts REAL);
            CREATE TABLE IF NOT EXISTS contacts(phone TEXT PRIMARY KEY, ts REAL);
            CREATE TABLE IF NOT EXISTS convo(phone TEXT PRIMARY KEY, topic TEXT, ts REAL,
                                             followups INTEGER DEFAULT 0, follow_ts REAL);
            CREATE TABLE IF NOT EXISTS app_sent(key TEXT PRIMARY KEY, ts REAL);
            CREATE TABLE IF NOT EXISTS wa_contacts(phone TEXT PRIMARY KEY, name TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS saved_contacts(phone TEXT PRIMARY KEY, name TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS names(phone TEXT PRIMARY KEY, name TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS employee_ids(phone TEXT PRIMARY KEY, emp_id TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS group_msgs(chat TEXT, id TEXT, ts REAL, from_me INTEGER,
                                                  PRIMARY KEY(chat, id));
            """
        )

    def claim_message(self, msg_id: str) -> bool:
        """Atomically claim a message id. False if it was already seen."""
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO messages(id, phone, ts, status) VALUES(?, '', ?, 'claimed')",
                (msg_id, time.time()))
            return cur.rowcount == 1

    def assign(self, msg_id: str, phone: str) -> None:
        self.finish_message(msg_id, phone, 'processing')

    def finish_message(self, msg_id: str, phone: str, status: str) -> None:
        with self._lock:
            self._db.execute("UPDATE messages SET phone=?, status=? WHERE id=?", (phone, status, msg_id))

    # Messages the bot turned away itself, without any face check (wrong kind, expired challenge,
    # too old, forwarded, ...). They cost nothing, so they do not use up the sender's hourly limit.
    FREE_STATUSES = ("claimed", "processing", "rate_limited", "liveness_required", "no_challenge", "stale",
                     "forwarded", "too_long", "too_large", "video_not_needed", "invalid_image", "unauthorized",
                     "download_failed", "replay", "api_error", "api_auth", "location_required")

    def recent_checks(self, phone: str, window_s: int = 3600) -> list[float]:
        """Times of this sender's photos/videos that were really checked in the last window_s seconds."""
        marks = ",".join("?" * len(self.FREE_STATUSES))
        with self._lock:
            rows = self._db.execute(
                f"SELECT ts FROM messages WHERE phone=? AND ts>? AND status NOT IN ({marks}) ORDER BY ts",
                (phone, time.time() - window_s, *self.FREE_STATUSES)).fetchall()
        return [r[0] for r in rows]

    def recent_count(self, phone: str, window_s: int = 3600) -> int:
        return len(self.recent_checks(phone, window_s))

    def image_seen(self, sha256: str) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM images WHERE sha256=?", (sha256,)).fetchone() is not None

    def remember_image(self, sha256: str, phone: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO images VALUES(?,?,?)", (sha256, phone, time.time()))

    # ---- liveness challenge: how many head turns this employee must show
    def set_challenge(self, phone: str, turns: int) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO challenges VALUES(?,?,?)", (phone, turns, time.time()))

    def challenge(self, phone: str, max_age_s: int) -> int | None:
        with self._lock:
            row = self._db.execute("SELECT turns, ts FROM challenges WHERE phone=?", (phone,)).fetchone()
        return row[0] if row and time.time() - row[1] <= max_age_s else None

    def clear_challenge(self, phone: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM challenges WHERE phone=?", (phone,))

    # ---- last location shared in the chat
    def set_location(self, phone: str, lat: float, lon: float, ts: float | None = None) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO locations VALUES(?,?,?,?)", (phone, lat, lon, ts or time.time()))

    def location(self, phone: str, max_age_s: int) -> tuple[float, float] | None:
        with self._lock:
            row = self._db.execute("SELECT lat, lon, ts FROM locations WHERE phone=?", (phone,)).fetchone()
        return (row[0], row[1]) if row and time.time() - row[2] <= max_age_s else None

    # ---- when an employee last wrote to the bot (reminders go only to recent contacts)
    def app_sent(self, key: str) -> bool:
        """A ConnectsPlus reminder (key "<day>:<round>:<phone>") was sent already."""
        with self._lock:
            return self._db.execute("SELECT 1 FROM app_sent WHERE key=?", (key,)).fetchone() is not None

    def mark_app_sent(self, key: str, ts: float | None = None) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO app_sent VALUES(?,?)", (key, ts or time.time()))

    def touch(self, phone: str, ts: float | None = None) -> None:
        if phone:
            with self._lock:
                self._db.execute("INSERT OR REPLACE INTO contacts VALUES(?,?)", (phone, ts or time.time()))

    def save_wa_contact(self, phone: str, name: str, ts: float) -> None:
        """A private chat found in WhatsApp when the QR code was scanned, where the person wrote to the bot:
        their number and name. They count as having written (touch)."""
        if not phone:
            return
        with self._lock:
            self._db.execute("INSERT INTO wa_contacts VALUES(?,?,?) ON CONFLICT(phone) DO UPDATE SET "
                             "name=COALESCE(NULLIF(excluded.name,''), wa_contacts.name), ts=MAX(ts, excluded.ts)",
                             (phone, name or "", ts))
            row = self._db.execute("SELECT ts FROM contacts WHERE phone=?", (phone,)).fetchone()
            if row is None or (row[0] or 0) < ts:
                self._db.execute("INSERT OR REPLACE INTO contacts VALUES(?,?)", (phone, ts))

    def set_name(self, phone: str, name: str) -> None:
        """The name someone told the bot ("I am Adnan Aslam", "call me Sheryar"): used to address them."""
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO names VALUES(?,?,?)", (phone, name, time.time()))

    def told_name(self, phone: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT name FROM names WHERE phone=?", (phone,)).fetchone()
        return row[0] if row else None

    def set_employee_id(self, phone: str, emp_id: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO employee_ids VALUES(?,?,?)", (phone, emp_id, time.time()))

    def told_id(self, phone: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT emp_id FROM employee_ids WHERE phone=?", (phone,)).fetchone()
        return row[0] if row else None

    def saved_contact(self, phone: str) -> str | None:
        """The name this number is saved under in the bot phone's contacts (None: not saved)."""
        with self._lock:
            row = self._db.execute("SELECT name FROM saved_contacts WHERE phone=?", (phone,)).fetchone()
        return row[0] if row else None

    def replace_saved_contacts(self, contacts: dict[str, str]) -> None:
        """The bot phone's saved contacts {phone: name}, replacing the last list (a deleted contact is dropped)."""
        now = time.time()
        with self._lock:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM saved_contacts")
            self._db.executemany("INSERT OR REPLACE INTO saved_contacts VALUES(?,?,?)",
                                 [(p, n, now) for p, n in contacts.items() if p])
            self._db.execute("COMMIT")

    def wa_contacts(self) -> list[tuple[str, str, float]]:
        """[(phone, name, last message time)] of the chats found in WhatsApp, newest first."""
        with self._lock:
            return self._db.execute("SELECT phone, name, ts FROM wa_contacts ORDER BY ts DESC").fetchall()

    def chatted(self, phone: str) -> bool:
        """Wrote to the bot at least once (a message seen live, or a chat found in WhatsApp)."""
        with self._lock:
            return bool(self._db.execute("SELECT 1 FROM contacts WHERE phone=? UNION ALL "
                                         "SELECT 1 FROM wa_contacts WHERE phone=? LIMIT 1", (phone, phone)).fetchone())

    def last_contact(self, phone: str) -> float | None:
        with self._lock:
            a = self._db.execute("SELECT ts FROM contacts WHERE phone=?", (phone,)).fetchone()
            b = self._db.execute("SELECT MAX(ts) FROM messages WHERE phone=?", (phone,)).fetchone()
        times = [r[0] for r in (a, b) if r and r[0]]
        return max(times) if times else None

    # ---- messages seen in groups: anchors for asking WhatsApp for earlier messages ("Sync today")
    def remember_group_msg(self, chat: str, msg_id: str, ts: float, from_me: bool) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO group_msgs VALUES(?,?,?,?)", (chat, msg_id, ts, int(from_me)))

    def group_anchor(self, chat: str) -> tuple[str, float, bool] | None:
        """The newest message known in the chat: a sync fetches the messages before it."""
        with self._lock:
            row = self._db.execute("SELECT id, ts, from_me FROM group_msgs WHERE chat=? ORDER BY ts DESC LIMIT 1",
                                   (chat,)).fetchone()
        return (row[0], row[1], bool(row[2])) if row else None

    def purge(self, older_than_s: int = 30 * 86400) -> None:
        cutoff = time.time() - older_than_s
        with self._lock:
            self._db.execute("DELETE FROM messages WHERE ts<?", (cutoff,))
            self._db.execute("DELETE FROM images WHERE ts<?", (cutoff,))
            self._db.execute("DELETE FROM group_msgs WHERE ts<?", (cutoff,))
            self._db.execute("DELETE FROM app_sent WHERE ts<?", (cutoff,))
            self._db.execute("DELETE FROM convo WHERE ts<?", (time.time() - 7 * 86400,))

    # ---- what the bot is waiting for in a chat (e.g. the dates of a leave request)
    def set_convo(self, phone: str, topic: str, ts: float | None = None) -> None:
        now = ts or time.time()
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO convo(phone, topic, ts, followups, follow_ts) VALUES(?,?,?,0,?)",
                             (phone, topic, now, now))

    def convo(self, phone: str, max_age_s: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT topic, ts, followups, follow_ts FROM convo WHERE phone=?", (phone,)).fetchone()
        if not row or time.time() - row[1] > max_age_s:
            return None
        return {"topic": row[0], "ts": row[1], "followups": row[2], "follow_ts": row[3]}

    def clear_convo(self, phone: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM convo WHERE phone=?", (phone,))

    def convos(self, topic: str, max_age_s: int) -> list[tuple[str, int, float]]:
        """(phone, followups sent, last message or follow-up time) for open chats on a topic."""
        with self._lock:
            return self._db.execute("SELECT phone, followups, follow_ts FROM convo WHERE topic=? AND ts>?",
                                    (topic, time.time() - max_age_s)).fetchall()

    def note_followup(self, phone: str, ts: float | None = None) -> None:
        with self._lock:
            self._db.execute("UPDATE convo SET followups=followups+1, follow_ts=? WHERE phone=?",
                             (ts or time.time(), phone))

    def close(self) -> None:
        self._db.close()

