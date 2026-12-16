"""Every message in the bot's private chats, both ways, with photos and videos, for the portal's Chats page.

record() only queues (never slows a reply); a background thread posts the queue to the portal every few
seconds: text in batches (POST /api/bot/chat), a message with a photo/video on its own (POST /api/bot/chat/media).
A photo/video someone sent is recorded before it is downloaded (hold=True, then attach() and release()), so the
bot's replies stay after it; nothing after a held message is sent until it is released. If the portal is
down, messages are kept (up to MAX_QUEUE) and sent later.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

FLUSH_EVERY_S = 3.0
MAX_QUEUE = 2000
HOLD_MAX_S = 120          # a held message is sent anyway after this long


class ChatLog:
    def __init__(self, post: Callable[[list[dict]], None],
                 post_media: Callable[[dict, bytes], None] | None = None, start: bool = True):
        self._post = post
        self._post_media = post_media
        self._queue: list[dict] = []
        self._lock = threading.Lock()
        if start:
            threading.Thread(target=self._loop, name="chatlog", daemon=True).start()

    def record(self, phone: str | None, direction: str, text: str = "", kind: str = "text",
               media: bytes | None = None, ref: str | None = None, hold: bool = False) -> None:
        if not phone:
            return
        with self._lock:
            self._queue.append({"phone": phone, "direction": direction, "kind": kind, "text": (text or "")[:4000],
                                "at": time.time(), "media": media, "ref": ref, "hold": hold})
            del self._queue[:-MAX_QUEUE]

    def _find(self, ref: str) -> dict | None:
        return next((e for e in self._queue if e["ref"] == ref), None)

    def attach(self, ref: str, media: bytes) -> None:
        """The photo/video of a recorded message (once it is downloaded)."""
        with self._lock:
            e = self._find(ref)
            if e is not None:
                e["media"] = media

    def has_media(self, ref: str) -> bool:
        with self._lock:
            e = self._find(ref)
            return bool(e and e["media"])

    def release(self, ref: str) -> None:
        with self._lock:
            e = self._find(ref)
            if e is not None:
                e["hold"] = False

    def _take(self) -> list[dict]:
        """The messages ready to send: from the start of the queue up to the first held one."""
        with self._lock:
            n = 0
            now = time.time()
            for e in self._queue[:500]:
                if e["hold"] and now - e["at"] < HOLD_MAX_S:
                    break
                n += 1
            batch, self._queue = self._queue[:n], self._queue[n:]
        return batch

    def flush(self) -> int:
        batch = self._take()
        done = 0
        try:
            while done < len(batch):
                e = batch[done]
                if e["media"] and self._post_media:
                    self._post_media(_meta(e), e["media"])
                    done += 1
                    continue
                texts = []
                while done + len(texts) < len(batch) and not (batch[done + len(texts)]["media"] and self._post_media):
                    texts.append(_meta(batch[done + len(texts)]))
                self._post(texts)
                done += len(texts)
        except Exception as exc:   # noqa: BLE001  (portal down: try again next time)
            log.warning("could not save %d chat message(s): %s", len(batch) - done, exc)
            with self._lock:
                self._queue[:0] = batch[done:]
                del self._queue[:-MAX_QUEUE]
        return done

    def _loop(self) -> None:
        while True:
            time.sleep(FLUSH_EVERY_S)
            self.flush()


def _meta(e: dict) -> dict:
    return {k: e[k] for k in ("phone", "direction", "kind", "text", "at")}
