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

    def recent_count(self, phone: str, window_s: int = 3600) -> int:
        """Photos from this sender that were actually processed recently (blocked ones do not extend the limit)."""
        with self._lock:
            return self._db.execute(
                "SELECT COUNT(*) FROM messages WHERE phone=? AND ts>? AND status NOT IN ('claimed', 'rate_limited')",
                (phone, time.time() - window_s)).fetchone()[0]

    def image_seen(self, sha256: str) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM images WHERE sha256=?", (sha256,)).fetchone() is not None

    def remember_image(self, sha256: str, phone: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO images VALUES(?,?,?)", (sha256, phone, time.time()))

    def purge(self, older_than_s: int = 30 * 86400) -> None:
        cutoff = time.time() - older_than_s
        with self._lock:
            self._db.execute("DELETE FROM messages WHERE ts<?", (cutoff,))
            self._db.execute("DELETE FROM images WHERE ts<?", (cutoff,))

    def close(self) -> None:
        self._db.close()

