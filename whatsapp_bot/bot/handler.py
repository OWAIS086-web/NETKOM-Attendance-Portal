"""WhatsApp-independent message handling. The adapter feeds Incoming* objects in.

What an employee must send comes from the company rules in the portal (Settings > General):

* "video": a photo is answered with a short video request with a random number of head turns
  (2, 3 or 4); the backend checks liveness and the face.
* "photo": a photo is enough. With group photos allowed, one photo of the crew (e.g. taken by
  the supervisor) checks in everyone recognised in it, and the reply lists each person.

The first scan of the day is the check-in, a later one the check-out.

Text messages are understood in free form (bot/intents.py, English and Roman Urdu): on leave
(the bot asks for the dates, sends the request to HR and follows up until it is sent), a
problem with the app or phone (WhatsApp attendance guidance), a forgotten login (sent to the
HR Manager for approval), help (the tutorial), "remind 07:30" (own reminder time). When a
message is unclear the bot asks one short follow-up question.

Photos posted in the watched WhatsApp group(s) (WhatsApp page in the portal, e.g. the daily
HSE photo) check in everyone recognised, silently: nothing is sent to the group.

WhatsApp safety: apart from reminders, HR's answers and leave follow-ups (each sent once,
only to employees who wrote to the bot recently, spaced out), the bot only answers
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
from pathlib import Path
from datetime import date, datetime
from typing import Callable

from . import app_reminders, commands, guide, intents, jokes, problems, strangers, understand

from .chatlog import ChatLog
from .api_client import ApiAuthError, ApiError, AttendanceApi, ImageRejected
from .config import Config
from .employees import Employee, EmployeeDirectory, mask_phone
from .media import InvalidImage, temp_image, validate_image, validate_video
from .state import StateStore

log = logging.getLogger(__name__)


def _noop(*_a) -> None:
    return None


def _tail(phone: str) -> str:
    """Last 9 digits: the same person in ConnectsPlus (0521234567) and on WhatsApp (971521234567)."""
    d = "".join(c for c in (phone or "") if c.isdigit())
    return d[-9:] if len(d) >= 7 else ""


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
    send_sticker: Callable[[bytes], None] | None = None      # animated WebP sticker to this chat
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
    send_image: Callable[[bytes, str], None] | None = None   # (image, caption) to this chat
    timestamp: float = 0.0          # unix seconds when it was sent (0: unknown)
    send_sticker: Callable[[bytes], None] | None = None      # animated WebP sticker to this chat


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


TIPS_FOLLOW_S = 2 * 3600           # "still not working" counts as a reply to fix steps this long
CONVO_MAX_AGE_S = 24 * 3600        # how long the bot remembers what it asked in a chat
LEAVE_FOLLOW_EVERY_S = 2 * 3600    # follow up on a leave request that was not sent yet ...
LEAVE_MAX_FOLLOWUPS = 3            # ... at most this many times,
FOLLOW_HOURS = (8, 20)             # and only between these hours (local time)
HR_PHONE = "971565014979"         # Syed Bilal Akbar: every HR request is forwarded here (setting "hr_phone")
FEEDBACK_PHONE = "923139255180"   # Awais Saeed: menu 8 feedback goes here (setting "feedback_phone")
MAX_TEXT_REPLIES_PER_HOUR = 60   # per number; then one "please wait" note, then quiet
RULES_TTL_S = 120
SETTINGS_TTL_S = 120
GROUP_MAX_AGE_S = 24 * 3600        # group photos older than this (e.g. after a long outage) are skipped
LOGO = Path(__file__).resolve().parent / "assets" / "rehnuma.jpg"            # square: WhatsApp profile photo
BANNER = Path(__file__).resolve().parent / "assets" / "rehnuma_banner.jpg"    # wide: with greetings and reminders


STICKER_DIR = Path(__file__).parent / "assets" / "stickers"   # <group>_<n>.webp, made by tools/make_stickers.py
_stickers: dict[str, list[Path]] = {}

# reply (the status the handler returns) -> sticker group
STATUS_STICKER = {
    "thanks": "thanks", "clarify": "unclear", "unclear": "unclear",
    "already_present": "present", "confirmed_present": "present", "already_checked_out": "present",
    "already_checked_in": "checkedin", "confirmed_checked_in": "checkedin", "app_checked_in": "checkedin",
    "confirmed_not_marked": "notyet", "checkout_not_checked_in": "notyet", "app_not_marked": "notyet",
    "checkout_help": "checkout", "leave_asked": "leave", "leave_requested": "leave",
    "problem_asked": "problem", "problem_forwarded": "problem", "marked": "marked", "checked_out": "workdone",
    "registered": "registered",
    "feedback_sent": "praise", "joke": "laugh", "menu": "bot", "complaint": "unclear", "hello_again": "laugh", "about_creator": "creator", "about_bilal": "bilal", "about_developer": "developer",
}


def stickers(group: str) -> list[Path]:
    """The stickers of one group (hello, salam, thanks, love, unclear, ...)."""
    if group not in _stickers:
        _stickers[group] = sorted(STICKER_DIR.glob(f"{group}_*.webp"))
    return _stickers[group]


def banner() -> bytes | None:
    """The picture sent with greetings and reminders (the wide logo; the square one if it is missing)."""
    for f in (BANNER, LOGO):
        if f.is_file():
            return f.read_bytes()
    return None
OUTBOX_MAX_PER_RUN = 40
OUTBOX_GAP_S = (3.0, 8.0)          # random pause between messages the bot sends first
# Reminders to people only on the attendance app (only those who wrote to the bot first): small batches, slowly, so
# WhatsApp does not limit or block the number. All of them are covered, a batch at a time.
WORK_DAYS = [0, 1, 2, 3, 4, 5]     # Monday to Saturday when the portal does not say (Sunday is off)
APP_BATCH = 10                     # messages per batch (one batch per outbox run, every 30 s + sending time)
APP_BATCH_EVERY_S = 0              # no extra wait between batches: ~7-8 messages a minute, 400 people in ~55 min
APP_GAP_S = (3.0, 6.0)             # random pause between messages in a batch
CONTACTS_EVERY_S = 1800            # the bot phone's saved contacts are read again every 30 minutes
APP_BACKOFF_S = 600                # WhatsApp said "too many requests" (429): wait 10 minutes, then go on
PPE_NAMES = {"helmet": "helmet", "safety_jacket": "safety jacket", "blue_shirt": "blue shirt",
             "safety_shoes": "safety shoes", "safety_gloves": "safety gloves", "safety_glasses": "safety glasses"}
TURN_PATTERNS = {2: "LEFT ➜ RIGHT", 3: "LEFT ➜ RIGHT ➜ LEFT", 4: "LEFT ➜ RIGHT ➜ LEFT ➜ RIGHT"}

_VERIFY_REPLIES = {
    "no_face": "❌ No face detected. Please make sure your face is clear and well lit.\n\n"
               "_Was this a screenshot of a problem? Then tell me in a few words what is wrong, for example "
               "*login not working*._",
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
    """A photo/video on its way to the backend."""
    data: bytes
    kind: str
    turns: int | None
    digest: str
    ts: float
    expect: str | None = None       # check_in | check_out, from what ConnectsPlus shows (None: portal decides)


class AttendanceHandler:
    def __init__(self, cfg: Config, employees: EmployeeDirectory, api: AttendanceApi,
                 state: StateStore, now: Callable[[], float] = time.time,
                 choose_turns: Callable[[], int] | None = None, sleep: Callable[[float], None] = time.sleep,
                 connects: app_reminders.ConnectsPlus | None = None, chatlog: ChatLog | None = None):
        self.cfg, self.employees, self.api, self.state, self._now = cfg, employees, api, state, now
        self.chatlog = chatlog or ChatLog(api.save_chat, start=False)
        self.connects = connects or (app_reminders.ConnectsPlus(cfg.connects_url) if cfg.connects_url else None)
        self._choose_turns = choose_turns or (lambda: secrets.choice((2, 3, 4)))
        self._sleep = sleep
        self._text_log: dict[str, list[float]] = {}
        self._sent: list[float] = []
        self._send_lock = threading.Lock()
        self._rules: dict[int, tuple[float, dict]] = {}
        self._settings: tuple[float, dict] | None = None
        self.sync_request: str | None = None      # set from the outbox when HR pressed "Sync today"
        self._app_next = 0.0                      # no app-reminder batch before this time (batches / backoff)
        self._lookup = None                       # lookup(phones) -> {phone: on WhatsApp?}, from the adapter
        self._on_wa: dict[str, tuple[str, bool]] = {}   # phone -> (day, on WhatsApp?), looked up once a day
        self._senders_day = ""
        self._last_joke: dict[str, str] = {}                  # phone -> last joke told (never twice in a row)
        self._hellos: dict[str, list[float]] = {}
        self._waited: dict[str, float] = {}
        self.direct_send: Callable[[str, str], None] | None = None   # (phone, text) to any chat; set by the adapter                    # phone -> when the "please wait" note was sent              # phone -> when they said hello lately
        self._last_sticker: dict[str, Path] = {}             # phone -> the sticker sent last (never twice in a row)
        self._here_today: dict[str, str] = {}    # last 9 digits -> day they checked in with a photo here
        self._contacts_next = 0.0                 # the bot phone's contacts are read again after this time                    # day the numbers that wrote to the bot were read from the portal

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
        if not pid:
            return {"proof": "video" if self.cfg.require_liveness else "photo", "ppe_required": [],
                    "group_photos": False, "needs_location": False}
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
            self.chatlog.record(msg.sender_phone, "out", text)
        except Exception:  # a failed reply must never break processing
            log.exception("failed to send reply for message %s", msg.msg_id)

    def _new_challenge(self, phone: str) -> str:
        """Pick a random number of head turns, remember it, and return the instructions."""
        turns = self._choose_turns()
        self.state.set_challenge(phone, turns)
        return ("🎥 Please send a short *video selfie* (3–10 seconds):\n\n"
                f"1️⃣ Look at the camera\n2️⃣ Turn your head *{TURN_PATTERNS[turns]}*, about half-way each time\n"
                "3️⃣ Only you in the video, good light")

    def _photo_instructions(self, rules: dict | None = None) -> str:
        rules = rules or {}
        who = ("• Alone, or the whole crew together: everyone's face clear\n" if rules.get("group_photos")
               else "• Only you in the photo\n")
        ppe = ", ".join(PPE_NAMES.get(k, k) for k in rules.get("ppe_required") or [])
        wear = f"• Full body, wearing your {ppe}\n" if ppe else "• Face fully visible, good light\n"
        what = "photo (alone or the crew)" if rules.get("group_photos") else "selfie"
        return f"📸 Please send a clear *{what}* now.\n\n" + who + wear + "• Take it now (no forwarded photos)"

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
        self.chatlog.record(phone, "in", msg.text)
        if self._old(msg):                     # sent while the bot was off: on the Chats page, no answer
            self.state.touch(phone)
            return "old"
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        if employee is None:
            if not (self.cfg.reply_to_unauthorized and phone):
                self.state.touch(phone)
                return "unauthorized"
            employee = self._guest(phone)      # not on the employee list: the same conversation as everyone
        self.state.touch(phone)
        if not self._text_allowed(phone):
            self._wait_note(msg, phone)
            return "rate_limited"
        self._safe(msg.read)
        status = self._converse(msg, phone, employee)
        self._sticker(msg, self._sticker_group(status, msg.text))
        return status

    def _old(self, msg) -> bool:
        """Sent more than MAX_MESSAGE_AGE_S ago (it arrived late, e.g. while the bot was off or restarting):
        the bot never answers it, so nobody gets a reply hours after they wrote."""
        ts = getattr(msg, "timestamp", 0) or 0
        old = bool(ts) and self._now() - ts > self.cfg.max_message_age_s
        if old:
            log.info("old message from %s (%d min ago) not answered",
                     mask_phone(msg.sender_phone or "") or "unknown", (self._now() - ts) // 60)
        return old

    def _guest(self, phone: str) -> Employee:
        """Someone not on the employee list: person_id 0, named as saved on the bot phone."""
        return Employee(phone=phone, person_id=0, name=(self.state.saved_contact(phone) or "").strip())

    def _notify(self, key: str, default: str, text: str) -> bool:
        """Send a message to the HR / feedback number (settings hr_phone / feedback_phone). False when it could not."""
        phone = "".join(ch for ch in str(self.bot_settings().get(key) or default) if ch.isdigit())
        if not phone or self.direct_send is None:
            log.warning("could not forward to %s: no sender", key)
            return False
        try:
            self._throttle()
            self.direct_send(phone, text)
            self.chatlog.record(phone, "out", text)
            return True
        except Exception:   # noqa: BLE001
            log.exception("could not forward to %s", key)
            return False

    def _to_hr(self, employee, what: str, details: str | None) -> None:
        """Every HR request goes to Syed Bilal Akbar on WhatsApp too (it is also on the portal's Requests page)."""
        who = employee.name or "Unknown name"
        text = (f"📨 *New HR request*\n👤 {who} (+{employee.phone})\n📌 {what}"
                + (f"\n📝 {details.strip()[:500]}" if details and details.strip() else "")
                + f"\n\n_Sent by {self.bot_name()}. Also on the portal's Requests page. Reply to them on +"
                f"{employee.phone}._")
        self._notify("hr_phone", HR_PHONE, text)

    def _feedback(self, msg, phone: str, employee, first: str) -> str:
        """Menu 8: ask for the feedback, or (with text) send it to the team."""
        text = (msg.text or "").strip()
        filler = {"i", "want", "to", "give", "send", "a", "an", "some", "my", "me", "feedback", "review", "suggestion",
                  "suggestions", "dena", "deni", "hai", "chahta", "chahti", "karna", "please", "have", "can", "do",
                  "would", "like", "mujhe", "main", "mai", "ek", "share", "the", "team", "8"}
        if not set(intents.normalise(text).split()) - filler:      # "8", "feedback", "i want to give feedback"
            self.state.set_convo(phone, "feedback")
            self._say(msg, f"💬 Sure {first}! Please type your *feedback* or suggestion in one message, and I will "
                           "send it straight to the team. 🙂")
            return "feedback_asked"
        self.state.clear_convo(phone)
        sent = self._notify("feedback_phone", FEEDBACK_PHONE,
                            f"💬 *Feedback*\n👤 {employee.name or 'Unknown name'} (+{phone})\n📝 {text[:1000]}")
        self._say(msg, f"🙏 Thank you {first}! Your feedback has been sent to the team. It really helps us improve. 💚"
                  if sent else f"🙏 Thank you {first}! I have noted your feedback; the team can read it in this chat.")
        return "feedback_sent"

    def _for_hr(self, msg, employee, what: str, kind: str = "problem", note: str | None = None) -> str:
        """A guest asked for something only HR can do for them (leave, help, login): it goes on the portal's
        Requests page with their number and name, and HR gets back to them."""
        first = (employee.name or "").split()[:1]
        text = note if note is not None else (getattr(msg, "text", "") or "").strip()
        try:
            self.api.guest_request(employee.phone, employee.name or "", kind,
                                   None if text in intents.CHOICES else text)
        except Exception as exc:   # noqa: BLE001  (HR still sees the chat)
            log.warning("could not save the request from %s: %s", mask_phone(employee.phone), str(exc)[:120])
        self._to_hr(employee, what.capitalize() + " (not registered in the portal)",
                    None if text in intents.CHOICES else text)
        self._say(msg, f"📨 Thank you{', ' + first[0] if first else ''}! I have noted your {what}. "
                       "*HR* can read this chat and will get back to you here.")
        return "noted_for_hr"

    # Free-form chat: understood with bot/intents.py; no keywords or menus are required.
    def _converse(self, msg: IncomingText, phone: str, employee) -> str:
        text = msg.text.strip()
        had_name = self.state.told_name(phone)
        told = understand.introduced_name(re.sub(r"\d+", " ", text), employee.name or "")
        if told and (not employee.name or understand.wants_rename(text)):
            self.state.set_name(phone, told)               # "I am Adnan Aslam", "call me Sheryar"
        name = self.state.told_name(phone)
        first = next((w for w in (name or employee.name or "there").split()
                      if w.lower().strip(".") not in ("md", "mohd", "engr", "eng", "dr", "mr", "syed")),
                     (name or employee.name or "there").split()[0] if (name or employee.name) else "there")
        head = intents.normalise(text).split()[:1]
        if head and head[0] in ("remind", "reminder", "reminders"):
            return self._remind(msg, employee)
        waiting = self.state.convo(phone, CONVO_MAX_AGE_S)
        if waiting and waiting["topic"] == "feedback" and intents.normalise(text) not in intents.CHOICES \
                and not intents.wants_menu(text):     # the feedback itself, whatever it says
            return self._feedback(msg, phone, employee, first)
        if intents.wants_menu(text):           # "menu", "1 2 3 wala": always the numbered menu
            self.state.clear_convo(phone)
            self._say(msg, f"📋 Sure {first}! Here's what I can do for you:\n\n" + intents.MENU)
            return "menu"
        if intents.complaint(text):            # "bekar ho", "useless": sorry, and the menu
            self.state.clear_convo(phone)
            self._say(msg, f"🙏 Sorry {first}, I'm still learning and I'll try to do better! Please pick a "
                           "*number* below, I'll take it from there:\n\n" + intents.MENU)
            return "complaint"
        who = intents.about(text)              # "who made you?", "Bilal kaun hai?", "developer kaun hai?"
        if who:
            self._say(msg, self._about(who, first))
            return f"about_{who}"
        if intents.wants_joke(text):           # "joke sunao", "haha", 😂: a joke back
            self._say(msg, self._joke(phone, f"😄 Ye lo {first}, ek joke:"))
            return "joke"
        intent = intents.classify(text)
        convo = self.state.convo(phone, CONVO_MAX_AGE_S)
        topic = convo["topic"] if convo else None

        if intent == intents.FEEDBACK:
            return self._feedback(msg, phone, employee, first)
        who_status = self._identify(msg, phone, employee, text, intent, topic, had_name)
        if who_status:
            return who_status
        if topic == "leave":   # waiting for the dates of a leave request
            if intent == intents.NO:
                self.state.clear_convo(phone)
                self._say(msg, "👍 OK, no leave request. Please remember to check in: "
                               + self._how_short(self.rules_for(employee)))
                return "leave_cancelled"
            parsed = commands.parse_leave(text, date.today())
            if isinstance(parsed, dict):
                return self._send_leave(msg, phone, employee, parsed)
            if intent in (None, intents.LEAVE, intents.THANKS, intents.GREETING):
                self._say(msg, "📝 I still need the date(s) of your leave.\n\n" + commands.LEAVE_HELP)
                return "leave_ask_dates"
            # something else entirely: answer that, and keep waiting for the leave dates
        if topic and topic.startswith("tips:"):   # the bot gave fix steps for a problem
            recent = self._now() - convo["ts"] < TIPS_FOLLOW_S
            if not recent or intents.normalise(text) in intents.CHOICES:
                self.state.clear_convo(phone); topic = None
            elif intents.fixed(text):
                return self._after_tips(msg, phone, employee, topic[5:], text)
            elif intent == intents.THANKS:
                self.state.clear_convo(phone)
                self._say(msg, f"👍 You're welcome, {first}! Tell me if it still does not work.")
                return "thanks"
            elif intent in (None, intents.APP_PROBLEM, intents.NO) and problems.match(text) in (None, topic[5:]):
                return self._after_tips(msg, phone, employee, topic[5:], text)   # "still not working"
            else:
                self.state.clear_convo(phone); topic = None
        heard = self._understood(msg, phone, employee, first, text, intent, topic)
        if heard:
            return heard
        if topic == "problem" and intent not in (intents.LEAVE, intents.FORGOT_LOGIN, intents.APP_CHECKED_IN,
                                                 intents.NO, intents.THANKS, intents.GREETING):
            if problems.match(text) is None and not self._described(text):   # "2", "problem", "?"
                self._say(msg, self._ask_problem(first))
                return "problem_asked"
            self.state.clear_convo(phone)
            return self._solve(msg, phone, employee, text, forward_unknown=True)
        if topic == "problem" and intent == intents.NO:
            self.state.clear_convo(phone)
            self._say(msg, "👍 OK. Message me any time if you need help.")
            return "ok"
        if intent in (None, intents.ATTENDANCE, intents.APP_PROBLEM, intents.NO) and problems.match(text):
            return self._solve(msg, phone, employee, text, forward_unknown=False)
        if intent is None:
            if topic == "clarify":   # already asked once: do not loop
                self.state.clear_convo(phone)
                self._say(msg, f"🙏 Sorry {first}, I still couldn't understand. Please reply with a *number* from the "
                               f"menu, or just send your {self._what(employee)} to check in:\n\n" + intents.MENU)
                return "unclear"
            self.state.set_convo(phone, "clarify")
            self._say(msg, f"🤔 Sorry {first}, I didn't quite get that. I'm *{self.bot_name()}*, the AI assistant for "
                           f"{strangers.COMPANY} employees: I help with attendance and the *{self._app()}* app.\n\n"
                           "Here's what I can do for you:\n\n" + intents.MENU)
            return "clarify"
        if topic == "clarify":
            self.state.clear_convo(phone)
        rules = self.rules_for(employee)
        if intent == intents.LEAVE:
            parsed = commands.parse_leave(text, date.today())
            if isinstance(parsed, dict):
                return self._send_leave(msg, phone, employee, parsed)
            self.state.set_convo(phone, "leave")
            self._say(msg, f"📝 {first}, please *apply for leave* so the day is not counted as *absent*: "
                           "without a leave request, a day without a check-in counts as absent.\n\n"
                           + commands.LEAVE_HELP)
            return "leave_asked"
        if intent == intents.APP_PROBLEM:
            if self._described(text):     # described, but not a problem the bot knows
                return self._solve(msg, phone, employee, text, forward_unknown=True)
            self.state.set_convo(phone, "problem")
            self._say(msg, self._ask_problem(first))
            return "problem_asked"
        if intent == intents.CONFIRM:
            return self._confirm_attendance(msg, phone, first)
        if intent == intents.APP_CHECKED_IN:
            return self._app_checked_in(msg, employee)
        if intent == intents.FORGOT_LOGIN:
            return self._login_help(msg, phone, employee, first, text)
        if intents.wants_checkout(text) and intent in (intents.ATTENDANCE, intents.TUTORIAL, None):
            return self._checkout_help(msg, phone, first, rules)
        if intent == intents.TUTORIAL:
            self._say(msg, self._tutorial(rules))
            return "tutorial"
        if intent == intents.GUIDE:
            return self._send_guide(msg, phone, rules)
        if intent == intents.HR_GUIDE:
            return self._send_hr_guide(msg)
        if intent == intents.REMIND:
            return self._remind(msg, employee)
        if intent == intents.THANKS:
            self._say(msg, f"👍 You're welcome, {first}! Anything else I can help with?")
            return "thanks"
        if intent == intents.CHAT:
            self._say(msg, self._chat(intents.chat_kind(text), first))
            return "small_talk"
        if intent == intents.NO:
            self._say(msg, "👍 OK. Message me any time if you need something.")
            return "ok"
        if intent == intents.HOW_ARE_YOU:
            self._say(msg, f"😊 I'm doing well, thank you for asking, {first}! How can I help you today?\n\n"
                           + intents.MENU)
            return "small_talk"
        if intent == intents.FEELING:
            self._say(msg, f"😊 Good to hear, {first}! What would you like to do?\n\n" + intents.MENU)
            return "small_talk"
        if intent == intents.GREETING:
            now = self._now()
            recent = [t for t in self._hellos.get(phone, []) if now - t < 15 * 60] + [now]
            self._hellos[phone] = recent
            if len(recent) >= 3:                 # hello, hello, hello...: a playful answer and a joke
                self._say(msg, self._joke(phone, f"😄 {first}, aaj itne hello? Lagta hai mood acha hai! "
                                                 "To phir ek joke suno:"))
                return "hello_again"
            salam = any(w in intents.normalise(text) for w in ("salam", "aoa", "assalam", "alaikum", "alikum",
                                                               "alikom", "alekum"))
            hello = "Wa Alaikum Assalam" if salam else "Hello"
            text = (f"👋 {hello} *{first}*! I'm *{self.bot_name()}*, the AI assistant for {strangers.COMPANY} employees.\n"
                    "How are you doing today? 😊\n\nHow can I help you?\n\n" + intents.MENU)
            if not self._send_logo(msg, text):
                self._say(msg, text)
            return "greeted"
        state = self._attendance_state(phone)   # attendance: what ConnectsPlus shows for them right now
        if state in ("present", "checked_in"):
            if state == "checked_in":
                self._say(msg, f"✅ {first}, you are already *checked in* on *{self._app()}* today. "
                               "Please remember to *check out* before you leave.")
                return "already_checked_in"
            self._say(msg, f"✅ {first}, you are already marked *present* today on *{self._app()}*. "
                           "Nothing more to do.")
            return "already_present"
        self._say(msg, f"📲 Please check in on the *{self._app()}* app first.\n\n"   # attendance
                       "Problem with the app or phone? Then check in here instead:\n\n" + self._how(phone, rules))
        return "prompted"

    # ------------------------------------------------------------------ what real employees write (understand.py)
    LOGIN_TIPS = ("1️⃣ Check your internet (Wi-Fi or mobile data)\n"
                  "2️⃣ Update the app from Play Store / App Store\n"
                  "3️⃣ Type your username and password carefully (no extra spaces)\n"
                  "4️⃣ Forgot the password? Tap *Forgot password* and use the OTP to set a new one\n"
                  "5️⃣ Close the app fully, then open it again")

    def _understood(self, msg, phone: str, employee, first: str, text: str, intent, topic) -> str | None:
        """Answers for what employees really write; None: the normal intent handling goes on."""
        login = understand.login_state(text)
        if login == "done":
            self.state.clear_convo(phone)
            self._say(msg, f"🎉 Great, {first}! Glad your login works now. Please *check in* on *{self._app()}* "
                           "now so today counts. 👍")
            return "login_fixed"
        if login == "trouble":
            return self._login_help(msg, phone, employee, first, text)
        if understand.anyone_there(text):
            self._say(msg, f"👋 Yes {first}, I'm here! How can I help you?\n\n" + intents.MENU)
            return "here"
        if understand.pointing(text):
            self._say(msg, f"👀 Thanks {first}. I can't read screenshots yet, so please tell me in a few words "
                           "what is wrong (for example *login not working* or *location not working*), and I'll "
                           "help you or pass it to HR.")
            return "ask_describe"
        hi_first = intents.normalise(text).split()[:1] in (["hi"], ["hello"], ["hey"], ["salam"], ["aoa"])
        if topic == "login" and self._now() - (self.state.convo(phone, CONVO_MAX_AGE_S) or {"ts": 0})["ts"] \
                < TIPS_FOLLOW_S and (intent in (None, intents.APP_PROBLEM, intents.NO, intents.TUTORIAL)
                                 or intent == intents.GREETING and not hi_first) \
                and not understand.only_a_name(text, employee.name or ""):
            self._forward(employee, "Connect app login problem (more details)", text)   # "Kindly check kry"
            self._say(msg, f"🙏 Thanks {first}, I've added this to your login problem for *HR*; they will check "
                           f"your account and get back to you here.\n\n📲 Until then, mark your attendance right "
                           f"here: {self._how_short(self.rules_for(employee))}")
            return "login_more"
        other = understand.more(text)
        if other and (other in understand.FORWARD_KINDS or topic in (None, "clarify", "identify")):
            done = self._more(msg, phone, employee, first, text, other, intent)
            if done:
                return done
        if understand.past_attendance(text):
            self._forward(employee, "Attendance for a past day (missed / forgot)", text)
            rules = self.rules_for(employee)
            self._say(msg, f"📨 {first}, I can't mark a day that is already over, so I've sent this to *HR* to "
                           "fix your attendance for that day. HR will get back to you here.\n\n"
                           f"📲 For *today*, mark it right here: {self._how_short(rules)}")
            return "past_day_forwarded"
        if understand.hr_followup(text):
            self._forward(employee, "Follow-up: still waiting for a reply on an HR request", text)
            self._say(msg, f"📨 Sorry for the wait, {first}! I've passed your message to *HR* so they can check "
                           "your request. They will reply to you here.")
            return "hr_followup"
        question = understand.hr_question(text)
        if question in ("Expense / reimbursement", "Account change") and intent != intents.HR_GUIDE:
            self._forward(employee, f"Question: {question}", text)
            self._say(msg, f"📨 Good question, {first}! *HR* knows this best, so I've sent your question to them. "
                           "They will reply to you here.")
            return "hr_question"
        if understand.not_on_leave(text) and topic != "leave":
            self._say(msg, f"👍 Got it, {first}: you are *not* on leave. Please check in today: "
                           + self._how_short(self.rules_for(employee)))
            return "not_on_leave"
        if understand.already_knows(text):
            self._say(msg, f"👍 Great, {first}! Message me any time if you need help.")
            return "thanks"
        if intent is None and understand.id_or_number(text):
            self._say(msg, f"👍 Thank you {first}, noted. How can I help you?\n\n" + intents.MENU)
            return "noted_number"
        if intent in (None, intents.CHAT) and understand.laugh(text):
            self._say(msg, self._chat("laugh", first))
            return "small_talk"
        if intent in (None, intents.CHAT) and understand.praise(text):
            self._say(msg, self._chat("praise", first))
            return "small_talk"
        if intent in (None, intents.GREETING, intents.NO, intents.THANKS) \
                and understand.only_a_name(text, employee.name or ""):
            told = self.state.told_name(phone)
            if told and understand.wants_rename(text, strict=True):
                self._say(msg, f"👍 Sure! I'll call you *{told.split()[0]}* from now on. How can I help you?\n\n"
                          + intents.MENU)
                return "renamed"
            reply = (f"😊 Nice to meet you, *{first}*! 👋 I'm *{self.bot_name()}*, the AI assistant for "
                     f"{strangers.COMPANY} employees.\n\nHow can I help you?\n\n" + intents.MENU)
            if not self._send_logo(msg, reply):
                self._say(msg, reply)
            return "introduced"
        if (understand.mark_for_me(text) or understand.attendance_failing(text)) \
                and intent in (None, intents.ATTENDANCE, intents.APP_PROBLEM) and not problems.match(text):
            state = self._attendance_state(phone)
            if state in ("present", "checked_in"):
                return None                               # the normal answer: already present
            rules = self.rules_for(employee)
            self._say(msg, f"🙏 No problem, {first}! You can mark your attendance *right here* on WhatsApp:\n\n"
                           + self._how(phone, rules)
                           + f"\n\nIf the *{self._app()}* app shows an error, tell me in a few words (for example "
                             "*login not working* or *location not working*) and I'll help you fix it.")
            return "mark_here"
        return None

    ASK_ID_EVERY_S = 24 * 3600      # ask an unknown number for name + ID at most once a day (no nagging)

    def _identify(self, msg, phone: str, employee, text: str, intent, topic, had_name) -> str | None:
        """A number not saved on the bot phone and not in the portal: ask for the full name and employee ID,
        and save what they send (bot state + the portal's Saved contacts page). None: carry on as usual."""
        if employee.person_id or (employee.name or "").strip():
            return None
        known_id = self.state.told_id(phone)
        if had_name and known_id:
            return None
        waiting = topic == "identify"
        name = self.state.told_name(phone) if self.state.told_name(phone) != had_name else None
        if waiting and not name and not had_name:
            name = understand.loose_name(re.sub(r"\b(employee|emp|id|code|no|number|is|my)\b|\d+", " ", text,
                                                flags=re.I))
            if name:
                self.state.set_name(phone, name)
        emp_id = None if known_id or text in intents.CHOICES else understand.employee_id(text, waiting=waiting)
        if emp_id:
            self.state.set_employee_id(phone, emp_id)
        if name or emp_id:
            try:
                self.api.save_identity(phone, name or "", emp_id or "")
            except Exception as exc:   # noqa: BLE001  (kept in the bot; the next one is sent again)
                log.warning("could not save the identity of %s: %s", mask_phone(phone), str(exc)[:120])
        full_name, full_id = self.state.told_name(phone), self.state.told_id(phone)
        first = next((w for w in (full_name or "").split() if w.lower() not in ("md", "mohd", "engr", "syed")),
                     (full_name or "there").split()[0] if full_name else "there")
        bare = re.sub(r"\b(employee|emp|id|code|no|number)\b|\d+", " ", text, flags=re.I)
        just_identity = (name or emp_id) and (understand.only_a_name(bare) or not bare.strip(" ,.:-/\n")
                                              or understand.id_or_number(text) or waiting
                                              and intent in (None, intents.GREETING, intents.THANKS))
        if (name or emp_id) and full_name and full_id:
            self.state.clear_convo(phone)
            if not just_identity:
                return None                               # saved; now answer what else they asked
            self._say(msg, f"✅ Thank you, *{first}*! I've saved your name and employee ID (*{full_id}*).\n\n"
                           "How can I help you?\n\n" + intents.MENU)
            return "identified"
        if just_identity:
            self.state.set_convo(phone, "identify")
            if full_name:
                self._say(msg, f"😊 Nice to meet you, *{first}*! 👋 Please also send me your *employee ID* "
                               "(for example *12345*), so HR knows who you are.")
                return "ask_employee_id"
            self._say(msg, f"👍 Thank you, I've saved your employee ID *{full_id}*. And your *full name*, please?")
            return "ask_name"
        if intent == intents.GREETING and not waiting \
                and not self.state.app_sent(f"askid:{phone}:{int(self._now() // self.ASK_ID_EVERY_S)}"):
            self.state.mark_app_sent(f"askid:{phone}:{int(self._now() // self.ASK_ID_EVERY_S)}")
            self.state.set_convo(phone, "identify")
            salam = any(w in intents.normalise(text) for w in ("salam", "aoa", "assalam", "alaikum", "alikum"))
            hello = "Wa Alaikum Assalam" if salam else "Hello"
            ask = ("full name" if not full_name else "") + (" and " if not full_name and not full_id else "") \
                + ("*employee ID*" if not full_id else "")
            ask = ask.replace("full name", "*full name*")
            reply = (f"👋 {hello}{' *' + first + '*' if full_name else ''}! I'm *{self.bot_name()}*, the AI assistant "
                     f"for {strangers.COMPANY} employees.\n\nI don't have your details yet. Please send me your "
                     f"{ask}, for example:\n*Ali Khan, ID 12345*")
            if not self._send_logo(msg, reply):
                self._say(msg, reply)
            return "ask_identity"
        return None

    MORE_REPLIES = {
        "salary": "💰 {first}, salary questions are handled by *HR*, so I've sent your message to them. "
                  "They will reply to you here.",
        "leave_balance": "📊 {first}, HR keeps your leave balance, so I've asked them for it. They will reply "
                         "to you here.",
        "leave_status": "📨 {first}, HR decides leave requests. I've reminded them about yours, and I'll message "
                        "you here as soon as they decide.",
        "holiday": "📅 Good question, {first}! HR announces holidays, so I've asked them. They will reply here. "
                   "Until then, please check in as usual.",
        "late": "👍 Thanks for telling me, {first}! I've let *HR* know you'll be late today. Please check in as "
                "soon as you arrive: {how}",
        "early": "👍 Noted, {first}. I've told *HR* you need to leave early. If it is a half or full day off, "
                 "please also apply for leave (menu *3*). Remember to *check out* before you go.",
        "site": "👍 Noted, {first}! I've told *HR* you're working away from the office today. You can still mark "
                "your attendance right here: {how}",
        "contact_hr": "📞 Sure, {first}! I've told *HR* you want to talk to them; they will contact you here soon.",
        "number_change": "📱 Thanks, {first}! I've sent your number change to *HR* so they can update it. If you "
                         "haven't yet, please write your *new number* here.",
        "duty_time": "⏰ Duty times depend on your site and shift, {first}, so I've asked *HR* to tell you yours. "
                     "They will reply to you here.",
    }

    def _more(self, msg, phone: str, employee, first: str, text: str, kind: str, intent) -> str | None:
        """The other everyday questions (understand.MORE). None: not answered here."""
        rules = self.rules_for(employee)
        if kind in understand.FORWARD_KINDS:
            self._forward(employee, understand.FORWARD_KINDS[kind], text)
            reply = self.MORE_REPLIES[kind].format(first=first, how=self._how_short(rules))
            hr = str(self.bot_settings().get("hr_contact") or "").strip()
            if kind == "contact_hr" and hr:
                reply += f"\n\nYou can also reach HR at: *{hr}*"
            self._say(msg, reply)
            return f"hr_{kind}"
        if kind == "app_link":
            self._say(msg, problems.tips(problems.INSTALL, self._app()) + "\n\n" + self._here(phone, rules))
            return "app_link"
        if kind == "datetime":
            now = datetime.now()
            self._say(msg, f"📅 Today is *{now:%A, %d %B %Y}* and the time is *{now:%H:%M}*.")
            return "datetime"
        if kind == "festival":
            t = intents.normalise(text)
            wish = ("🎆 Happy New Year to you too" if "new year" in t else
                    "🎄 Merry Christmas to you too" if "christmas" in t else
                    "🪔 Happy Diwali to you too" if "diwali" in t else "🌙 Khair Mubarak")
            self._say(msg, f"{wish}, {first}! Wishing you and your family lots of happiness. 💚\n\n"
                           "Anything I can help you with today?")
            return "festival"
        if intent not in (None, intents.CHAT) and not kind.startswith("emoji:"):
            return None                       # "ok" stays a thanks, "check" stays attendance...
        if kind == "sorry":
            self._say(msg, f"😊 No problem at all, {first}! How can I help you?")
            return "sorry"
        if kind == "wait":
            self._say(msg, f"👍 Sure, take your time, {first}. I'm here.")
            return "wait"
        if kind == "test":
            self._say(msg, f"✅ Yes {first}, I'm working fine! How can I help you?\n\n" + intents.MENU)
            return "test"
        if kind in ("yes", "emoji:yes", "emoji:smile"):
            self._say(msg, f"👍 Great, {first}! Anything else I can help with? Type *menu* to see everything I "
                           "can do.")
            return "ack"
        if kind == "emoji:thanks":
            self._say(msg, f"🙏 You're welcome, {first}! Anything else I can help with?")
            return "thanks"
        if kind == "emoji:love":
            self._say(msg, self._chat("love", first))
            return "small_talk"
        if kind == "emoji:hi":
            self._say(msg, f"👋 Hello {first}! How can I help you?\n\n" + intents.MENU)
            return "greeted_short"
        return None

    def _forward(self, employee, what: str, text: str) -> None:
        """Put it on the portal's Requests page and send it to HR on WhatsApp."""
        try:
            if employee.person_id:
                self.api.request_help(employee.person_id, "problem", f"[{what}] {text}"[:300])
            else:
                self.api.guest_request(employee.phone, employee.name or "", "problem", f"[{what}] {text}"[:300])
        except Exception as exc:   # noqa: BLE001  (HR still gets the WhatsApp message and sees the chat)
            log.warning("could not save the request from %s: %s", mask_phone(employee.phone), str(exc)[:120])
        self._to_hr(employee, what, text)

    SERVER_CHECK_S = 120            # one server check answers everyone who asks within 2 minutes
    SERVER_ALERT_S = 3600           # tell HR "the Connect server is down" at most once an hour

    def _server_down(self) -> bool:
        """The ConnectsPlus server does not answer (checked at most every SERVER_CHECK_S). False when the bot has
        no ConnectsPlus address (it cannot tell)."""
        if self.connects is None or not hasattr(self.connects, "server_up"):
            return False
        now = self._now()
        last = getattr(self, "_server_seen", None)
        if last is None or now - last[0] >= self.SERVER_CHECK_S:
            try:
                up = bool(self.connects.server_up())
            except Exception:   # noqa: BLE001
                up = False
            self._server_seen = last = (now, up)
            if not up:
                log.warning("ConnectsPlus server is not answering")
        return not last[1]

    def _login_help(self, msg, phone: str, employee, first: str, text: str) -> str:
        """Can't log in to the Connect app: first check the ConnectsPlus server. Down: tell them it is the
        server (not their phone or password). Up: fix steps, the problem to HR, and check in here meanwhile."""
        rules = self.rules_for(employee)
        note = None if text in intents.CHOICES else text
        self.state.set_convo(phone, "login")
        here = f"\n\n📲 Until it works, mark your attendance right here: {self._how_short(rules)}"
        if self._server_down():
            slot = int(self._now() // self.SERVER_ALERT_S)
            if not self.state.app_sent(f"server_down:{slot}"):
                self.state.mark_app_sent(f"server_down:{slot}")
                self._notify("hr_phone", HR_PHONE, "⚠️ *Connect server is not working*\nThe ConnectsPlus server "
                             f"is not answering, so employees cannot log in. First report: {employee.name or ''} "
                             f"(+{employee.phone}).\n\n_Sent by {self.bot_name()}._")
            self._say(msg, f"⚠️ Sorry {first}, the *{self._app()}* server is *not working right now*, so nobody "
                           "can log in at the moment. It is *not* your phone or your password. 🙏\n\n"
                           "Please try again in a little while. HR has been told." + here)
            return "server_down"
        tips = f"🔐 Sorry {first}, let's fix your *{self._app()}* login. Please try this:\n{self.LOGIN_TIPS}\n\n"
        if not employee.person_id:
            try:
                self.api.guest_request(employee.phone, employee.name or "", "login", note)
            except Exception as exc:   # noqa: BLE001
                log.warning("could not save the request from %s: %s", mask_phone(employee.phone), str(exc)[:120])
            self._to_hr(employee, "Connect app login problem (not registered in the portal)", note)
            self._say(msg, tips + "📨 I've also sent your login problem to *HR* so they can check your account. "
                                  "They will get back to you here." + here)
            return "noted_for_hr"
        try:
            res = self.api.request_help(employee.person_id, "login", note[:300] if note else None)
        except ApiError:
            self._say(msg, tips.rstrip() + "\n\n⚠️ I could not reach HR right now. Please try again shortly."
                      + here)
            return "api_error"
        if res.get("already"):
            self._say(msg, tips + "🔐 Your login request is already with the *HR Manager*. "
                                  "I will message you as soon as it is approved." + here)
            return "login_pending"
        log.info("login recovery request from employee %s", employee.person_id)
        self._to_hr(employee, "Connect app login problem", note)
        self._say(msg, tips + "📨 I've also sent your login request to the *HR Manager* for approval; "
                              "I will message you here when it is approved." + here)
        return "login_requested"

    def _checkout_help(self, msg, phone: str, first: str, rules: dict) -> str:
        """ "I want checkout": what ConnectsPlus shows now, then how to check out (only when the duty is over)."""
        state = self._out_state(phone)
        app = self._app()
        if state == "duty_on":
            return self._duty_on(msg, first)
        if state == "check_in":
            self._say(msg, f"🤔 {first}, *{app}* does not show a *check-in* for you today, so there is nothing to "
                           "check out yet. Please check in first.\n\nProblem with the app or phone? Then check in "
                           "here instead:\n\n" + self._how(phone, rules))
            return "checkout_not_checked_in"
        self._say(msg, f"👋 Sure {first}! To *check out*, open *{app}* and press *Check out* (wait until it confirms)."
                       f"\n\nProblem with the app or phone? Send me your {self._what_rules(rules)} here now and I will "
                       "check you out.")
        return "checkout_help"

    def _what_rules(self, rules: dict) -> str:
        return "short video" if rules.get("proof") == "video" else "selfie"

    def _attendance_state(self, phone: str) -> str | None:
        """Today, from ConnectsPlus: not_marked | checked_in (not out yet) | present, or None when it cannot be
        reached. A photo check-in here today counts even before ConnectsPlus shows it."""
        lists = self._api_missing()
        here = self._here_today.get(_tail(phone)) == date.today().isoformat()
        if here and (lists is None or _tail(phone) in lists["in"]):
            return "checked_in"
        if lists is None:
            return None
        if _tail(phone) in lists["in"]:
            return "not_marked"
        return "checked_in" if _tail(phone) in lists["out"] else "present"

    def _confirm_attendance(self, msg, phone: str, first: str) -> str:
        """ "I checked in, can you confirm?" / "am I present?": a real look-up, then yes or no."""
        state = self._attendance_state(phone)
        app = self._app()
        if state == "present":
            self._say(msg, f"✅ Yes {first}, I checked *{app}*: you are marked *present* today. Nothing more to do.")
            return "confirmed_present"
        if state == "checked_in":
            self._say(msg, f"✅ Yes {first}, I checked *{app}*: you are *checked in* today. "
                           "Please remember to *check out* before you leave.")
            return "confirmed_checked_in"
        if state == "not_marked":
            self._say(msg, f"❌ Sorry {first}, I checked *{app}*: it does *not* show a check-in for you today yet.\n\n"
                           f"Please open {app} and check in again (wait until it confirms). Problem with the app? "
                           "Send me a *selfie* here and I will check you in.")
            return "confirmed_not_marked"
        self._say(msg, f"⚠️ Sorry {first}, I cannot reach *{app}* right now to check. Please try again in a few minutes.")
        return "confirm_unavailable"

    _GENERIC = {"i", "i'm", "im", "am", "have", "has", "a", "an", "the", "my", "me", "is", "there", "with", "in", "on",
                "of", "problem", "problems", "issue", "issues", "attendance", "app", "application", "phone", "mobile",
                "can't", "cant", "cannot", "not", "unable", "to", "able", "check", "checkin", "check-in", "in", "mark",
                "please", "help", "sir", "madam", "mujhe", "mera", "meri", "masla", "hai", "he", "me", "mein", "se",
                "nahi", "ho", "raha", "rahi", "kar", "sakta", "sakti", "some", "facing", "got", "having", "it", "this",
                "today", "aaj", "connectsplus", "2", "do", "does", "doing", "work", "working", "what", "why", "hi",
                "hello", "salam", "and", "but", "so", "also", "again", "still"}

    def _described(self, text: str) -> bool:
        """Does the message say what the problem is (beyond "I have a problem with attendance")?"""
        return len([w for w in intents.normalise(text).split() if w not in self._GENERIC]) >= 2

    def _ask_problem(self, first: str) -> str:
        return (f"🙁 Sorry to hear that, {first}. Please tell me your problem in a few words, for example:\n"
                f"• _{self._app()} keeps crashing_\n• _no internet_\n• _location / GPS not working_\n"
                "• _face not recognised_\n• _my phone is broken_\n• _my check-in shows absent_")

    def _sticker(self, msg, group: str | None) -> None:
        """An animated sticker after the reply, every time: a random one of the group, never the same one twice
        in a row for a person. Settings: "stickers": false turns them off. Cosmetic: never stops the reply."""
        send = getattr(msg, "send_sticker", None)
        choices = stickers(group) if group else []
        phone = msg.sender_phone or ""
        if send is None or not choices or not self.bot_settings().get("stickers", True):
            return
        pick = random.choice([c for c in choices if c != self._last_sticker.get(phone)] or choices)
        try:
            self._throttle()
            send(pick.read_bytes())
            self._last_sticker[phone] = pick
            self.chatlog.record(phone, "out", f"[sticker: {pick.stem}]", "text")
        except Exception:   # noqa: BLE001
            log.debug("sticker %s not sent", pick.name, exc_info=True)

    def _sticker_group(self, status: str, text: str = "") -> str | None:
        """Which sticker group fits this reply."""
        if status == "greeted":
            t = intents.normalise(text)
            return "salam" if any(w in t for w in ("salam", "aoa", "assalam", "slam")) else "hello"
        if status == "small_talk":
            intent = intents.classify(text)
            if intent == intents.HOW_ARE_YOU:
                return "howareyou"
            if intent == intents.FEELING:
                return "happy"
            return {"love": "love", "who": "bot", "bye": "bye", "laugh": "laugh"}.get(intents.chat_kind(text), "praise")
        return STATUS_STICKER.get(status)

    def _send_logo(self, msg, caption: str) -> bool:
        """The bot's logo with the caption, as one message. False when it could not be sent (say it as text)."""
        logo = banner() if msg.send_image else None
        if logo is None:
            return False
        try:
            self._throttle()
            msg.send_image(logo, caption)
            self.chatlog.record(msg.sender_phone, "out", caption, "image", media=logo)
            return True
        except Exception:
            log.exception("could not send the logo")
            return False

    def bot_name(self) -> str:
        """The bot's name (portal setting): used in greetings and as its WhatsApp profile name."""
        return (self.bot_settings().get("bot_name") or "Rehnuma").strip()

    def _app(self) -> str:
        return (self.bot_settings().get("app_name") or "Connect").strip()

    def _here(self, phone: str, rules: dict) -> str:
        """The backup: how to check in on WhatsApp (the instructions the welcome message gives)."""
        return ("📲 *Meanwhile, check in here on WhatsApp.*\n"
                "The first photo/video each day checks you in, a later one checks you out.\n\n"
                + self._how(phone, rules))

    def _solve(self, msg, phone: str, employee, text: str, forward_unknown: bool) -> str:
        """Answer a described attendance problem: tips for the app, then how to check in here.
        A problem the bot cannot fix (or does not recognise, when forward_unknown) goes to HR."""
        rules = self.rules_for(employee)
        kind = problems.match(text)
        if (kind is None or kind in problems.FORWARD) and not employee.person_id:
            return self._for_hr(msg, employee, "problem")
        if kind is None or kind in problems.FORWARD:
            try:
                self.api.request_help(employee.person_id, "problem", text[:300])
            except ApiError:
                self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.\n\n"
                          + self._here(phone, rules))
                return "api_error"
            log.info("attendance problem from employee %s sent to HR", employee.person_id)
            self._to_hr(employee, "Attendance problem", text)
            head = (problems.tips(kind, self._app()) if kind else
                    "📝 Thank you for explaining. I could not fix this myself, so I have sent your message to *HR*. "
                    "I will message you when HR has looked at it.")
            self._say(msg, head + "\n\n" + self._here(phone, rules))
            return "problem_forwarded"
        self.state.set_convo(phone, f"tips:{kind}")
        self._say(msg, problems.tips(kind, self._app()) + "\n\n" + self._here(phone, rules)
                  + "\n\n_Still not working after trying this? Just tell me and I will send it to HR._")
        return f"problem_{kind}"

    def _after_tips(self, msg, phone: str, employee, kind: str, text: str) -> str:
        """The reply to the bot's fix steps: it works now, or it still does not (-> HR)."""
        first = (employee.name or "there").split()[0]
        self.state.clear_convo(phone)
        if intents.fixed(text):
            self._say(msg, f"🎉 Great, {first}! Glad it works now. Please check in on *{self._app()}*.")
            return "problem_fixed"
        label = {"crash": "app crashing", "install": "installing the app", "internet": "internet",
                 "location": "location / GPS", "face": "face / camera", "phone": "phone"}.get(kind, kind)
        if not employee.person_id:
            return self._for_hr(msg, employee, "problem")
        try:
            self.api.request_help(employee.person_id, "problem", f"[{label}, fix steps did not help] {text}"[:300])
        except ApiError:
            self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
            return "api_error"
        log.info("attendance problem from employee %s sent to HR (after tips)", employee.person_id)
        self._to_hr(employee, f"Attendance problem: {label} (fix steps did not help)", text)
        self._say(msg, f"🙏 Sorry it still does not work, {first}. I have sent your problem (*{label}*) to *HR*; "
                       "I will message you when HR has looked at it.\n\n"
                       "📲 Until then, please check in here on WhatsApp: just send your "
                       f"{self._what(employee)} now.")
        return "problem_forwarded"

    def _app_checked_in(self, msg, employee) -> str:
        if not employee.person_id:
            return self._for_hr(msg, employee, "message", "app_checkin")
        app = self._app()
        first = (employee.name or 'there').split()[0]
        try:
            state = self.api.app_status(employee.person_id)     # what ConnectsPlus itself shows for today
        except ApiError:
            state = "unknown"
        if state == "not_marked":
            self._say(msg, f"🔎 Sorry {first}, *{app}* does not show a check-in for you today yet.\n"
                           f"Please open {app} and check in again (wait until it confirms). If it does not work, "
                           f"tell me the problem and you can check in here with a {self._what(employee)}.")
            return "app_not_marked"
        try:
            self.api.request_help(employee.person_id, "app_checkin", (msg.text or "")[:300])
        except ApiError:
            self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
            return "api_error"
        if state == "pending_checkout":
            self._say(msg, f"✅ Thank you, {first}! I can see your check-in on *{app}* today, so I will not remind "
                           "you again today.")
            return "app_checked_in"
        self._say(msg, f"👍 Thank you, {first}! I noted that you checked in on "
                       f"*{app}* today, so I will not remind you again today.\n"
                       f"_If it does not show in {app}, tell me and you can check in here._")
        return "app_checked_in"

    def _what(self, employee) -> str:
        return "video selfie" if self.rules_for(employee).get("proof") == "video" else "photo"

    def _how_short(self, rules: dict) -> str:
        return ("send a short *video selfie* turning your head." if rules.get("proof") == "video"
                else "send a clear *photo* of yourself" + (" in full PPE." if rules.get("ppe_required") else "."))

    def _send_leave(self, msg, phone: str, employee, parsed: dict) -> str:
        if not employee.person_id:
            self.state.clear_convo(phone)
            s, e = parsed["start"], parsed["end"]
            when = s.strftime("%a %d %b") + ("" if e == s else f" to {e.strftime('%a %d %b')}")
            return self._for_hr(msg, employee, "leave request", "leave",
                                f"{when} ({parsed['kind']}){': ' + parsed['note'] if parsed.get('note') else ''}")
        try:
            self.api.request_leave(employee.person_id, parsed["start"].isoformat(), parsed["end"].isoformat(),
                                   parsed["kind"], parsed["note"])
        except ImageRejected as exc:
            self.state.clear_convo(phone)
            self._say(msg, f"⚠️ The leave request was not sent: {exc.detail}")
            return "leave_refused"
        except ApiError:
            self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
            return "api_error"
        self.state.clear_convo(phone)
        s, e = parsed["start"], parsed["end"]
        when = s.strftime("%a %d %b") + ("" if e == s else f" to {e.strftime('%a %d %b')}")
        days = (e - s).days + 1
        log.info("leave request from employee %s", employee.person_id)
        self._to_hr(employee, "Leave request", f"{when} ({days} day{'s' if days > 1 else ''}, {parsed['kind']})"
                    + (f": {parsed['note']}" if parsed.get("note") else ""))
        self._say(msg, f"📝 Leave request sent to HR: *{when}* ({days} day{'s' if days > 1 else ''}, {parsed['kind']}).\n"
                       "I will message you when HR decides. Until it is approved, a day without check-in counts as absent.")
        return "leave_requested"

    def _forgot_login(self, msg, employee) -> str:
        if not employee.person_id:
            return self._for_hr(msg, employee, "login problem", "login")
        try:
            note = (msg.text or "").strip()
            res = self.api.request_help(employee.person_id, "login",
                                        None if note in intents.CHOICES else note[:300])
        except ApiError:
            self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
            return "api_error"
        if res.get("already"):
            self._say(msg, "🔐 Your login recovery request is already with the HR Manager. "
                           "I will message you as soon as it is approved.")
            return "login_pending"
        log.info("login recovery request from employee %s", employee.person_id)
        self._to_hr(employee, "Login recovery (forgot login)", None if note in intents.CHOICES else note)
        self._say(msg, "🔐 I sent your login recovery request to the *HR Manager* for approval.\n"
                       "I will message you here when it is approved; then HR will give you your login details.")
        return "login_requested"

    def _guidance(self, rules: dict) -> str:   # kept for phone troubleshooting tips (not used by default)
        if rules.get("proof") == "video":
            how = ("• Open this chat, tap the 📷 camera and *hold* the button to record a 3–10 second video\n"
                   "• Turn your head the way I ask, only you in the video\n")
        else:
            how = "• Open this chat, tap the 📷 camera and take a photo *now* (not from the gallery, not forwarded)\n"
        return ("🛠️ Let's fix it. To mark attendance on WhatsApp:\n" + how +
                "• Good light, face clearly visible, no mask or sunglasses\n"
                "• Send it as a normal photo/video, *not* as a document\n\n"
                "If it still does not work:\n"
                "• Check your internet (mobile data or Wi-Fi) and try again\n"
                "• Update WhatsApp, allow it to use the camera, and restart the phone\n"
                "• Phone broken or no internet? Ask a colleague or your supervisor to take a *crew photo* "
                "with you in it, or tell HR.")

    def _send_guide(self, msg, phone: str, rules: dict) -> str:
        """Step-by-step screenshots of checking in on the app, then the WhatsApp backup."""
        app = self._app()
        pics = guide.steps(app) if msg.send_image else []
        if not pics:
            self._say(msg, self._tutorial(rules))
            return "tutorial"
        self._say(msg, f"📘 *How to mark attendance on {app}* ({len(pics)} steps). Pictures are coming:")
        for data, caption in pics:
            try:
                self._throttle()
                msg.send_image(data, caption)
                self.chatlog.record(msg.sender_phone, "out", caption, "image", media=data)
            except Exception:
                log.exception("could not send a guide picture")
                self._say(msg, self._tutorial(rules))
                return "tutorial"
        self._say(msg, "🕔 At the end of the day open *Attendance* again to *check out*.\n\n"
                       + self._backup_steps(rules)
                       + "\n\nAny other question? Just ask me, e.g. *I am on leave*, *app not working*, "
                         "*forgot login*.")
        return "guide_sent"

    _HR_STEPS = ("1️⃣ Open the *{app}* app (the red *Connects* icon) and wait for it to load.\n"
                 "2️⃣ Tap *Work* at the bottom, then *HR Request*.\n"
                 "3️⃣ Choose the request type: *Change Bank Details*, *Delay Deduction*, *Deduction Refund*, "
                 "*Missed Allowance*, *Add Mobile Allowance*, *Overtime Query*, *Resignation Notice*, "
                 "*Highlight Achievement* or *Grievance*.\n"
                 "4️⃣ Fill in the form and submit. Your past requests are under the 🕘 icon at the top right.")

    def _joke(self, phone: str, intro: str) -> str:
        joke = jokes.pick(self._last_joke.get(phone))
        self._last_joke[phone] = joke
        return f"{intro}\n\n{joke}\n\n_Kuch aur chahiye ho to batao, main hoon na!_ 🙂"

    def _about(self, who: str, first: str) -> str:
        """The people behind the bot (informal on purpose, as the team asked)."""
        if who == "creator":
            return ("😎 Mujhe *Bilal the Great* ne banaya hai! Ye poora unhi ka *vision* hai 🚀\n\n"
                    f"Aur main hoon *{self.bot_name()}*, aapki madad ke liye hamesha hazir 🙂 Batao {first}, "
                    "kya help chahiye?")
        if who == "bilal":
            return ("🌟 *Syed Bilal Akbar*, the one and only *Bilal the Great*! 😎\n"
                    "Awesome level ka banda hai, full jolly aur positive vibes wala bro 🔥\n\n"
                    "Baki details ke liye yaar unko message karlo: *+971565014979*")
        return ("💻 Mere developers hain *Qazi Mubeen* aur *Awais* 🔥\n"
                "Dono awesome level ke bande hain, full jolly bros 😄\n\n"
                "Aur ye sab *Bilal the Great* ka vision hai 🚀")

    def _chat(self, kind: str, first: str) -> str:
        """Friendly answers to small talk; always back to what the bot can help with."""
        bot, company, app = self.bot_name(), strangers.COMPANY, self._app()
        if kind == "love":
            return (f"😊 That's very kind of you, {first}! I'm *{bot}*, the AI assistant for {company} employees, "
                    f"so I'll keep it professional 🙂 I'm always here to help with your attendance and the *{app}* "
                    "app. Anything I can do for you today?")
        if kind == "who":
            return (f"🤖 I'm *{bot}*, the AI assistant for {company} employees. I can help you:\n\n"
                    f"• check in when the *{app}* app or your phone has a problem\n"
                    "• report an attendance problem or a forgotten login\n"
                    "• send a leave request to HR\n"
                    f"• learn the *{app}* app step by step (attendance and HR requests)\n\n"
                    "Just tell me what you need, or type *menu*.")
        if kind == "bye":
            return f"👋 Take care, {first}! Message me any time you need help."
        if kind == "laugh":
            return f"😄 Glad to make you smile, {first}! Anything I can help with?"
        return f"😊 Thank you, {first}! Happy to help. Anything else I can do for you?"

    def _send_hr_guide(self, msg) -> str:
        """Step-by-step screenshots of sending an HR request on the app."""
        app = self._app()
        pics = guide.hr_steps(app) if msg.send_image else []
        if not pics:
            self._say(msg, f"📝 *How to send an HR request on {app}*\n\n" + self._HR_STEPS.format(app=app))
            return "hr_guide_text"
        self._say(msg, f"📝 *How to send an HR request on {app}* ({len(pics)} steps). Pictures are coming:")
        for data, caption in pics:
            try:
                self._throttle()
                msg.send_image(data, caption)
                self.chatlog.record(msg.sender_phone, "out", caption, "image", media=data)
            except Exception:
                log.exception("could not send an HR guide picture")
                self._say(msg, self._HR_STEPS.format(app=app))
                return "hr_guide_text"
        self._say(msg, "That's it 👍 HR will reply to your request on the app.\n\n"
                       "Any other question? Just ask me, e.g. *I am on leave*, *app not working*, *forgot login*.")
        return "hr_guide_sent"

    def _backup_steps(self, rules: dict) -> str:
        if rules.get("proof") == "video":
            step = "2️⃣ I reply with how to turn your head. Record a short *video selfie* doing that.\n"
        else:
            ppe = ", ".join(PPE_NAMES.get(k, k) for k in rules.get("ppe_required") or [])
            step = ("2️⃣ Send a clear *photo* of yourself" + (f", full body, wearing your {ppe}" if ppe else "")
                    + (". A crew photo of the whole team also works" if rules.get("group_photos") else "") + ".\n")
        return ("📲 *App or phone not working?* Use this WhatsApp chat instead:\n"
                "1️⃣ Open this chat.\n" + step +
                "3️⃣ I reply ✅ with your check-in time.\n"
                "4️⃣ At the end of the day send again to *check out*.")

    def _tutorial(self, rules: dict) -> str:
        if rules.get("proof") == "video":
            step = "2️⃣ I reply with how to turn your head. Record a short *video selfie* doing that.\n"
        else:
            ppe = ", ".join(PPE_NAMES.get(k, k) for k in rules.get("ppe_required") or [])
            step = ("2️⃣ Send a clear *photo* of yourself" + (f", full body, wearing your {ppe}" if ppe else "")
                    + (". A crew photo of the whole team also works" if rules.get("group_photos") else "") + ".\n")
        return ("📘 *How to mark attendance*\n\n"
                f"✅ *First choice:* check in on the *{self._app()}* app when you arrive, and check out there "
                "when you leave.\n\n"
                "📲 *App or phone not working?* Use this WhatsApp chat instead:\n"
                "1️⃣ Open this chat.\n" + step +
                "3️⃣ I reply ✅ with your check-in time.\n"
                "4️⃣ At the end of the day send again to *check out*.\n\n"
                "Also just tell me in your own words:\n"
                "• on leave (e.g. *sick today*) ➜ I send your leave request to HR\n"
                "• a problem with the app or phone ➜ I help you fix it\n"
                f"• checked in on {self._app()} ➜ I stop the reminders for today\n"
                "• forgot your login ➜ I ask the HR Manager\n"
                f"• *6* ➜ step-by-step pictures of checking in on {self._app()}\n"
                f"• *7* ➜ how to send an HR request on {self._app()} (bank details, allowance, overtime, "
                "resignation, grievance ...)\n"
                "• *remind 07:30* ➜ your own reminder time")

    def leave_followups(self, send: Callable[[str, str], None]) -> int:
        """Follow up with employees who said they are on leave but did not send the request yet."""
        now = self._now()
        hour = time.localtime(now).tm_hour
        if not FOLLOW_HOURS[0] <= hour < FOLLOW_HOURS[1]:
            return 0
        sent = 0
        for phone, done, last in self.state.convos("leave", CONVO_MAX_AGE_S):
            if done >= LEAVE_MAX_FOLLOWUPS or now - last < LEAVE_FOLLOW_EVERY_S:
                continue
            try:
                self._throttle()
                send(phone, "📝 Reminder: you told me you are on leave, but the leave request is not sent yet. "
                            "Until you apply, the day counts as *absent*.\n\n" + commands.LEAVE_HELP)
            except Exception:
                log.exception("could not send a leave follow-up to %s", mask_phone(phone))
                continue
            self.state.note_followup(phone, now)
            sent += 1
        return sent

    def _remind(self, msg: IncomingText, employee) -> str:
        cmd = commands.parse_remind(msg.text)
        if isinstance(cmd, str):
            self._say(msg, cmd)
            return "remind_help"
        if not employee.person_id:
            return self._for_hr(msg, employee, "reminder request", "reminder")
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

    @staticmethod
    def _problem_caption(cap: str) -> bool:
        """The words with a photo describe a problem ("ye login NAHI ho Rahi hai"): it is a screenshot."""
        return bool(understand.login_state(cap) == "trouble" or understand.attendance_failing(cap)
                    or understand.hr_followup(cap) or understand.hr_question(cap)
                    or intents.classify(cap) in (intents.APP_PROBLEM, intents.FORGOT_LOGIN, intents.LEAVE)
                    or problems.match(cap))

    def _caption_text(self, msg: IncomingImage, phone: str, cap: str) -> str:
        """Answer the words that came with a screenshot, like a text message."""
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        if employee is None:
            if not (self.cfg.reply_to_unauthorized and phone):
                self.state.touch(phone)
                return "unauthorized"
            employee = self._guest(phone)
        self.state.touch(phone)
        if not self._text_allowed(phone):
            self._wait_note(msg, phone)
            return "rate_limited"
        self._safe(msg.read)
        text_msg = IncomingText(msg.msg_id, phone, cap, False, False, msg.reply, msg.read, msg.typing, None,
                                msg.timestamp, msg.send_sticker)
        status = self._converse(text_msg, phone, employee)
        self._sticker(msg, self._sticker_group(status, cap))
        return status

    def _not_employee(self, msg, phone: str) -> None:
        """A number that is not on the employee list: answer what they asked (strangers.py), every message,
        within the per-number reply limit (MAX_TEXT_REPLIES_PER_HOUR)."""
        self.state.touch(phone)          # wrote to the bot: may get ConnectsPlus reminders (see _app_send)
        if not (self.cfg.reply_to_unauthorized and phone) or not self._text_allowed(phone):
            return
        cfg = self.bot_settings()
        media = ("video" if msg.is_video else "photo") if isinstance(msg, IncomingImage) else ""
        self._safe(msg.read)
        self._say(msg, strangers.reply(getattr(msg, "text", "") or "", self.bot_name(),
                                       str(cfg.get("hr_contact") or ""), media))

    def _wait_note(self, msg, phone: str) -> None:
        """Over the hourly reply limit: say so once (then quiet until the hour is over), so it never looks broken."""
        hist = self._text_log.get(phone) or []
        if not hist or self._waited.get(phone, 0) >= hist[0]:
            return                                   # already told during this block
        self._waited[phone] = self._now()
        wait_min = max(1, int((hist[0] + 3600 - self._now()) // 60) + 1)
        self._safe(msg.read)
        self._say(msg, f"⏳ You have sent a lot of messages in a short time, so I need a short break. "
                       f"Please try again in about *{wait_min} minutes*. To check in, you can still send your "
                       "selfie now. 🙂")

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
        self.chatlog.record(phone, "in", f"{msg.lat:.5f},{msg.lon:.5f}", "location")
        if self._old(msg):
            self.state.touch(phone)
            return "old"
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        if employee is None:
            log.warning("location from unauthorized sender %s", mask_phone(phone) if phone else "unknown")
            self.state.touch(phone)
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
        self.chatlog.record(phone, "in", msg.caption, "video" if msg.is_video else "photo", ref=msg.msg_id, hold=True)
        if self._old(msg):                     # sent while the bot was off: no check-in, no answer
            self.state.touch(phone)
            self.state.finish_message(msg.msg_id, phone, "old")
            return "old"
        try:
            cap = (msg.caption or "").strip()
            if cap and not msg.is_video and self._problem_caption(cap):
                status = self._caption_text(msg, phone, cap)   # a screenshot of a problem, not a selfie
                return status
            status = self._process(msg, phone)
            self._sticker(msg, STATUS_STICKER.get(status) if status in ("marked", "checked_out", "registered")
                          else None)
        except Exception:
            log.exception("unexpected error for message %s", msg.msg_id)
            self._say(msg, "⚠️ Something went wrong. Please try again later.")
        finally:
            self._log_media(msg, status)
            self._safe(msg.typing, False)
            self.state.finish_message(msg.msg_id, phone, status)
        return status

    def _log_media(self, msg: IncomingImage, status: str) -> None:
        """Put the photo/video itself on the Chats page: the one the check used, or (for an employee's message
        turned away before it was downloaded, e.g. forwarded) downloaded now. Never for unknown numbers."""
        try:
            limit = self.cfg.max_video_bytes if msg.is_video else self.cfg.max_image_bytes
            if (status not in ("unauthorized", "error") and not self.chatlog.has_media(msg.msg_id)
                    and msg.declared_size <= limit):
                data = msg.download()
                if len(data) <= limit:
                    self.chatlog.attach(msg.msg_id, data)
        except Exception:   # noqa: BLE001  (only for the Chats page)
            log.debug("could not keep the %s for the chat log", "video" if msg.is_video else "photo", exc_info=True)
        finally:
            self.chatlog.release(msg.msg_id)

    def _process(self, msg: IncomingImage, phone: str) -> str:
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        tag = mask_phone(phone) if phone else "unknown"
        what = "video" if msg.is_video else "photo"
        if employee is None and phone:
            done = self._self_register(msg, phone)
            if done is not None:
                return done
        if employee is None:
            log.warning("%s from unauthorized sender %s", what, tag)
            self._not_employee(msg, phone)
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

        expect, stop = self._photo_plan(msg, phone, (employee.name or "there").split()[0])
        if stop:                       # ConnectsPlus: attendance already complete today
            return stop
        turns = None
        need_video = self.rules_for(employee).get("proof") == "video"
        if msg.is_video:
            turns = self.state.challenge(phone, self.cfg.challenge_ttl_s)
            if turns is None:
                if not need_video:
                    self._say(msg, "📸 A *photo* is enough. Please send a photo instead.")
                    return "video_not_needed"
                self._say(msg, "⏰ I need a new video with the head turns I ask for.\n\n" + self._new_challenge(phone))
                return "no_challenge"
            if msg.duration_s and msg.duration_s > self.cfg.max_video_seconds:
                self._say(msg, _LIVENESS_REPLIES["too_long"] + "\n\n" + self._new_challenge(phone))
                return "too_long"
        elif need_video:
            self._say(msg, "🎥 Please send a short *video* to make sure it is really you.\n\n"
                      + self._new_challenge(phone))
            return "liveness_required"

        limit = self.cfg.max_video_bytes if msg.is_video else self.cfg.max_image_bytes
        if msg.declared_size > limit:
            self._say(msg, f"⚠️ The {what} is too large.")
            return "too_large"
        self._safe(msg.typing, True)   # "typing..." while the face is checked
        try:
            data = msg.download()
            self.chatlog.attach(msg.msg_id, data)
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
        return self._submit(msg, phone, employee, _Pending(data, kind, turns, digest, self._now(), expect))

    def _self_register(self, msg: IncomingImage, phone: str) -> str | None:
        """A number saved on the bot phone (Saved contacts) but not registered yet: its selfie registers the face,
        then the same photo marks attendance. None = not allowed: answer as for any other number."""
        tag = mask_phone(phone)
        try:
            self.api.self_register(phone)                  # may this number register?
        except ImageRejected:
            return None                                    # not saved on the bot phone, or registered already
        except ApiError:
            log.warning("self-registration check failed for %s", tag)
            return None
        self.state.touch(phone)
        self._safe(msg.read)
        selfie = ("📸 To register for attendance, please take a *new selfie photo* now with the WhatsApp camera "
                  "(not a video, not forwarded):\n1️⃣ Only you in the photo\n2️⃣ Face the camera, good light")
        limit = self.cfg.max_image_bytes
        if msg.is_video or (msg.is_forwarded and self.cfg.reject_forwarded) or msg.declared_size > limit:
            self._say(msg, selfie)
            return "register_selfie_needed"
        self._safe(msg.typing, True)
        try:
            data = msg.download()
            kind = validate_image(data, limit)
        except InvalidImage:
            self._say(msg, selfie)
            return "register_selfie_needed"
        except Exception:
            log.exception("download failed for %s", msg.msg_id)
            self._say(msg, "⚠️ Could not download the photo. Please send it again.")
            return "download_failed"
        try:
            out = self.api.self_register(phone, data, kind)
        except ImageRejected as exc:
            if exc.status == 422:
                self._say(msg, "🙂 I could not see one clear face in that photo.\n\n" + selfie
                          + "\n\n_Was it a screenshot of a problem? Then tell me in a few words what is wrong, "
                            "for example *login not working*._")
                return "register_no_face"
            return None
        except ApiError:
            log.warning("self-registration failed for %s", tag)
            self._say(msg, "⚠️ I could not register you right now. Please try again in a few minutes.")
            return "register_failed"
        first = (out.get("name") or "").split(" ")[0] or "there"
        log.info("%s registered from WhatsApp as person %s", tag, out.get("person_id"))
        self._say(msg, f"✅ Welcome, {first}! You are now *registered* with this photo. "
                       "From now on, send a selfie here to mark your attendance.")
        self._sticker(msg, "registered")
        self.employees.reload()
        if self.employees.lookup(phone) is None:
            return "registered"
        return self._process(msg, phone)               # the same photo checks them in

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
    @staticmethod
    def with_logo(send: Callable[[str, str], None],
                  send_image: Callable[[str, bytes, str], None] | None) -> Callable[[str, str], None]:
        """send(phone, text) that sends the text as the caption of the logo (one message); plain text when there
        is no logo or no way to send pictures, or the picture could not be sent."""
        logo = banner() if send_image else None
        if logo is None:
            return send

        def remind(phone: str, text: str) -> None:
            try:
                send_image(phone, logo, text)
            except Exception:
                log.exception("could not send the logo to %s; sending the text alone", mask_phone(phone))
                send(phone, text)
        return remind

    def run_outbox(self, send: Callable[[str, str], None],
                   send_image: Callable[[str, bytes, str], None] | None = None,
                   lookup: Callable[[list[str]], dict[str, bool]] | None = None,
                   send_bulk: Callable[[str, str], None] | None = None) -> int:
        """Send due reminders, HR decisions and leave follow-ups. send(phone, text); with send_image(phone, image,
        caption), every reminder comes with the logo. Only to employees who wrote to
        the bot within contact_days (writing first to someone who never did is what gets numbers
        banned), at most OUTBOX_MAX_PER_RUN per run, with random pauses. Returns messages sent."""
        plain, remind_raw = send, self.with_logo(send, send_image)
        pic = banner() if remind_raw is not send else None

        def send(phone: str, text: str) -> None:
            plain(phone, text)
            self.chatlog.record(phone, "out", text)

        def remind(phone: str, text: str) -> None:
            remind_raw(phone, text)
            self.chatlog.record(phone, "out", text, "image" if pic else "text", media=pic)
        try:
            box = self.api.outbox()
        except ApiError as exc:
            log.warning("could not read the outbox: %s", exc)
            return 0
        self.sync_request = box.get("sync_request")
        done, sent = [], 0
        self.employees.reload_if_changed()
        missing = self._api_missing() if any(m.get("kind") in ("in", "out") or str(m.get("text", "")).startswith("⏰")
                                            for m in box.get("messages") or []) else None
        for m in (box.get("messages") or [])[:OUTBOX_MAX_PER_RUN]:
            phone = m.get("phone") or ""
            # Only numbers saved on the bot phone or people who chatted with the bot at least once (never a
            # stranger: that is what gets a WhatsApp number banned). contact_days no longer limits them.
            known = self.state.chatted(phone)         # only people who chatted with the bot (Saved contacts page)
            kind = m.get("kind") or ("in" if str(m.get("text", "")).startswith("⏰") and "check out" not in
                                      str(m.get("text", "")) else "out" if str(m.get("text", "")).startswith("⏰")
                                      else None)
            once = self._once_key(kind, phone)
            # A reminder follows only the ConnectsPlus API: check-in only if it lists the person as not checked in,
            # check-out only if it lists them as checked in and not out. ConnectsPlus unreachable: no reminder.
            api_ok = kind not in ("in", "out") or (missing is not None and _tail(phone) in missing[kind])
            if ((self.employees.lookup(phone) is None and not m.get("guest")) or not known or not api_ok
                    or (once and self.state.app_sent(once))):
                done.append({"id": m["id"], "result": "skipped"})    # (or already reminded today)
                continue
            if sent:
                self._sleep(random.uniform(*OUTBOX_GAP_S))
            try:
                self._throttle()
                (remind if m["text"].startswith("⏰") else send)(phone, m["text"])   # reminders: with the logo
            except Exception as exc:   # noqa: BLE001
                done.append({"id": m["id"], "result": "failed"})      # failed: the portal offers it again
                if self._offline(exc) or self._rate_limited(exc):
                    log.warning("WhatsApp is not sending now (%s): the rest waits for the next run", str(exc)[:80])
                    break
                log.exception("could not send a reminder to %s", mask_phone(phone))
                continue
            if once:
                self.state.mark_app_sent(once)
            sent += 1
            done.append({"id": m["id"], "result": "sent"})
        if done:
            try:
                self.api.outbox_sent(done)
            except ApiError as exc:
                log.warning("could not report sent reminders: %s", exc)
        sent += self.leave_followups(remind)
        self._lookup = lookup or self._lookup
        bulk_raw = send_bulk or plain

        def bulk(phone: str, text: str) -> None:       # app reminders: plain text, no logo or typing pause
            bulk_raw(phone, text)
            self.chatlog.record(phone, "out", text)
        sent += self.app_reminders(bulk, OUTBOX_MAX_PER_RUN - sent)
        if sent:
            log.info("sent %d reminder/notice message(s)", sent)
        return sent

    def app_reminders(self, send: Callable[[str, str], None], limit: int = OUTBOX_MAX_PER_RUN) -> int:
        """Remind everyone on ConnectsPlus (see app_reminders.py): check-in for people not checked in,
        check-out for people present. Returns messages sent."""
        cfg = self.bot_settings()
        if self.connects is None or limit <= 0 or not cfg.get("reminders", True) or not cfg.get("app_reminders"):
            return 0
        now = datetime.fromtimestamp(self._now())
        if now.weekday() not in (cfg.get("work_days") or WORK_DAYS):
            return 0                       # an off day (Sunday): no reminders
        window = int(cfg.get("window_min") or 180)
        if app_reminders.checkout_due(now, cfg.get("check_out") or "17:00", window):
            return self._app_send(send, limit, f"{now.date()}:out", self.connects.pending_checkout,
                                  lambda p, app: app_reminders.checkout_text(str(p.get("name") or ""), app), "check-out",
                                  "out")
        rounds = sorted(cfg.get("reminder_times") or [])[:max(1, int(cfg.get("app_reminder_rounds") or 1))]
        due = app_reminders.due_round(now, rounds, window)
        if due is None:
            return 0
        i, count, t = due
        return self._app_send(send, limit, f"{now.date()}:{t.strftime('%H%M')}", self.connects.not_marked,
                              lambda p, app: app_reminders.text(str(p.get("name") or ""), app, i, count, t),
                              f"check-in round {i + 1}/{count}")

    def _api_missing(self) -> dict[str, set[str]] | None:
        """{"in": phones ConnectsPlus lists as not checked in, "out": ... as checked in, not out} (last 9 digits),
        or None when ConnectsPlus is off or cannot be reached."""
        if self.connects is None:
            return None
        try:
            not_marked, pending = self.connects.lists()
        except Exception as exc:   # noqa: BLE001
            log.warning("ConnectsPlus unreachable: reminders wait (%s)", str(exc)[:80])
            return None
        return {"in": {_tail(app_reminders.person_phone(p)) for p in not_marked} - {""},
                "out": {_tail(app_reminders.person_phone(p)) for p in pending} - {""}}

    def _once_key(self, kind: str | None, phone: str) -> str | None:
        """Each person gets at most one check-in ("in") and one check-out ("out") reminder a day, whichever way
        it is sent (portal reminder, ConnectsPlus reminder, or a send HR asked for)."""
        if kind not in ("in", "out") or not phone:
            return None
        return f"{datetime.fromtimestamp(self._now()).date()}:{kind}:{phone}"

    def send_checkout_now(self, send: Callable[[str, str], None]) -> list[str]:
        """HR asked for it once: the check-out reminder to everyone ConnectsPlus lists as checked in but not
        checked out (see _send_now)."""
        return self._send_now(send, "out")

    def send_checkin_now(self, send: Callable[[str, str], None]) -> list[str]:
        """HR asked for it once: the "check-in is missing" reminder to everyone ConnectsPlus lists as not
        checked in (see _send_now)."""
        return self._send_now(send, "in")

    def _send_now(self, send: Callable[[str, str], None], kind: str) -> list[str]:
        """One reminder now to the people on a ConnectsPlus list (kind "out": pendingCheckout, "in": notMarked)
        whose number is saved on the bot phone (or who wrote to the bot). Nobody else. Each person at most once
        a day per kind (the scheduled rounds skip them). Returns the numbers sent to."""
        what = "check-out" if kind == "out" else "check-in"
        if self.connects is None:
            return []
        try:
            people = self.connects.pending_checkout() if kind == "out" else self.connects.not_marked()
        except Exception as exc:   # noqa: BLE001
            log.warning("%s now: could not read ConnectsPlus: %s", what, exc)
            return []
        app = (self.bot_settings().get("app_name") or "Connect").strip()
        day = datetime.fromtimestamp(self._now()).date()
        done = []
        for p in people:
            phone = app_reminders.intl_phone(app_reminders.person_phone(p), self.cfg.default_country_code)
            key = f"{day}:{kind}:{phone}"          # the same "once a day" mark as every other reminder
            if (not phone or phone in done or self.state.app_sent(key)
                    or not self.state.chatted(phone)):
                continue
            name = str(p.get("name") or "")
            text = app_reminders.checkout_text(name, app) if kind == "out" else app_reminders.text(name, app, 1, 2)
            if done:
                self._sleep(random.uniform(*APP_GAP_S))
            try:
                self._throttle()
                send(phone, text)
            except Exception as exc:   # noqa: BLE001
                log.warning("%s now: could not send to %s: %s", what, mask_phone(phone), str(exc)[:120])
                continue
            self.state.mark_app_sent(key)
            self.chatlog.record(phone, "out", text)
            done.append(phone)
        log.info("%s now: sent to %d of %d people", what, len(done), len(people))
        return done

    def load_phone_contacts(self, fetch: Callable[[], dict[str, str]]) -> int:
        """Read the contacts HR saved on the bot phone ({phone: name}, every CONTACTS_EVERY_S): ConnectsPlus
        reminders go only to them and to people who wrote to the bot. Returns how many there are."""
        if self._now() < self._contacts_next:
            return -1
        self._contacts_next = self._now() + CONTACTS_EVERY_S
        try:
            found = fetch()
        except Exception as exc:   # noqa: BLE001  (keep the last list)
            log.warning("could not read the bot phone's contacts: %s", str(exc)[:160])
            return -1
        if not found:
            return 0                       # contacts not synced yet: keep the last list
        self.state.replace_saved_contacts(found)
        log.info("bot phone contacts: %d saved number(s)", len(found))
        try:
            items = {p: {"phone": p, "name": n, "at": ts, "chatted": True, "saved": False}
                     for p, n, ts in self.state.wa_contacts()}                                         # chats
            for p, n in found.items():                                                                 # saved
                old = items.get(p) or {"at": self._now(), "chatted": False}
                items[p] = {**old, "phone": p, "name": n, "saved": True}
            self.api.save_contacts(list(items.values()), replace=True)       # the whole list, fresh
        except Exception as exc:   # noqa: BLE001
            log.warning("could not send the bot phone's contacts to the portal: %s", str(exc)[:120])
        return len(found)

    def contacts_sync_requested(self) -> bool:
        try:
            return bool(self.api.contacts_sync().get("pending"))
        except Exception:   # noqa: BLE001  (an older portal, or it is down)
            return False

    def sync_contacts(self, fetch_saved: Callable[[], dict[str, str]],
                      fetch_chats: Callable[[], list[tuple[str, str, float]]]) -> tuple[int, int]:
        """HR pressed Sync: read WhatsApp now, the bot phone's saved contacts and everyone who wrote to the bot,
        and send the whole list to the portal. Returns (saved, chatted)."""
        chats = []
        try:
            chats = fetch_chats()
        except Exception as exc:   # noqa: BLE001
            log.warning("sync: could not read the chats: %s", str(exc)[:120])
        for phone, name, ts in chats:
            self.state.save_wa_contact(phone, name, ts)
        self._contacts_next = 0.0                       # read the saved contacts now, then send the whole list
        saved = max(self.load_phone_contacts(fetch_saved), 0)
        note = f"{len(chats)} people who chatted with the bot, {saved} numbers saved on the phone"
        log.info("contacts sync: %s", note)
        try:
            self.api.contacts_sync_done(note)
        except Exception as exc:   # noqa: BLE001
            log.warning("could not report the contacts sync: %s", str(exc)[:120])
        return saved, len(chats)

    def remember_contacts(self, found: list[tuple[str, str, float]]) -> None:
        """Private chats read from WhatsApp after the QR scan (wa_adapter.history_contacts): keep each number and
        name (they may now get ConnectsPlus reminders) and send them to the portal."""
        for phone, name, ts in found:
            self.state.save_wa_contact(phone, name, ts)
        log.info("WhatsApp chats: %d people who wrote to the bot remembered", len(found))
        try:
            self.api.save_contacts([{"phone": p, "name": n, "at": ts, "chatted": True} for p, n, ts in found])
        except Exception as exc:   # noqa: BLE001  (kept in the bot either way)
            log.warning("could not send WhatsApp contacts to the portal: %s", str(exc)[:120])

    def _load_senders(self) -> None:
        """Once a day, remember every number that ever wrote to the bot (the portal's chat history), so people
        who wrote before the bot kept track of it still get their reminders."""
        today = datetime.fromtimestamp(self._now()).date().isoformat()
        if self._senders_day == today:
            return
        try:
            phones = self.api.chat_senders()
        except Exception as exc:   # noqa: BLE001  (the bot's own record still works)
            log.warning("could not read who wrote to the bot from the portal: %s", str(exc)[:120])
            return
        for p in phones:
            if self.state.last_contact(p) is None:
                self.state.touch(p, 1.0)          # wrote at some time (exact time unknown)
        self._senders_day = today

    def _check_numbers(self, phones: list[str]) -> dict[str, bool]:
        """{phone: on WhatsApp?}: looked up in bulk once a day (a few requests for hundreds of numbers),
        so sending needs no lookup per message. {} for unknown numbers when the lookup is not possible."""
        today = datetime.fromtimestamp(self._now()).date().isoformat()
        new = [p for p in phones if self._on_wa.get(p, ("",))[0] != today]
        if new and self._lookup is not None:
            try:
                found = self._lookup(new)
                for p in new:
                    if p in found:
                        self._on_wa[p] = (today, found[p])
                log.info("looked up %d number(s) on WhatsApp: %d not on WhatsApp", len(new),
                         sum(1 for p in new if found.get(p) is False))
            except Exception as exc:   # noqa: BLE001  (only a speed-up: send without it)
                log.warning("bulk number lookup failed: %s", str(exc)[:120])
                if self._rate_limited(exc):
                    self._app_next = self._now() + APP_BACKOFF_S
        wanted = set(phones)
        return {p: v for p, (day, v) in self._on_wa.items() if day == today and p in wanted}

    @staticmethod
    def _offline(exc: Exception) -> bool:
        """The bot itself cannot send (not connected / logged out), so it is nobody's number at fault."""
        t = str(exc).lower()
        return any(w in t for w in ("not connected", "websocket", "device jid", "logged out", "not logged in",
                                    "connection closed", "no session", "timed out", "timeout"))

    @staticmethod
    def _rate_limited(exc: Exception) -> bool:
        text = str(exc).lower()
        return "429" in text or "rate" in text and "limit" in text or "too many" in text

    def _app_send(self, send, limit: int, round_key: str, fetch, make_text, what: str, kind: str = "in") -> int:
        """Send make_text(person, app) once to each person fetch() returns who is not on the bot's employee list,
        APP_BATCH at a time (one batch every APP_BATCH_EVERY_S) until everyone is covered. When WhatsApp limits
        the number (429) the batch stops and the rest are tried again after APP_BACKOFF_S."""
        done_key = f"{round_key}:done"
        if self.state.app_sent(done_key) or self._now() < self._app_next:
            return 0
        limit = min(limit, APP_BATCH)
        try:
            people = fetch()
        except Exception as exc:   # noqa: BLE001  (ConnectsPlus down: try again next minute)
            log.warning("could not read ConnectsPlus: %s", exc)
            return 0
        app = (self.bot_settings().get("app_name") or "Connect").strip()
        self.employees.reload_if_changed()
        self._load_senders()
        todo = []
        for p in people:
            phone = app_reminders.intl_phone(app_reminders.person_phone(p), self.cfg.default_country_code)
            known = self.state.chatted(phone)         # only people who chatted with the bot (Saved contacts page)
            if (phone and self.employees.lookup(phone) is None and known
                    and not self.state.app_sent(f"{round_key}:{phone}")
                    and not self.state.app_sent(self._once_key(kind, phone))):
                todo.append((p, phone))
            # Left out: bad numbers, people the portal reminds, and numbers that are neither saved in the bot phone's
            # contacts (load_phone_contacts) nor wrote to it: messages to unknown numbers get it banned.
        on_wa = self._check_numbers([ph for _, ph in todo])
        if self._now() < self._app_next:         # the lookup was limited (429): wait, then go on
            return 0
        sent, left = 0, False
        for p, phone in todo:
            key = f"{round_key}:{phone}"
            if on_wa.get(phone) is False:        # not on WhatsApp: nothing to send, ever
                self.state.mark_app_sent(key)
                continue
            if sent >= limit:
                left = True
                break
            if sent:
                self._sleep(random.uniform(*APP_GAP_S))
            try:
                self._throttle()
                send(phone, make_text(p, app))
            except Exception as exc:   # noqa: BLE001
                if self._rate_limited(exc):        # not this person's fault: try them again after a pause
                    log.warning("WhatsApp is limiting the number (too many requests): pausing %s reminders for "
                                "%d min", what, APP_BACKOFF_S // 60)
                    self._app_next = self._now() + APP_BACKOFF_S
                    log.info("app %s reminders: %d sent in this batch, paused", what, sent)
                    return sent
                if self._offline(exc):             # the bot is not connected: nobody is marked, retry in a minute
                    log.warning("WhatsApp is not connected: app %s reminders wait (%d sent)", what, sent)
                    self._app_next = self._now() + 60
                    return sent
                log.warning("could not send an app reminder to %s: %s", mask_phone(phone), str(exc)[:120])
            self.state.mark_app_sent(key)       # sent, or this number cannot get it: never twice in one round
            self.state.mark_app_sent(self._once_key(kind, phone))
            sent += 1
        if left:
            self._app_next = self._now() + APP_BATCH_EVERY_S
        else:
            self.state.mark_app_sent(done_key)
        log.info("app %s reminders: %d message(s)%s", what, sent, ", more in the next batch" if left else ", all done")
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
                marked = self.api.mark(path, item.kind, source=f"WA +{phone}", **fields, expect=item.expect)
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
            self._say(msg, "🎥 Please send a short *video selfie* instead.\n\n" + self._new_challenge(phone))
            return "video_required"
        entry = self._own_entry(marked, employee.person_id)
        if entry is None:
            log.error("mark response did not confirm employee %s: %s", employee.person_id, marked.get("attendance"))
            self._say(msg, "⚠️ Attendance could not be confirmed. Please contact HR.")
            return "unconfirmed"
        self.state.remember_image(item.digest, phone)
        self.state.clear_challenge(phone)
        return self._confirm(msg, entry, marked, employee.person_id)

    def _out_state(self, phone: str) -> str | None:
        """For checking out, from ConnectsPlus: check_in (not checked in yet) | check_out (in "pendingCheckout":
        their duty time is over, they may check out) | duty_on (checked in, duty not over yet; or already checked
        out) | None (ConnectsPlus not reachable)."""
        lists = self._api_missing()
        if lists is None:
            return None
        tail = _tail(phone)
        if tail in lists["out"]:
            return "check_out"
        here = self._here_today.get(tail) == date.today().isoformat()   # checked in with a photo minutes ago
        return "check_in" if tail in lists["in"] and not here else "duty_on"

    def _duty_on(self, msg, first: str) -> str:
        self._say(msg, f"⏳ {first}, your *duty time is not over* yet, so I can't check you out now.\n\n"
                       f"Please *check out* when your job time is complete (send your selfie here, or use "
                       f"*{self._app()}*). If you have already checked out today, there is nothing more to do. 💼")
        self._sticker(msg, "dutyon")
        return "duty_not_over"

    def _photo_plan(self, msg, phone: str, first: str) -> tuple[str | None, str | None]:
        """Ask ConnectsPlus before a photo is checked: (expect, stop). expect: check_in | check_out (only for people
        in "pendingCheckout") | None (ConnectsPlus not reachable: the portal decides). stop: a status when the
        photo is not used (checked in, duty not over yet)."""
        state = self._out_state(phone)
        if state == "duty_on":
            return None, self._duty_on(msg, first)
        return state, None

    def _confirm(self, msg, entry: dict, marked: dict, person_id: int) -> str:
        when = entry["check_in"][11:16]          # "2026-12-15T01:40:00" -> "01:40"
        action = entry.get("action") or ("check_in" if entry.get("newly_marked") else "already")
        if msg.sender_phone:                       # menu 1 later today: "already present", even if
            self._here_today[_tail(msg.sender_phone)] = date.today().isoformat()   # ConnectsPlus lags behind
        if action == "check_in":
            missing = self._missing_ppe(marked, person_id)
            note = f"\n🦺 PPE missing: {', '.join(missing)}." if missing else ""
            log.info("check-in for employee %s", person_id)
            self._say(msg, f"✅ Attendance marked for {entry['name']}: checked in {when}.{note}\n"
                           "Send again at the end of your shift to check out.")
            return "marked"
        if action == "check_out":
            out = entry["check_out"]
            mins = _minutes_between(entry["check_in"], out)
            log.info("check-out for employee %s", person_id)
            worked = f" Time at work: {mins // 60} h {mins % 60:02d} min." if mins >= 1 else ""
            self._say(msg, f"👋 {entry['name']}, *checked out* at {out[11:16]}.{worked} Good work today, see you "
                           "tomorrow!")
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
                lines.append(f"🎥 {name}: not recorded, a video selfie from their own phone is needed")
            else:
                lines.append(f"⚠️ {name}: not recorded")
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
