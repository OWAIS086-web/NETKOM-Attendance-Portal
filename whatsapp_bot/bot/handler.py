"""WhatsApp-independent message handling. The adapter feeds IncomingImage/IncomingText in."""
from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from typing import Callable

from .api_client import ApiAuthError, ApiError, AttendanceApi, ImageRejected
from .config import Config
from .employees import EmployeeDirectory, mask_phone
from .media import InvalidImage, temp_image, validate_image
from .state import StateStore

log = logging.getLogger(__name__)


def _noop(*_a) -> None:
    return None


@dataclass
class IncomingImage:
    msg_id: str
    sender_phone: str | None        # digits, resolved by the adapter; None if unknown
    timestamp: float                # unix seconds
    is_group: bool
    from_me: bool
    is_forwarded: bool
    declared_size: int              # bytes as announced by WhatsApp (0 if unknown)
    caption: str                    # never used for identity
    download: Callable[[], bytes]
    reply: Callable[[str], None]
    read: Callable[[], None] = _noop             # send blue ticks
    typing: Callable[[bool], None] = _noop       # show / hide "typing..."


@dataclass
class IncomingText:
    msg_id: str
    sender_phone: str | None
    text: str
    is_group: bool
    from_me: bool
    reply: Callable[[str], None]
    read: Callable[[], None] = _noop
    typing: Callable[[bool], None] = _noop


GREETINGS = {"hi", "hello", "hey", "salam", "assalamualaikum", "assalamoalaikum", "aoa", "start", "menu", "help", "?"}
ATTENDANCE_WORDS = {"attendance", "mark", "checkin", "check-in", "present", "1"}
MAX_TEXT_REPLIES_PER_HOUR = 20


