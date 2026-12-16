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
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from datetime import date, datetime
from typing import Callable

from . import app_reminders, commands, guide, intents, problems, strangers

from .chatlog import ChatLog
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
    send_image: Callable[[bytes, str], None] | None = None   # (image, caption) to this chat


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
MAX_TEXT_REPLIES_PER_HOUR = 20
RULES_TTL_S = 120
SETTINGS_TTL_S = 120
GROUP_MAX_AGE_S = 24 * 3600        # group photos older than this (e.g. after a long outage) are skipped
LOGO = Path(__file__).resolve().parent / "assets" / "rehnuma.jpg"            # square: WhatsApp profile photo
BANNER = Path(__file__).resolve().parent / "assets" / "rehnuma_banner.jpg"    # wide: with greetings and reminders


def banner() -> bytes | None:
    """The picture sent with greetings and reminders (the wide logo; the square one if it is missing)."""
    for f in (BANNER, LOGO):
        if f.is_file():
            return f.read_bytes()
    return None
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
    """A photo/video on its way to the backend."""
    data: bytes
    kind: str
    turns: int | None
    digest: str
    ts: float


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
        self.employees.reload_if_changed()
        employee = self.employees.lookup(phone) if phone else None
        if employee is None:
            log.warning("text from unauthorized sender %s", mask_phone(phone) if phone else "unknown")
            self._not_employee(msg, phone)
            return "unauthorized"
        self.state.touch(phone)
        if not self._text_allowed(phone):
            return "rate_limited"
        self._safe(msg.read)
        return self._converse(msg, phone, employee)

    # Free-form chat: understood with bot/intents.py; no keywords or menus are required.
    def _converse(self, msg: IncomingText, phone: str, employee) -> str:
        text = msg.text.strip()
        first = (employee.name or "there").split()[0]
        head = intents.normalise(text).split()[:1]
        if head and head[0] in ("remind", "reminder", "reminders"):
            return self._remind(msg, employee)
        intent = intents.classify(text)
        convo = self.state.convo(phone, CONVO_MAX_AGE_S)
        topic = convo["topic"] if convo else None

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
                self._say(msg, f"Sorry {first}, I still could not understand. To mark attendance just send your "
                               f"{self._what(employee)}. For anything else please contact HR.")
                return "unclear"
            self.state.set_convo(phone, "clarify")
            self._say(msg, intents.CLARIFY)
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
        if intent == intents.APP_CHECKED_IN:
            return self._app_checked_in(msg, employee)
        if intent == intents.FORGOT_LOGIN:
            return self._forgot_login(msg, employee)
        if intent == intents.TUTORIAL:
            self._say(msg, self._tutorial(rules))
            return "tutorial"
        if intent == intents.GUIDE:
            return self._send_guide(msg, phone, rules)
        if intent == intents.REMIND:
            return self._remind(msg, employee)
        if intent == intents.THANKS:
            self._say(msg, f"👍 You're welcome, {first}! Anything else I can help with?")
            return "thanks"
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
            salam = any(w in intents.normalise(text) for w in ("salam", "aoa", "assalam"))
            hello = "Wa Alaikum Assalam" if salam else "Hello"
            text = (f"👋 {hello} *{first}*! I'm *{self.bot_name()}*.\n"
                    "How are you doing today? 😊\n\nHow can I help you?\n\n" + intents.MENU)
            if not self._send_logo(msg, text):
                self._say(msg, text)
            return "greeted"
        self._say(msg, f"📲 Please check in on the *{self._app()}* app first.\n\n"   # attendance
                       "Problem with the app or phone? Then check in here instead:\n\n" + self._how(phone, rules))
        return "prompted"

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
        return (self.bot_settings().get("app_name") or "ConnectsPlus").strip()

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
        if kind is None or kind in problems.FORWARD:
            try:
                self.api.request_help(employee.person_id, "problem", text[:300])
            except ApiError:
                self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.\n\n"
                          + self._here(phone, rules))
                return "api_error"
            log.info("attendance problem from employee %s sent to HR", employee.person_id)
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
        try:
            self.api.request_help(employee.person_id, "problem", f"[{label}, fix steps did not help] {text}"[:300])
        except ApiError:
            self._say(msg, "⚠️ Attendance service is unavailable. Please try again shortly.")
            return "api_error"
        log.info("attendance problem from employee %s sent to HR (after tips)", employee.person_id)
        self._say(msg, f"🙏 Sorry it still does not work, {first}. I have sent your problem (*{label}*) to *HR*; "
                       "I will message you when HR has looked at it.\n\n"
                       "📲 Until then, please check in here on WhatsApp: just send your "
                       f"{self._what(employee)} now.")
        return "problem_forwarded"

    def _app_checked_in(self, msg, employee) -> str:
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
        self._say(msg, f"📝 Leave request sent to HR: *{when}* ({days} day{'s' if days > 1 else ''}, {parsed['kind']}).\n"
                       "I will message you when HR decides. Until it is approved, a day without check-in counts as absent.")
        return "leave_requested"

    def _forgot_login(self, msg, employee) -> str:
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

    def _not_employee(self, msg, phone: str) -> None:
        """A number that is not on the employee list: answer what they asked (strangers.py), every message,
        within the per-number reply limit (MAX_TEXT_REPLIES_PER_HOUR)."""
        if not (self.cfg.reply_to_unauthorized and phone) or not self._text_allowed(phone):
            return
        cfg = self.bot_settings()
        media = ("video" if msg.is_video else "photo") if isinstance(msg, IncomingImage) else ""
        self._safe(msg.read)
        self._say(msg, strangers.reply(getattr(msg, "text", "") or "", self.bot_name(),
                                       str(cfg.get("hr_contact") or ""), media))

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
        try:
            status = self._process(msg, phone)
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
                   send_image: Callable[[str, bytes, str], None] | None = None) -> int:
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
                (remind if m["text"].startswith("⏰") else send)(phone, m["text"])   # reminders: with the logo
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
        sent += self.leave_followups(remind)
        sent += self.app_reminders(remind, OUTBOX_MAX_PER_RUN - sent)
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
        window = int(cfg.get("window_min") or 180)
        if app_reminders.checkout_due(now, cfg.get("check_out") or "17:00", window):
            return self._app_send(send, limit, f"{now.date()}:out", self.connects.pending_checkout,
                                  lambda p, app: app_reminders.checkout_text(str(p.get("name") or ""), app), "check-out")
        rounds = sorted(cfg.get("reminder_times") or [])[:max(1, int(cfg.get("app_reminder_rounds") or 1))]
        due = app_reminders.due_round(now, rounds, window)
        if due is None:
            return 0
        i, count, t = due
        return self._app_send(send, limit, f"{now.date()}:{t.strftime('%H%M')}", self.connects.not_marked,
                              lambda p, app: app_reminders.text(str(p.get("name") or ""), app, i, count),
                              f"check-in round {i + 1}/{count}")

    def _app_send(self, send, limit: int, round_key: str, fetch, make_text, what: str) -> int:
        """Send make_text(person, app) once to each person fetch() returns who is not on the bot's employee list."""
        done_key = f"{round_key}:done"
        if self.state.app_sent(done_key):
            return 0
        try:
            people = fetch()
        except Exception as exc:   # noqa: BLE001  (ConnectsPlus down: try again next minute)
            log.warning("could not read ConnectsPlus: %s", exc)
            return 0
        app = (self.bot_settings().get("app_name") or "ConnectsPlus").strip()
        self.employees.reload_if_changed()
        sent, left = 0, False
        for p in people:
            phone = app_reminders.intl_phone(str(p.get("phoneNumber") or ""), self.cfg.default_country_code)
            if not phone or self.employees.lookup(phone) is not None:   # bad number / the portal reminds them
                continue
            key = f"{round_key}:{phone}"
            if self.state.app_sent(key):
                continue
            if sent >= limit:
                left = True
                break
            if sent:
                self._sleep(random.uniform(*OUTBOX_GAP_S))
            try:
                self._throttle()
                send(phone, make_text(p, app))
            except Exception:
                log.exception("could not send a ConnectsPlus reminder to %s", mask_phone(phone))
            self.state.mark_app_sent(key)       # sent or failed: never twice in one round
            sent += 1
        if not left:
            self.state.mark_app_sent(done_key)
        log.info("ConnectsPlus %s reminders: %d message(s)", what, sent)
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

    def _confirm(self, msg, entry: dict, marked: dict, person_id: int) -> str:
        when = entry["check_in"][11:16]          # "2026-12-15T01:40:00" -> "01:40"
        action = entry.get("action") or ("check_in" if entry.get("newly_marked") else "already")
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
