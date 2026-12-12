"""WhatsApp-independent message handling. The adapter feeds Incoming* objects in.

What an employee must send comes from their site in the portal (Sites & settings):

* "video" sites (e.g. the office): a photo is answered with a short video request with a
  random number of head turns (2, 3 or 4); the backend checks liveness, face and location.
* "photo" sites (field crews in PPE): a photo is enough. With group photos allowed, one photo
  of the crew (e.g. taken by the supervisor) checks in everyone recognised in it, and the
  reply lists each person; people in it whose site needs a video are refused.

The first scan of the day is the check-in, a later one the check-out. If the site needs a
location and none was shared, the bot keeps the photo/video for a few minutes and asks for it.

Also in the chat: "leave 15/12 sick" asks HR for leave (pending until approved), "remind 07:30
17:00" sets the person's own reminder times (see bot/commands.py).

Photos posted in the watched WhatsApp group(s) (Sites & settings > WhatsApp bot, e.g. the daily
HSE photo) check in everyone recognised, silently: nothing is sent to the group.

WhatsApp safety: apart from check-in/out reminders and leave decisions (sent at most once a day
each, only to employees who wrote to the bot recently, spaced out), the bot only answers
messages; it stays silent to unknown numbers by default and limits replies per minute.
"""
from __future__ import annotations

import hashlib
import logging
import random
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import date
from typing import Callable

from . import commands

from .api_client import ApiAuthError, ApiError, AttendanceApi, ImageRejected
from .config import Config
from .employees import EmployeeDirectory, mask_phone
from .media import InvalidImage, temp_image, validate_image, validate_video
from .state import StateStore

log = logging.getLogger(__name__)


def _noop(*_a) -> None:
    return None


@dataclass
class IncomingImage:
    """A photo or a video (is_video) from a chat."""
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
    is_video: bool = False
    duration_s: int = 0
    group_name: str = ""            # for group messages: the group's name (subject)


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


@dataclass
class IncomingLocation:
    msg_id: str
    sender_phone: str | None
    lat: float
    lon: float
    timestamp: float
    is_group: bool
    from_me: bool
    is_forwarded: bool
    is_place: bool                  # a chosen place (has a name/address), not the current location
    reply: Callable[[str], None]
    read: Callable[[], None] = _noop


GREETINGS = {"hi", "hello", "hey", "salam", "assalamualaikum", "assalamoalaikum", "aoa", "start", "menu", "help", "?"}
ATTENDANCE_WORDS = {"attendance", "mark", "checkin", "check-in", "present", "1", "in", "out", "checkout",
                    "check-out", "video"}
MAX_TEXT_REPLIES_PER_HOUR = 20
RULES_TTL_S = 120
SETTINGS_TTL_S = 120
GROUP_MAX_AGE_S = 24 * 3600        # group photos older than this (e.g. after a long outage) are skipped
OUTBOX_MAX_PER_RUN = 40
OUTBOX_GAP_S = (3.0, 8.0)          # random pause between messages the bot sends first
PPE_NAMES = {"helmet": "helmet", "safety_jacket": "safety jacket", "blue_shirt": "blue shirt",
             "safety_shoes": "safety shoes", "safety_gloves": "safety gloves", "safety_glasses": "safety glasses"}
TURN_PATTERNS = {2: "LEFT ➜ RIGHT", 3: "LEFT ➜ RIGHT ➜ LEFT", 4: "LEFT ➜ RIGHT ➜ LEFT ➜ RIGHT"}

_VERIFY_REPLIES = {
    "no_face": "❌ No face detected. Please make sure your face is clear and well lit.",
    "multiple_faces": "❌ More than one registered person is in the picture. Only you, please.",
    "unknown_face": "❌ Your face was not recognized. Please try again in better light, or contact HR.",
    "mismatch": "❌ The face does not match the employee registered for this number. Attendance not recorded.",
}
_LIVENESS_REPLIES = {
    "no_head_turn": "❌ I could not see your head turning. Please turn clearly, about half-way to each side.",
    "wrong_turns": "❌ The head turns did not match what I asked for.",
    "no_face": "❌ No face was found in the video. Keep your face in the picture the whole time.",
    "face_lost": "❌ Your face left the picture. Keep it visible for the whole video.",
    "multiple_faces": "❌ More than one face is in the video. Only you, please.",
    "different_person": "❌ The video was not accepted. Record one continuous video of yourself.",
    "too_long": "❌ The video is too long. 3 to 10 seconds is enough.",
    "unreadable": "❌ The video could not be read. Please record it again with the WhatsApp camera.",
    "unsteady": "❌ The picture was tilting or rotating too much. Hold the phone still and upright, "
                "and turn only your head left and right (do not tilt it).",
    "flat_image": "❌ It looked like a photo or a screen, not a live face. Record yourself directly, "
                  "in good light, turning your head clearly.",
    "low_detail": "❌ The video was too dark or blurry. Face a window or a light and hold the phone still.",
}


