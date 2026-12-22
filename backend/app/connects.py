"""ConnectsPlus, the attendance app employees check in on first (this portal and the WhatsApp bot are the backup).

* GET  {CONNECTS_URL}/ResourceAttendance/GetAttendanceReminders
  -> {"success": true, "date": "YYYY-MM-DD",
      "notMarked":       [{"resourceID", "name", "whatsAppNumber"}, ...],   # no check-in today
      "pendingCheckout": [{"resourceID", "name", "whatsAppNumber"}, ...]}   # checked in, not out
      (older answers named the number "phoneNumber": both are read)
* POST {CONNECTS_URL}/ResourceAttendance/MarkAttendance  resourceID=<int>&status=CheckedIn|CheckedOut

People are matched to ConnectsPlus by phone number (the last 9 digits, so 0521234567, +971 52 123 4567 and
971521234567 are the same person). The lists are cached for CONNECTS_CACHE_S seconds. If ConnectsPlus cannot
be reached, status() returns None and callers carry on as before (never fail an attendance because of it).

Settings (environment): CONNECTS_URL (empty = switched off), CONNECTS_MARK (send check-ins/outs made here to
ConnectsPlus, default true), CONNECTS_TIMEOUT_S, CONNECTS_CACHE_S.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

URL = os.getenv("CONNECTS_URL", "https://app.netkomconnects.com").rstrip("/")
MARK = os.getenv("CONNECTS_MARK", "true").strip().lower() in ("1", "true", "yes", "on")
TIMEOUT_S = float(os.getenv("CONNECTS_TIMEOUT_S", "8"))
CACHE_S = float(os.getenv("CONNECTS_CACHE_S", "60"))

NOT_MARKED, PENDING_CHECKOUT, NOT_LISTED = "not_marked", "pending_checkout", "not_listed"

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None}


def phone_key(phone: str | None) -> str:
    """Last 9 digits of a phone number ('' when it has fewer than 7 digits)."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-9:] if len(digits) >= 7 else ""


def enabled() -> bool:
    return bool(URL)


def _get(path: str) -> dict:
    req = urllib.request.Request(URL + path, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(path: str, fields: dict) -> dict | str:
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(URL + path, data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        body = r.read().decode("utf-8", "replace")
    try:
        return json.loads(body)
    except ValueError:
        return body


def fetch() -> dict | None:
    """Today's lists from ConnectsPlus: {"date", "not_marked": {phone_key: resourceID},
    "pending_checkout": {phone_key: resourceID}}, or None when ConnectsPlus is off or unreachable."""
    if not enabled():
        return None
    with _lock:
        if _cache["data"] is not None and time.monotonic() - _cache["at"] < CACHE_S:
            return _cache["data"]
    try:
        raw = _get("/ResourceAttendance/GetAttendanceReminders")
    except Exception as exc:          # network, HTTP or JSON error: ConnectsPlus is optional
        log.warning("ConnectsPlus reminders unavailable: %s", exc)
        return None
    if not isinstance(raw, dict) or raw.get("success") is False:
        log.warning("ConnectsPlus reminders: unexpected answer")
        return None

    def index(rows) -> dict[str, int]:
        out = {}
        for r in rows or []:
            key = phone_key(str(r.get("whatsAppNumber") or r.get("phoneNumber") or ""))
            if key and r.get("resourceID") is not None:
                out[key] = int(r["resourceID"])
        return out
    def listed(rows) -> list[dict]:
        return [{"resource_id": r.get("resourceID"), "name": str(r.get("name") or "").strip(),
                 "phone": str(r.get("whatsAppNumber") or r.get("phoneNumber") or "")}
                for r in rows or [] if isinstance(r, dict)]
    data = {"date": raw.get("date"), "not_marked": index(raw.get("notMarked")),
            "pending_checkout": index(raw.get("pendingCheckout")),
            # the rows as ConnectsPlus sent them (names included), for the Missing attendance page
            "rows": {"not_marked": listed(raw.get("notMarked")),
                     "pending_checkout": listed(raw.get("pendingCheckout"))}}
    with _lock:
        _cache.update(at=time.monotonic(), data=data)
    return data


def forget() -> None:
    """Drop the cached lists (after marking attendance, so the next look is fresh)."""
    with _lock:
        _cache.update(at=0.0, data=None)


def status(phone: str | None, data: dict | None = None) -> str | None:
    """not_marked | pending_checkout | not_listed (checked in and out, or not a ConnectsPlus user),
    or None when ConnectsPlus could not be asked or the phone is unknown."""
    key = phone_key(phone)
    data = data if data is not None else fetch()
    if data is None or not key:
        return None
    if key in data["not_marked"]:
        return NOT_MARKED
    if key in data["pending_checkout"]:
        return PENDING_CHECKOUT
    return NOT_LISTED


def mark(resource_id: int, checked_in: bool) -> bool:
    """POST MarkAttendance. True when ConnectsPlus accepted it."""
    st = "CheckedIn" if checked_in else "CheckedOut"
    try:
        res = _post("/ResourceAttendance/MarkAttendance", {"resourceID": int(resource_id), "status": st})
    except Exception as exc:
        log.warning("ConnectsPlus MarkAttendance(%s, %s) failed: %s", resource_id, st, exc)
        return False
    ok = not (isinstance(res, dict) and res.get("success") is False)
    log.info("ConnectsPlus MarkAttendance(%s, %s): %s", resource_id, st, "ok" if ok else res)
    forget()
    return ok


def push(phone: str | None, action: str) -> None:
    """Send a check-in/out recorded here to ConnectsPlus, in the background. Only when ConnectsPlus does not
    have it yet: a check-in for someone it lists as not marked, a check-out for someone it lists as pending."""
    if not (enabled() and MARK and phone_key(phone)) or action not in ("check_in", "check_out"):
        return

    def run():
        data = fetch()
        if data is None:
            return
        rows = data["not_marked"] if action == "check_in" else data["pending_checkout"]
        rid = rows.get(phone_key(phone))
        if rid is not None:
            mark(rid, action == "check_in")
    threading.Thread(target=run, name="connects-push", daemon=True).start()