class AttendanceHandler:
    def __init__(self, cfg: Config, employees: EmployeeDirectory, api: AttendanceApi,
                 state: StateStore, now: Callable[[], float] = time.time):
        self.cfg, self.employees, self.api, self.state, self._now = cfg, employees, api, state, now
        self._text_log: dict[str, list[float]] = {}

    @staticmethod
    def _safe(fn, *args) -> None:
        try:
            fn(*args)
        except Exception:  # receipts / typing indicators are cosmetic
            log.debug("cosmetic WhatsApp call failed", exc_info=True)

    def _say(self, msg, text: str) -> None:
        try:
            msg.reply(text)
        except Exception:  # a failed reply must never break processing
            log.exception("failed to send reply for message %s", msg.msg_id)

    # ------------------------------------------------------------------ text chat
    def handle_text(self, msg: IncomingText) -> str:
        """Conversation: greeting, help, and a prompt to send the selfie."""
        if msg.from_me or msg.is_group or not msg.text.strip():
            return "ignored"
        if not self.state.claim_message(msg.msg_id):
            return "duplicate"
        phone = msg.sender_phone or ""
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        if employee is None:
            log.warning("text from unauthorized sender %s", mask_phone(phone) if phone else "unknown")
            if not (self.cfg.reply_to_unauthorized and self._text_allowed(phone or msg.msg_id)):
                return "unauthorized"
            self._safe(msg.read)
            self._say(msg, "👋 Hello! This is the NETKOM attendance bot.\n\n"
                           "⛔ This number is not registered for attendance. Please ask HR to add your WhatsApp number.")
            return "unauthorized"
        if not self._text_allowed(phone):
            return "rate_limited"
        self._safe(msg.read)
        word = re.sub(r"[^\w?\- ]", "", msg.text.strip().lower())
        first = employee.name or "there"
        if word in ATTENDANCE_WORDS:
            self._say(msg, "📸 Please send a clear *selfie* now.\n\n"
                           "• Face fully visible, good light\n• Only you in the photo\n• Take it now (no forwarded photos)")
            return "prompted"
        if word in GREETINGS:
            self._say(msg, f"👋 Hello *{first}*! Welcome to NETKOM Attendance.\n\n"
                           "📸 Send me a selfie to mark your attendance today.\n"
                           "Your face is matched with your own profile, so there is no need to type your name.\n\n"
                           "Type *attendance* any time to get the instructions again.")
            return "greeted"
        self._say(msg, f"Hi {first}, I only understand photos and a few words.\n"
                       "📸 Send a selfie to mark attendance, or type *help*.")
        return "hint"

    def _text_allowed(self, key: str) -> bool:
        now = self._now()
        hist = [t for t in self._text_log.get(key, []) if now - t < 3600]
        if len(hist) >= MAX_TEXT_REPLIES_PER_HOUR:
            self._text_log[key] = hist
            return False
        hist.append(now)
        self._text_log[key] = hist
        return True

    # ------------------------------------------------------------------ image chat
    def handle(self, msg: IncomingImage) -> str:
        """Process one image message. Returns a short status string (used by tests/logs)."""
        if msg.from_me or msg.is_group:
            return "ignored"
        if not self.state.claim_message(msg.msg_id):
            log.info("duplicate message %s ignored", msg.msg_id)
            return "duplicate"
        status = "error"
        phone = msg.sender_phone or ""
        try:
            status = self._process(msg, phone)
        except Exception:
            log.exception("unexpected error for message %s", msg.msg_id)
            self._say(msg, "⚠️ Something went wrong. Please try again later.")
        finally:
            self._safe(msg.typing, False)
            self.state.finish_message(msg.msg_id, phone, status)
        return status

    def _process(self, msg: IncomingImage, phone: str) -> str:
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        tag = mask_phone(phone) if phone else "unknown"
        if employee is None:
            log.warning("image from unauthorized sender %s", tag)
            if self.cfg.reply_to_unauthorized:
                self._say(msg, "⛔ This number is not registered for attendance. Please ask HR to add it.")
            return "unauthorized"
        self.state.assign(msg.msg_id, phone)
        self._safe(msg.read)           # blue ticks
        self._safe(msg.typing, True)   # "typing..." while the face is checked
        if self.state.recent_count(phone) > self.cfg.max_images_per_hour:
            log.warning("rate limit hit for %s", tag)
            self._say(msg, "⏳ Too many photos sent. Please try again later.")
            return "rate_limited"
        if self._now() - msg.timestamp > self.cfg.max_message_age_s:
            self._say(msg, "⏰ That photo is too old. Please send a fresh photo taken now.")
            return "stale"
        if msg.is_forwarded and self.cfg.reject_forwarded:
            self._say(msg, "🚫 Forwarded photos are not accepted. Please take a new selfie.")
            return "forwarded"
        if msg.declared_size > self.cfg.max_image_bytes:
            self._say(msg, "⚠️ The image is too large.")
            return "too_large"
        try:
            data = msg.download()
            kind = validate_image(data, self.cfg.max_image_bytes)
        except InvalidImage as exc:
            log.info("rejected image from %s: %s", tag, exc)
            self._say(msg, "⚠️ Please send a JPEG, PNG or WebP photo under "
                           f"{self.cfg.max_image_bytes // (1024 * 1024)} MB.")
            return "invalid_image"
        except Exception:
            log.exception("download failed for %s", msg.msg_id)
            self._say(msg, "⚠️ Could not download the photo. Please send it again.")
            return "download_failed"
        digest = hashlib.sha256(data).hexdigest()
        if self.state.image_seen(digest):
            log.warning("replayed image from %s", tag)
            self._say(msg, "🚫 This photo was already used. Please take a new selfie.")
            return "replay"

        with temp_image(data, kind, self.cfg.temp_dir) as path:
            del data
            try:
                result = self.api.verify(path, kind)
                outcome = self._check_identity(result, employee.person_id)
                if outcome != "ok":
                    log.warning("verification %s for employee %s (%s)", outcome, employee.person_id, tag)
                    self._say(msg, _VERIFY_REPLIES[outcome])
                    return outcome
                marked = self.api.mark(path, kind, source=f"WA +{phone}")
            except ApiAuthError:
                log.error("API key rejected by backend; check DEVICE_API_KEY")
                self._say(msg, "⚠️ Attendance service is misconfigured. Please contact HR/IT.")
                return "api_auth"
            except ImageRejected as exc:
                log.info("backend rejected image: %s", exc)
                self._say(msg, "⚠️ The photo could not be processed. Please send a clear photo.")
                return "image_rejected"
            except ApiError as exc:
                log.error("attendance backend failure: %s", exc)
                self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
                return "api_error"

        entry = self._own_entry(marked, employee.person_id)
        if entry is None:
            log.error("mark response did not confirm employee %s: %s", employee.person_id, marked.get("attendance"))
            self._say(msg, "⚠️ Attendance could not be confirmed. Please contact HR.")
            return "unconfirmed"
        self.state.remember_image(digest, phone)
        when = entry["check_in"].replace("T", " ")[:16]
        ppe = next((p.get("ppe") for p in marked.get("people", []) if p.get("person_id") == employee.person_id), None)
        missing = [k.replace("_", " ") for k, ok in (ppe or {}).items() if not ok]
        note = f"\n🦺 PPE missing: {', '.join(missing)}." if missing else ""
        if entry["newly_marked"]:
            log.info("attendance marked for employee %s", employee.person_id)
            self._say(msg, f"✅ Attendance marked for {entry['name']} at {when}.{note}")
            return "marked"
        self._say(msg, f"ℹ️ {entry['name']}, you were already marked present today at {when}.")
        return "already_marked"

    @staticmethod
    def _check_identity(result: dict, expected_id: int) -> str:
        """The sender must be the only *recognized* person in the photo.

        Extra faces that match nobody (false detections, strangers, posters) cannot cause
        attendance to be recorded, so they are ignored. Another registered employee in the
        photo is rejected, because /mark would record them too."""
        found = result.get("faces") or []
        if not found:
            return "no_face"
        known = [f for f in found if f.get("known") and f.get("person_id") is not None]
        if len(found) > 1:
            log.info("photo has %d faces, %d recognized", len(found), len(known))
        if not known:
            return "unknown_face"
        if len(known) > 1:
            return "multiple_faces"
        if known[0]["person_id"] != expected_id:
            return "mismatch"
        return "ok"
    @staticmethod
    def _own_entry(marked: dict, expected_id: int) -> dict | None:
        """The mark response must contain exactly the sender and nobody else."""
        entries = marked.get("attendance") or []
        if len(entries) != 1 or entries[0].get("person_id") != expected_id:
            return None
        return entries[0]


_VERIFY_REPLIES = {
    "no_face": "❌ No face detected. Please send a clear, well-lit selfie.",
    "multiple_faces": "❌ More than one registered person is in the photo. Please send a selfie with only you.",
    "unknown_face": "❌ Your face was not recognized. Please try a clearer photo or contact HR.",
    "mismatch": "❌ The face does not match the employee registered for this number. Attendance not recorded.",
}