@dataclass
class _Pending:
    """A video kept while the employee shares their location."""
    data: bytes
    kind: str
    turns: int | None
    digest: str
    ts: float


class AttendanceHandler:
    def __init__(self, cfg: Config, employees: EmployeeDirectory, api: AttendanceApi,
                 state: StateStore, now: Callable[[], float] = time.time,
                 choose_turns: Callable[[], int] | None = None, sleep: Callable[[float], None] = time.sleep):
        self.cfg, self.employees, self.api, self.state, self._now = cfg, employees, api, state, now
        self._choose_turns = choose_turns or (lambda: secrets.choice((2, 3, 4)))
        self._sleep = sleep
        self._text_log: dict[str, list[float]] = {}
        self._sent: list[float] = []
        self._send_lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}
        self._rules: dict[int, tuple[float, dict]] = {}
        self._settings: tuple[float, dict] | None = None
        self.sync_request: str | None = None      # set from the outbox when HR pressed "Sync today"

    def bot_settings(self) -> dict:
        """Portal settings for the bot (watched groups...), cached for SETTINGS_TTL_S."""
        if self._settings and self._now() - self._settings[0] < SETTINGS_TTL_S:
            return self._settings[1]
        try:
            value = self.api.settings()
        except Exception:   # noqa: BLE001
            log.warning("could not read bot settings from the portal")
            return self._settings[1] if self._settings else {"groups": [], "group_attendance": False}
        self._settings = (self._now(), value)
        return value

    def rules_for(self, employee) -> dict:
        """The employee's site rules from the backend, cached for RULES_TTL_S. If the backend
        cannot be asked, fall back to REQUIRE_LIVENESS (video) / photo."""
        pid = employee.person_id
        hit = self._rules.get(pid)
        if hit and self._now() - hit[0] < RULES_TTL_S:
            return hit[1]
        try:
            rules = self.api.rules(pid)
        except Exception:   # noqa: BLE001 - the submit step reports backend problems
            log.warning("could not read attendance rules for employee %s; using defaults", pid)
            return {"proof": "video" if self.cfg.require_liveness else "photo", "ppe_required": [],
                    "group_photos": False, "needs_location": False}
        self._rules[pid] = (self._now(), rules)
        return rules

    # ------------------------------------------------------------------ sending
    @staticmethod
    def _safe(fn, *args) -> None:
        try:
            fn(*args)
        except Exception:  # receipts / typing indicators are cosmetic
            log.debug("cosmetic WhatsApp call failed", exc_info=True)

    def _throttle(self) -> None:
        """At most max_replies_per_minute replies across all chats: wait instead of bursting."""
        with self._send_lock:
            now = self._now()
            self._sent = [t for t in self._sent if now - t < 60]
            if len(self._sent) >= self.cfg.max_replies_per_minute:
                wait = 60 - (now - self._sent[0])
                log.warning("reply rate limit reached; waiting %.0f s", wait)
                self._sleep(min(max(wait, 0), 30))
            self._sent.append(self._now())

    def _say(self, msg, text: str) -> None:
        try:
            self._throttle()
            msg.reply(text)
        except Exception:  # a failed reply must never break processing
            log.exception("failed to send reply for message %s", msg.msg_id)

    def _new_challenge(self, phone: str) -> str:
        """Pick a random number of head turns, remember it, and return the instructions."""
        turns = self._choose_turns()
        self.state.set_challenge(phone, turns)
        loc = "" if self.state.location(phone, self.cfg.location_max_age_s) else \
            "\n\n📍 At a work site? Share your *current location* first (📎 ➜ Location ➜ Send your current location)."
        return ("🎥 Please send a short *video selfie* (3–10 seconds):\n\n"
                f"1️⃣ Look at the camera\n2️⃣ Turn your head *{TURN_PATTERNS[turns]}*, about half-way each time\n"
                "3️⃣ Only you in the video, good light" + loc)

    def _photo_instructions(self, rules: dict | None = None) -> str:
        rules = rules or {}
        who = ("• Alone, or the whole crew together: everyone's face clear\n" if rules.get("group_photos")
               else "• Only you in the photo\n")
        ppe = ", ".join(PPE_NAMES.get(k, k) for k in rules.get("ppe_required") or [])
        wear = f"• Full body, wearing your {ppe}\n" if ppe else "• Face fully visible, good light\n"
        loc = "" if not rules.get("needs_location") else \
            "\n📍 Share your *current location* first (📎 ➜ Location ➜ Send your current location)."
        what = "photo (alone or the crew)" if rules.get("group_photos") else "selfie"
        return f"📸 Please send a clear *{what}* now.\n\n" + who + wear + "• Take it now (no forwarded photos)" + loc

    def _how(self, phone: str, rules: dict) -> str:
        return self._new_challenge(phone) if rules.get("proof") == "video" else self._photo_instructions(rules)

    # ------------------------------------------------------------------ text chat
    def handle_text(self, msg: IncomingText) -> str:
        """Conversation: greeting, help, and a prompt to send the selfie video/photo."""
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
        self.state.touch(phone)
        if not self._text_allowed(phone):
            return "rate_limited"
        self._safe(msg.read)
        word = re.sub(r"[^\w?\- ]", "", msg.text.strip().lower())
        first = employee.name or "there"
        head = word.split()[0] if word.split() else ""
        if head in ("leave", "chutti", "chhutti"):
            return self._leave(msg, employee)
        if head in ("remind", "reminder", "reminders"):
            return self._remind(msg, employee)
        if word in ATTENDANCE_WORDS:
            self._say(msg, self._how(phone, self.rules_for(employee)))
            return "prompted"
        if word in GREETINGS:
            self._say(msg, f"👋 Hello *{first}*! Welcome to NETKOM Attendance.\n"
                           "The first one each day checks you in, a later one checks you out.\n\n"
                           + self._how(phone, self.rules_for(employee))
                           + "\n\n📝 *leave 15/12 sick* asks HR for leave. ⏰ *remind* shows your reminder times.")
            return "greeted"
        self._say(msg, f"Hi {first}, I only understand photos, videos, locations and a few words.\n"
                       "Type *attendance* for the instructions, *leave* to ask for leave, *remind* for reminders.")
        return "hint"

    def _leave(self, msg: IncomingText, employee) -> str:
        parsed = commands.parse_leave(msg.text, date.today())
        if isinstance(parsed, str):
            self._say(msg, parsed if len(msg.text.split()) > 1 else commands.LEAVE_HELP)
            return "leave_help"
        try:
            self.api.request_leave(employee.person_id, parsed["start"].isoformat(), parsed["end"].isoformat(),
                                   parsed["kind"], parsed["note"])
        except ImageRejected as exc:
            self._say(msg, f"⚠️ The leave request was not saved: {exc.detail}")
            return "leave_refused"
        except ApiError:
            self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
            return "api_error"
        s, e = parsed["start"], parsed["end"]
        when = s.strftime("%a %d %b") + ("" if e == s else f" to {e.strftime('%a %d %b')}")
        days = (e - s).days + 1
        log.info("leave request from employee %s", employee.person_id)
        self._say(msg, f"📝 Leave request sent to HR: *{when}* ({days} day{'s' if days > 1 else ''}, {parsed['kind']}).\n"
                       "I will message you when HR decides.")
        return "leave_requested"

    def _remind(self, msg: IncomingText, employee) -> str:
        cmd = commands.parse_remind(msg.text)
        if isinstance(cmd, str):
            self._say(msg, cmd)
            return "remind_help"
        try:
            cur = self.api.reminders(employee.person_id)
            if cmd is not None:
                own_in, own_out = cur.get("own") or [None, None]
                new_in = own_in if cmd["check_in"] is None else cmd["check_in"]
                new_out = own_out if cmd["check_out"] is None else cmd["check_out"]
                cur = self.api.set_reminders(employee.person_id, new_in or None, new_out or None)
        except ApiError:
            self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
            return "api_error"
        show = lambda t: "off" if t == "off" else f"*{t}*"   # noqa: E731
        state = "" if cur.get("enabled", True) else "\n(Reminders are switched off by HR at the moment.)"
        self._say(msg, f"⏰ Your reminders: check-in {show(cur['check_in'])}, check-out {show(cur['check_out'])}.{state}\n\n"
                  + commands.REMIND_HELP)
        return "remind_saved" if cmd is not None else "remind_shown"

    def _text_allowed(self, key: str) -> bool:
        now = self._now()
        hist = [t for t in self._text_log.get(key, []) if now - t < 3600]
        if len(hist) >= MAX_TEXT_REPLIES_PER_HOUR:
            self._text_log[key] = hist
            return False
        hist.append(now)
        self._text_log[key] = hist
        return True

    # ------------------------------------------------------------------ location
    def handle_location(self, msg: IncomingLocation) -> str:
        if msg.from_me or msg.is_group:
            return "ignored"
        if not self.state.claim_message(msg.msg_id):
            return "duplicate"
        phone = msg.sender_phone or ""
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        if employee is None:
            log.warning("location from unauthorized sender %s", mask_phone(phone) if phone else "unknown")
            return "unauthorized"
        self.state.touch(phone)
        self._safe(msg.read)
        if msg.is_forwarded:
            self._say(msg, "🚫 Forwarded locations are not accepted. Please share your *current location*.")
            return "forwarded"
        if msg.is_place:
            self._say(msg, "📍 That is a chosen place. Please tap *Send your current location* instead.")
            return "place"
        if self._now() - msg.timestamp > self.cfg.max_message_age_s:
            self._say(msg, "⏰ That location is too old. Please share your current location again.")
            return "stale"
        self.state.set_location(phone, msg.lat, msg.lon)
        pending = self._pending.pop(phone, None)
        if pending and self._now() - pending.ts <= self.cfg.location_max_age_s:
            self._say(msg, f"📍 Location received. Checking your {'video' if pending.turns else 'photo'} now…")
            return self._submit(msg, phone, employee, pending)
        nxt = "video selfie" if self.rules_for(employee).get("proof") == "video" else "photo"
        self._say(msg, f"📍 Location received. Now send your {nxt}.")
        return "location_saved"

    # ------------------------------------------------------------------ photos and videos
    def handle(self, msg: IncomingImage) -> str:
        """Process one photo/video message. Returns a short status string (used by tests/logs)."""
        if msg.is_group and not msg.from_me:
            return self._group_photo(msg)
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
        what = "video" if msg.is_video else "photo"
        if employee is None:
            log.warning("%s from unauthorized sender %s", what, tag)
            if self.cfg.reply_to_unauthorized:
                self._say(msg, "⛔ This number is not registered for attendance. Please ask HR to add it.")
            return "unauthorized"
        self.state.assign(msg.msg_id, phone)
        self.state.touch(phone)
        self._safe(msg.read)           # blue ticks
        checked = self.state.recent_checks(phone)
        if len(checked) >= self.cfg.max_images_per_hour:
            wait_min = max(1, int((checked[0] + 3600 - time.time()) // 60) + 1)
            log.warning("rate limit hit for %s (%d checks in the last hour)", tag, len(checked))
            self._say(msg, f"⏳ You have sent {len(checked)} photos/videos in the last hour. "
                           f"Please try again in about {wait_min} minutes.")
            return "rate_limited"
        if self._now() - msg.timestamp > self.cfg.max_message_age_s:
            self._say(msg, f"⏰ That {what} is too old. Please record a new one now.")
            return "stale"
        if msg.is_forwarded and self.cfg.reject_forwarded:
            self._say(msg, f"🚫 Forwarded {what}s are not accepted. Please record a new one.")
            return "forwarded"

        turns = None
        need_video = self.rules_for(employee).get("proof") == "video"
        if msg.is_video:
            turns = self.state.challenge(phone, self.cfg.challenge_ttl_s)
            if turns is None:
                if not need_video:
                    self._say(msg, "📸 For your site a *photo* is enough. Please send a photo instead.")
                    return "video_not_needed"
                self._say(msg, "⏰ I need a new video with the head turns I ask for.\n\n" + self._new_challenge(phone))
                return "no_challenge"
            if msg.duration_s and msg.duration_s > self.cfg.max_video_seconds:
                self._say(msg, _LIVENESS_REPLIES["too_long"] + "\n\n" + self._new_challenge(phone))
                return "too_long"
        elif need_video:
            self._say(msg, "🎥 Your site needs a short *video* to make sure it is really you.\n\n"
                      + self._new_challenge(phone))
            return "liveness_required"

        limit = self.cfg.max_video_bytes if msg.is_video else self.cfg.max_image_bytes
        if msg.declared_size > limit:
            self._say(msg, f"⚠️ The {what} is too large.")
            return "too_large"
        self._safe(msg.typing, True)   # "typing..." while the face is checked
        try:
            data = msg.download()
            kind = validate_video(data, limit) if msg.is_video else validate_image(data, limit)
        except InvalidImage as exc:
            log.info("rejected %s from %s: %s", what, tag, exc)
            self._say(msg, "⚠️ Please record the video with the WhatsApp camera (MP4)." if msg.is_video else
                      f"⚠️ Please send a JPEG, PNG or WebP photo under {limit // (1024 * 1024)} MB.")
            return "invalid_image"
        except Exception:
            log.exception("download failed for %s", msg.msg_id)
            self._say(msg, f"⚠️ Could not download the {what}. Please send it again.")
            return "download_failed"
        digest = hashlib.sha256(data).hexdigest()
        if self.state.image_seen(digest):
            log.warning("replayed %s from %s", what, tag)
            self._say(msg, f"🚫 This {what} was already used. Please record a new one.")
            return "replay"
        return self._submit(msg, phone, employee, _Pending(data, kind, turns, digest, self._now()))

    # ------------------------------------------------------------------ watched WhatsApp group
    def _group_photo(self, msg: IncomingImage) -> str:
        """A photo in a watched group: check in everyone recognised, without replying."""
        if msg.is_video or not self.watched(msg.group_name):
            return "ignored"
        if not self.state.claim_message(msg.msg_id):
            return "duplicate"
        status = "error"
        try:
            status = self._group_record(msg)
        except Exception:
            log.exception("group photo %s failed", msg.msg_id)
        finally:
            self.state.finish_message(msg.msg_id, "", status)
        return status

    def _group_record(self, msg: IncomingImage) -> str:
        if self._now() - msg.timestamp > GROUP_MAX_AGE_S:
            return "stale"
        if msg.declared_size > self.cfg.max_image_bytes:
            return "too_large"
        try:
            data = msg.download()
            kind = validate_image(data, self.cfg.max_image_bytes)
        except InvalidImage:
            return "invalid_image"
        digest = hashlib.sha256(data).hexdigest()
        if self.state.image_seen(digest):
            return "replay"
        with temp_image(data, kind, self.cfg.temp_dir) as path:
            try:
                marked = self.api.mark(path, kind, source="WA group", checkin_only="true",
                                       taken_at=f"{min(msg.timestamp, self._now()):.0f}",
                                       group_name=msg.group_name.strip())
            except ApiError as exc:
                log.error("group photo not recorded: %s", exc)
                return "api_error"
        self.state.remember_image(digest, "group")
        entries = marked.get("attendance") or []
        new = sum(1 for e in entries if e.get("action") == "check_in")
        log.info("group photo from '%s': %d recognised, %d checked in", msg.group_name, len(entries), new)
        return "group_recorded" if entries else "group_nobody"

    def watched(self, group_name: str) -> bool:
        cfg = self.bot_settings()
        return bool(cfg.get("group_attendance")) and group_name.strip().lower() in \
            {g.strip().lower() for g in cfg.get("groups") or []}

    # ------------------------------------------------------------------ messages the bot sends first
    def run_outbox(self, send: Callable[[str, str], None]) -> int:
        """Send due reminders / leave decisions. send(phone, text). Only to employees who wrote to
        the bot within contact_days (writing first to someone who never did is what gets numbers
        banned), at most OUTBOX_MAX_PER_RUN per run, with random pauses. Returns messages sent."""
        try:
            box = self.api.outbox()
        except ApiError as exc:
            log.warning("could not read the outbox: %s", exc)
            return 0
        self.sync_request = box.get("sync_request")
        days = int(box.get("contact_days") or 0)
        done, sent = [], 0
        self.employees.reload_if_changed()
        for m in (box.get("messages") or [])[:OUTBOX_MAX_PER_RUN]:
            phone = m.get("phone") or ""
            last = self.state.last_contact(phone)
            if self.employees.lookup(phone) is None or (days and (last is None or self._now() - last > days * 86400)):
                done.append({"id": m["id"], "result": "skipped"})
                continue
            if sent:
                self._sleep(random.uniform(*OUTBOX_GAP_S))
            try:
                self._throttle()
                send(phone, m["text"])
            except Exception:
                log.exception("could not send a reminder to %s", mask_phone(phone))
                done.append({"id": m["id"], "result": "failed"})
                continue
            sent += 1
            done.append({"id": m["id"], "result": "sent"})
        if done:
            try:
                self.api.outbox_sent(done)
            except ApiError as exc:
                log.warning("could not report sent reminders: %s", exc)
        if sent:
            log.info("sent %d reminder/notice message(s)", sent)
        return sent

    def _submit(self, msg, phone: str, employee, item: _Pending) -> str:
        """Verify (liveness, face, location), then check in/out. msg is any Incoming* to reply to."""
        tag = mask_phone(phone)
        loc = self.state.location(phone, self.cfg.location_max_age_s)
        fields = {"check_location": "true", "liveness_turns": item.turns, "enforce_proof": "true",
                  "lat": loc[0] if loc else None, "lon": loc[1] if loc else None}
        group = False
        retry = (lambda: "\n\n" + self._new_challenge(phone)) if item.turns else (lambda: "")
        with temp_image(item.data, item.kind, self.cfg.temp_dir) as path:
            try:
                result = self.api.verify(path, item.kind, **fields)
                group = item.turns is None and bool(result.get("group_photos"))
                outcome = self._check_group(result) if group else self._check_identity(result, employee.person_id)
                if outcome != "ok":
                    log.warning("verification %s for employee %s (%s)", outcome, employee.person_id, tag)
                    self._say(msg, _VERIFY_REPLIES[outcome] + retry())
                    return outcome
                place = self._own_location(result, employee.person_id)
                if group and place is None and any((f.get("location") or {}).get("reason") == "location_required"
                                                   for f in result.get("faces") or []):
                    place = {"ok": False, "reason": "location_required"}
                if place and not place.get("ok"):
                    if place.get("reason") == "location_required":
                        self._pending[phone] = item
                        self._say(msg, "📍 Your site needs your location. Please share your *current location* now "
                                       "(📎 ➜ Location ➜ Send your current location). I will keep your "
                                       f"{'video' if item.turns else 'photo'} for "
                                       f"{self.cfg.location_max_age_s // 60} minutes.")
                        return "location_required"
                    if not group:   # in a group photo the backend refuses only the people outside
                        self._say(msg, self._outside_text(place))
                        return "outside_site"
                marked = self.api.mark(path, item.kind, source=f"WA +{phone}", **fields)
            except ApiAuthError:
                log.error("API key rejected by backend; check DEVICE_API_KEY")
                self._say(msg, "⚠️ Attendance service is misconfigured. Please contact HR/IT.")
                return "api_auth"
            except ImageRejected as exc:
                if exc.detail.startswith("liveness_failed"):
                    reason = exc.detail.partition(":")[2].strip()
                    log.warning("liveness %s for employee %s (%s)", reason, employee.person_id, tag)
                    self._say(msg, _LIVENESS_REPLIES.get(reason, "❌ The video was not accepted.") + retry())
                    return "liveness_failed"
                log.info("backend rejected media: %s", exc)
                self._say(msg, "⚠️ It could not be processed. Please try again." + retry())
                return "image_rejected"
            except ApiError as exc:
                log.error("attendance backend failure: %s", exc)
                self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
                return "api_error"

        if group:
            entries = marked.get("attendance") or []
            others = [e for e in entries if e.get("person_id") != employee.person_id]
            if others or marked.get("rejected") or not entries:
                if entries:
                    self.state.remember_image(item.digest, phone)
                self._say(msg, self._group_text(marked))
                return "group_marked" if entries else "nobody_marked"
        rejected = [r for r in marked.get("rejected") or [] if r.get("person_id") == employee.person_id]
        if rejected:
            self._say(msg, self._outside_text(rejected[0]))
            return "outside_site"
        entry = self._own_entry(marked, employee.person_id)
        if entry is None:
            log.error("mark response did not confirm employee %s: %s", employee.person_id, marked.get("attendance"))
            self._say(msg, "⚠️ Attendance could not be confirmed. Please contact HR.")
            return "unconfirmed"
        self.state.remember_image(item.digest, phone)
        self.state.clear_challenge(phone)
        return self._confirm(msg, entry, marked, employee.person_id)

    def _confirm(self, msg, entry: dict, marked: dict, person_id: int) -> str:
        when = entry["check_in"].replace("T", " ")[:16]
        site = f" at {entry['site']}" if entry.get("site") else ""
        action = entry.get("action") or ("check_in" if entry.get("newly_marked") else "already")
        if action == "check_in":
            missing = self._missing_ppe(marked, person_id)
            note = f"\n🦺 PPE missing: {', '.join(missing)}." if missing else ""
            log.info("check-in for employee %s", person_id)
            self._say(msg, f"✅ Attendance marked for {entry['name']}: checked in {when}{site}.{note}\n"
                           "Send again at the end of your shift to check out.")
            return "marked"
        if action == "check_out":
            out = entry["check_out"]
            mins = _minutes_between(entry["check_in"], out)
            log.info("check-out for employee %s", person_id)
            self._say(msg, f"👋 {entry['name']}, checked out at {out[11:16]}. "
                           f"Time at work: {mins // 60} h {mins % 60:02d} min.")
            return "checked_out"
        self._say(msg, f"ℹ️ {entry['name']}, you were already marked present today at {when}. "
                       "Send again at the end of your shift to check out.")
        return "already_marked"

    @staticmethod
    def _missing_ppe(marked: dict, person_id: int) -> list[str]:
        p = next((p for p in marked.get("people", []) if p.get("person_id") == person_id), None)
        if not p:
            return []
        required = p.get("ppe_required")
        ppe = p.get("ppe") or {}
        return [PPE_NAMES.get(k, k) for k in (required if required is not None else ppe) if not ppe.get(k)]

    def _group_text(self, marked: dict) -> str:
        """One line per person in a (group) photo: checked in / out / already, or why not."""
        lines = []
        for e in marked.get("attendance") or []:
            name = e.get("name") or "?"
            action = e.get("action") or ("check_in" if e.get("newly_marked") else "already")
            if action == "check_in":
                missing = self._missing_ppe(marked, e.get("person_id"))
                ppe = f" (🦺 missing: {', '.join(missing)})" if missing else ""
                lines.append(f"✅ {name}: checked in {e['check_in'][11:16]}{ppe}")
            elif action == "check_out":
                mins = _minutes_between(e["check_in"], e["check_out"])
                lines.append(f"👋 {name}: checked out {e['check_out'][11:16]} ({mins // 60} h {mins % 60:02d} min)")
            else:
                lines.append(f"ℹ️ {name}: already checked in at {e['check_in'][11:16]}")
        for r in marked.get("rejected") or []:
            name = r.get("name") or "?"
            if r.get("reason") == "video_required":
                lines.append(f"🎥 {name}: not recorded, their site needs a video selfie from their own phone")
            elif r.get("reason") == "location_required":
                lines.append(f"📍 {name}: not recorded, share your current location first")
            else:
                lines.append(f"📍 {name}: not recorded, not at their work site")
        unknown = sum(1 for f in marked.get("faces") or [] if not f.get("known"))
        if unknown:
            lines.append(f"❓ {unknown} face{'s' if unknown > 1 else ''} not recognised")
        done = len(marked.get("attendance") or [])
        head = f"📋 Attendance from this photo: {done} recorded" if done else "⚠️ Nobody was recorded from this photo"
        return head + "\n\n" + "\n".join(lines)

    @staticmethod
    def _check_group(result: dict) -> str:
        """Group photo: at least one registered person must be recognised (the sender need not be in it)."""
        found = result.get("faces") or []
        if not found:
            return "no_face"
        if not any(f.get("known") and f.get("person_id") is not None for f in found):
            return "unknown_face"
        return "ok"

    @staticmethod
    def _outside_text(place: dict) -> str:
        if place.get("reason") == "location_required":
            return "📍 Please share your *current location* first, then send again."
        far = f" You are about {place['distance_m']} m from {place['site']}." if place.get("distance_m") is not None \
            and place.get("site") else ""
        return f"📍 You are not at your work site, so attendance was not recorded.{far}"

    @staticmethod
    def _own_location(result: dict, expected_id: int) -> dict | None:
        return next((f.get("location") for f in result.get("faces") or []
                     if f.get("person_id") == expected_id and f.get("known")), None)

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


def _minutes_between(a: str, b: str) -> int:
    from datetime import datetime
    return max(0, int((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() // 60))
