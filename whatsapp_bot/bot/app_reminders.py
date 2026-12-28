"""Reminders for everyone on ConnectsPlus: check-in for those not checked in, check-out for those present.

ConnectsPlus (GET {CONNECTS_URL}/ResourceAttendance/GetAttendanceReminders, no login) gives today's
"notMarked" people with their phone numbers. At the company reminder times (the portal's reminder_times,
only the first app_reminder_rounds of them) the bot sends each of them one WhatsApp reminder per round.

* Everyone ConnectsPlus lists as present ("pendingCheckout": checked in, not out) gets only a check-out
  reminder, once a day at the portal's check_out time.
* Reminders go only to people who wrote to the bot themselves at least once (the portal's Saved contacts
  page: QR-scan / Sync chats, messages seen live, portal chat history). A number that is only saved in the
  bot phone's contacts is not enough: messaging people who never wrote is what gets a number banned.
* People on the bot's employee list are left out: the portal already reminds them (it knows their leave
  and their own reminder times).
* Phone numbers in ConnectsPlus are often local (0521234567, 521234567): they get DEFAULT_COUNTRY_CODE.
* Each person gets a round's reminder once (remembered in the bot's state database), and a round's
  reminders are only sent within window_min minutes of its time.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, time as dtime, timedelta

import httpx

log = logging.getLogger(__name__)

PATH = "/ResourceAttendance/GetAttendanceReminders"


def intl_phone(raw: str, country_code: str) -> str:
    """WhatsApp number (digits, international, no '+'); '' when it does not look like a phone number."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = country_code + digits[1:]
    elif len(digits) == 9 and country_code:          # local mobile without the leading 0 (5x xxx xxxx)
        digits = country_code + digits
    return digits if 10 <= len(digits) <= 15 else ""


def person_phone(p: dict) -> str:
    """The person's number from a ConnectsPlus row: "whatsAppNumber" (current API) or "phoneNumber" (older)."""
    return str(p.get("whatsAppNumber") or p.get("phoneNumber") or "")


def _hhmm(value: str) -> dtime | None:
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", (value or "").strip())
    return dtime(int(m.group(1)), int(m.group(2))) if m else None


def due_round(now: datetime, times: list[str], window_min: int) -> tuple[int, int, dtime] | None:
    """(index, count, time) of the reminder round due now: from its time until the next round
    (at most window_min minutes); None when no round is due."""
    rounds = sorted(t for t in (_hhmm(x) for x in times) if t)
    for i, t in enumerate(rounds):
        at = datetime.combine(now.date(), t)
        until = datetime.combine(now.date(), rounds[i + 1]) if i + 1 < len(rounds) else at + timedelta(days=1)
        if at <= now < min(until, at + timedelta(minutes=window_min)):
            return i, len(rounds), t
    return None


def text(name: str, app: str, i: int, count: int, at: dtime | None = None) -> str:
    """The check-in reminder: "good morning, please check in" for a first round before 11:00, otherwise
    "your check-in is missing" (e.g. the single 12:00 reminder)."""
    first = (name or "").strip().split()[0].title() if (name or "").strip() else "there"
    if i == 0 and (at is None or at < dtime(11, 0)):
        msg = (f"⏰ Good morning {first}! Please mark your *check-in* on *{app}* as you start your day, "
               "so your attendance is marked.")
    else:
        msg = (f"⏰ {first}, your *check-in is missing* for today on *{app}*. Please check in now, "
               "otherwise today counts as absent.")
    return msg + "\n\n_Problem with the app, or on leave today? Please tell HR or your supervisor._"


def checkout_text(name: str, app: str) -> str:
    first = (name or "").strip().split()[0].title() if (name or "").strip() else "there"
    return f"⏰ {first}, don't forget to *check out* on *{app}* before you leave."


def checkout_due(now: datetime, check_out: str, window_min: int) -> bool:
    t = _hhmm(check_out)
    if t is None:
        return False
    at = datetime.combine(now.date(), t)
    return at <= now < at + timedelta(minutes=window_min)


class ConnectsPlus:
    def __init__(self, base_url: str, timeout: float = 10.0, client: httpx.Client | None = None):
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def _lists(self) -> dict:
        r = self._client.get(PATH, headers={"Accept": "application/json"})
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict) or data.get("success") is False:
            raise ValueError("unexpected answer from ConnectsPlus")
        return data

    def server_up(self) -> bool:
        """Does the ConnectsPlus server answer right now (a short check, for "I can't log in")?"""
        try:
            r = self._client.get(PATH, headers={"Accept": "application/json"}, timeout=8.0)
            return r.status_code < 500
        except httpx.HTTPError:
            return False

    def not_marked(self) -> list[dict]:
        """[{"resourceID", "name", "whatsAppNumber"}] of people with no check-in today."""
        return list(self._lists().get("notMarked") or [])

    def lists(self) -> tuple[list[dict], list[dict]]:
        """(notMarked, pendingCheckout) in one request."""
        data = self._lists()
        return list(data.get("notMarked") or []), list(data.get("pendingCheckout") or [])

    def everyone(self) -> list[dict]:
        """Both lists (one request): everyone ConnectsPlus has today, with name and WhatsApp number."""
        data = self._lists()
        return list(data.get("notMarked") or []) + list(data.get("pendingCheckout") or [])

    def pending_checkout(self) -> list[dict]:
        """People present today: checked in on ConnectsPlus, not checked out yet."""
        return list(self._lists().get("pendingCheckout") or [])
